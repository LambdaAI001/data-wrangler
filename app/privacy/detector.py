"""Finding personal data in text with Presidio (spaCy NER plus pattern recognizers).

Building the engine loads the spaCy model (hundreds of MB, seconds to load), so a worker
builds one ``PiiDetector`` at start-up and shares it. Detection is CPU-bound and
synchronous; callers run it in a thread.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from presidio_analyzer import (
    AnalyzerEngine,
    EntityRecognizer,
    RecognizerRegistry,
    RecognizerResult,
)
from presidio_analyzer.nlp_engine import NlpEngineProvider

from app.core.config import Settings
from app.privacy import names
from app.privacy.entities import ENTITY_TYPES
from app.privacy.names import name_recognizer
from app.privacy.recognizers import custom_recognizers


@dataclass(frozen=True, slots=True)
class Span:
    start: int
    end: int
    entity: str
    score: float = 1.0
    method: str = "pattern"
    """How it was found: "name_recognition" (spaCy), "pattern", or "column" (exact value)."""
    detail: str | None = None
    """For "column": the dataset column the value comes from."""


class PiiDetector:
    def __init__(self, engine: AnalyzerEngine, score_threshold: float) -> None:
        self._engine = engine
        self._threshold = score_threshold

    def detect(self, text: str) -> list[Span]:
        """Non-overlapping spans of personal data, in text order."""
        if not text.strip():
            return []
        results = self._engine.analyze(
            text=text,
            language="en",
            entities=list(ENTITY_TYPES),
            score_threshold=self._threshold,
        )
        spans = [_cleaned(text, _span(r)) for r in results]
        return resolve_overlaps([s for s in spans if s is not None and s.end > s.start])


_UNUSED_SPACY_LABELS = frozenset(
    {
        "CARDINAL",
        "EVENT",
        "LANGUAGE",
        "LAW",
        "MONEY",
        "ORDINAL",
        "PERCENT",
        "PRODUCT",
        "QUANTITY",
        "WORK_OF_ART",
    }
)

# Recognizers that find entities with a language model rather than a pattern.
NAME_RECOGNIZERS = frozenset({"SpacyRecognizer", names.NAME})


def _span(result: RecognizerResult) -> Span:
    recognizer = (result.recognition_metadata or {}).get("recognizer_name", "")
    method = "name_recognition" if recognizer in NAME_RECOGNIZERS else "pattern"
    return Span(result.start, result.end, result.entity_type, result.score, method)


_COLUMN_GAP = re.compile(r"\s{2,}|[\t\n]")
_DIGIT = re.compile(r"\d")


def _cleaned(text: str, span: Span) -> Span | None:
    """Fix spans for tabular text (printed DataFrames), where matches run across columns.

    A column gap is two spaces, a tab or a new line. A phone number never spans one:
    ``2024-01    1200`` is a month and an amount, not a number to call. A name ends at
    one, and contains no digits: "KES 1,465.78" is never a person.
    """
    span = _trimmed(text, span)
    if span.entity == "PHONE_NUMBER":
        return None if _COLUMN_GAP.search(text, span.start, span.end) else span
    if span.entity != "PERSON":
        return span
    gap = _COLUMN_GAP.search(text, span.start, span.end)
    if gap:
        span = _trimmed(text, replace(span, end=gap.start()))
    if _DIGIT.search(text, span.start, span.end) or not _is_full_name(text[span.start : span.end]):
        return None
    return span


def _is_full_name(value: str) -> bool:
    """Two or more capitalised words ("Jane Wanjiru").

    spaCy also tags single words in data as people: region labels ("North") and JSON keys
    ("max"). Masking those would corrupt the analysis, and a lone first name rarely
    identifies anyone. Names stored in data columns are still masked exactly, single
    words included, through the upload-time column scan (see known_values.py).
    """
    words = value.split()
    return len(words) >= 2 and all(word[0].isupper() for word in words)


def _trimmed(text: str, span: Span) -> Span:
    """Keep only the value: NER spans can include surrounding whitespace."""
    start, end = span.start, span.end
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return replace(span, start=start, end=end)


def resolve_overlaps(spans: list[Span]) -> list[Span]:
    """Keep the best span where spans overlap: higher score, then longer."""
    ranked = sorted(spans, key=lambda s: (-s.score, -(s.end - s.start), s.start))
    kept: list[Span] = []
    for span in ranked:
        if all(span.end <= k.start or span.start >= k.end for k in kept):
            kept.append(span)
    return sorted(kept, key=lambda s: s.start)


def build_detector(
    spacy_model: str, score_threshold: float, extra: Sequence[EntityRecognizer] = ()
) -> PiiDetector:
    """Load the NLP model and register Bella's recognizers (slow: call once).

    ``extra`` recognizers run on every text alongside them (see app.privacy.names).
    """
    nlp_engine = NlpEngineProvider(
        nlp_configuration={
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": "en", "model_name": spacy_model}],
            # spaCy labels no recognizer uses: unignored, each match logs a warning.
            "ner_model_configuration": {"labels_to_ignore": list(_UNUSED_SPACY_LABELS)},
        }
    ).create_engine()
    registry = RecognizerRegistry(supported_languages=["en"])
    registry.load_predefined_recognizers(languages=["en"], nlp_engine=nlp_engine)
    registry.remove_recognizer("PhoneRecognizer")  # replaced by one that knows Kenya
    for recognizer in [*custom_recognizers(), *extra]:
        registry.add_recognizer(recognizer)
    engine = AnalyzerEngine(registry=registry, nlp_engine=nlp_engine, supported_languages=["en"])
    return PiiDetector(engine, score_threshold)


def detector_for(settings: Settings) -> PiiDetector:
    """The detector the settings describe, warmed up (slow: call once, off the event loop)."""
    extra = [name_recognizer(settings.privacy_name_model)] if settings.privacy_name_model else []
    detector = build_detector(settings.privacy_spacy_model, settings.privacy_score_threshold, extra)
    detector.detect("Warm up for Amina Wanjiru.")  # the first inference is the slowest
    return detector
