"""A second name recognizer for text the English spaCy model reads poorly.

spaCy's English model misses many names in Swahili and code-mixed (Sheng) text. A
multilingual token-classification model runs on every text next to it, and what either
finds is masked: no language is guessed first, because one sentence often mixes English
and Swahili, and a guess would let the other language's names through. Only names
(``PERSON``) are taken from it; patterns cover the rest.

The model runs with onnxruntime, exported and quantised to 8 bits by
scripts/export_name_model.py: a quarter of the size of the original, and no torch. Which
model, and what quantising costs in accuracy: docs/plans/agent-reliability.md (phase 10).
"""

import json
from pathlib import Path
from typing import Any

import numpy as np
from presidio_analyzer import EntityRecognizer, RecognizerResult
from presidio_analyzer.nlp_engine import NlpArtifacts

_PERSON = "PERSON"
NAME = "MultilingualNameRecognizer"
"""How results are attributed (app.privacy.detector counts it as name recognition)."""
_PERSON_LABELS = frozenset({"PER", "PERSON"})
_WINDOW = 510
"""Tokens per pass, leaving room for <s> and </s> in the model's 512."""
_OVERLAP = 128
"""Tokens shared by consecutive passes over a long text. Each token takes its label from
the pass where it is furthest from an edge, so no name is cut at a window's end."""


class MultilingualNameRecognizer(EntityRecognizer):
    """Finds names with an exported token-classification model: a directory holding
    ``model.onnx``, ``tokenizer.json`` and ``labels.json`` (see export_name_model.py).

    Words labelled ``B-PER``/``I-PER`` become ``PERSON`` spans, scored by the model's mean
    confidence in the first piece of each word; spans below ``threshold`` are dropped.
    """

    def __init__(self, directory: str | Path, threshold: float = 0.5) -> None:
        self._directory = Path(directory)
        self._threshold = threshold
        self._session: Any = None
        self._tokenizer: Any = None
        self._labels: dict[int, tuple[str, str]] = {}
        self._bos = self._eos = 0
        # The base class calls load().
        super().__init__(
            supported_entities=[_PERSON],
            name=NAME,
            supported_language="en",
        )

    def load(self) -> None:
        # Imported here: the ``names`` dependencies are optional.
        import onnxruntime
        from tokenizers import Tokenizer

        options = onnxruntime.SessionOptions()
        options.graph_optimization_level = onnxruntime.GraphOptimizationLevel.ORT_ENABLE_ALL
        self._session = onnxruntime.InferenceSession(
            str(self._directory / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self._tokenizer = Tokenizer.from_file(str(self._directory / "tokenizer.json"))
        labels = json.loads((self._directory / "labels.json").read_text(encoding="utf-8"))
        for index, label in labels.items():
            prefix, _, kind = str(label).partition("-")
            self._labels[int(index)] = (prefix, kind) if kind else ("O", "")
        self._bos = self._tokenizer.token_to_id("<s>")
        self._eos = self._tokenizer.token_to_id("</s>")

    def analyze(
        self, text: str, entities: list[str], nlp_artifacts: NlpArtifacts | None = None
    ) -> list[RecognizerResult]:
        if _PERSON not in entities or not text.strip():
            return []
        encoding = self._tokenizer.encode(text, add_special_tokens=False)
        if not encoding.ids:
            return []
        labels, scores = self._label_tokens(np.asarray(encoding.ids, dtype=np.int64))
        return [
            RecognizerResult(
                _PERSON,
                start,
                end,
                score,
                recognition_metadata={
                    RecognizerResult.RECOGNIZER_NAME_KEY: NAME,
                    RecognizerResult.RECOGNIZER_IDENTIFIER_KEY: self.id,
                },
            )
            for start, end, score in self._names(encoding, labels, scores)
            if score >= self._threshold
        ]

    def _label_tokens(self, ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Each token's most likely label and its probability, over overlapping windows."""
        count = len(ids)
        labels = np.zeros(count, dtype=np.int64)
        scores = np.zeros(count, dtype=np.float32)
        best = np.full(count, -1)
        for start in range(0, max(count - _OVERLAP, 1), _WINDOW - _OVERLAP):
            end = min(start + _WINDOW, count)
            window = np.concatenate(([self._bos], ids[start:end], [self._eos]))[None, :]
            (logits,) = self._session.run(
                ["logits"], {"input_ids": window, "attention_mask": np.ones_like(window)}
            )
            logits = logits[0, 1:-1]
            probabilities = np.exp(logits - logits.max(axis=-1, keepdims=True))
            probabilities /= probabilities.sum(axis=-1, keepdims=True)
            # How far each token is from this window's edges; the text's own ends count
            # as far, since nothing is cut there.
            positions = np.arange(start, end)
            left = positions - start if start > 0 else np.full(end - start, count)
            right = end - 1 - positions if end < count else np.full(end - start, count)
            distance = np.minimum(left, right)
            better = distance > best[start:end]
            labels[start:end][better] = probabilities.argmax(axis=-1)[better]
            scores[start:end][better] = probabilities.max(axis=-1)[better]
            best[start:end][better] = distance[better]
            if end == count:
                break
        return labels, scores

    def _names(
        self, encoding: Any, labels: np.ndarray, scores: np.ndarray
    ) -> list[tuple[int, int, float]]:
        """Character spans of consecutive words labelled as a person, with their score.
        A word takes the label of its first piece; later pieces only extend it."""
        names: list[tuple[int, int, float]] = []
        span: tuple[int, int, list[float]] | None = None
        previous = None
        for index, word in enumerate(encoding.word_ids):
            start, end = encoding.offsets[index]
            if word is not None and word == previous:
                if span is not None:
                    span = (span[0], end, span[2])
                continue
            previous = word
            prefix, kind = self._labels.get(int(labels[index]), ("O", ""))
            score = float(scores[index])
            if kind in _PERSON_LABELS and prefix == "I" and span is not None:
                span = (span[0], end, [*span[2], score])
                continue
            if span is not None:
                names.append((span[0], span[1], float(np.mean(span[2]))))
            span = (start, end, [score]) if kind in _PERSON_LABELS else None
        if span is not None:
            names.append((span[0], span[1], float(np.mean(span[2]))))
        return names


def name_recognizer(directory: str, threshold: float = 0.5) -> EntityRecognizer:
    """The recognizer for an exported model directory (BELLA_PRIVACY_NAME_MODEL)."""
    return MultilingualNameRecognizer(directory, threshold)
