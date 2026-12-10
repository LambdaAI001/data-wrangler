"""Measure how well candidate models find people's names in Swahili, Sheng and English.

Bella masks names before text reaches the language model; the English spaCy model alone
misses many names in Swahili and code-mixed text. This runs Bella's detector on the
labelled sentences in tests/privacy/data/names.jsonl, alone and with each candidate name
recognizer added (as production would run them), and reports for each:

- name recall: the share of name characters masked (a half-masked name still leaks);
- names fully masked, per language;
- false positives: masked characters outside any name (lost meaning, never a leak);
- time per sentence on this machine's CPU.

Each model is a directory exported by scripts/export_name_model.py; needs the optional
dependencies (``uv sync --extra names``). Run:
``PYTHONPATH=. uv run python scripts/eval_name_detection.py MODEL_DIR [MODEL_DIR ...]``.
"""

import argparse
import json
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.privacy.detector import PiiDetector, build_detector
from app.privacy.names import name_recognizer

DATA = Path(__file__).resolve().parent.parent / "tests" / "privacy" / "data" / "names.jsonl"
CANDIDATES: tuple[str, ...] = ()
"""Exported model directories (scripts/export_name_model.py) to compare by default."""


@dataclass
class Sentence:
    lang: str
    text: str
    names: list[tuple[int, int]]


@dataclass
class Score:
    name_chars: int = 0
    masked_name_chars: int = 0
    names: int = 0
    fully_masked: int = 0
    other_masked_chars: int = 0
    seconds: float = 0.0
    sentences: int = 0


def load() -> list[Sentence]:
    sentences = []
    for line in DATA.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        spans = []
        for name in row["names"]:
            start = row["text"].index(name)
            spans.append((start, start + len(name)))
        sentences.append(Sentence(row["lang"], row["text"], spans))
    return sentences


def evaluate(
    detect: Callable[[str], list[tuple[int, int]]], sentences: list[Sentence]
) -> dict[str, Score]:
    scores: dict[str, Score] = defaultdict(Score)
    for sentence in sentences:
        started = time.perf_counter()
        masked = detect(sentence.text)
        elapsed = time.perf_counter() - started
        covered = {i for start, end in masked for i in range(start, end)}
        in_names = {i for start, end in sentence.names for i in range(start, end)}
        for key in (sentence.lang, "all"):
            score = scores[key]
            score.sentences += 1
            score.seconds += elapsed
            score.other_masked_chars += len(covered - in_names)
            for start, end in sentence.names:
                name = set(range(start, end)) - {
                    i for i in range(start, end) if sentence.text[i] == " "
                }
                score.names += 1
                score.name_chars += len(name)
                score.masked_name_chars += len(name & covered)
                score.fully_masked += name <= covered
    return scores


def person_spans(detector: PiiDetector) -> Callable[[str], list[tuple[int, int]]]:
    return lambda text: [(s.start, s.end) for s in detector.detect(text) if s.entity == "PERSON"]


def report(label: str, scores: dict[str, Score]) -> None:
    print(f"\n{label}")
    for key in ("all", "sw", "mixed", "en"):
        s = scores.get(key)
        if s is None:
            continue
        recall = s.masked_name_chars / s.name_chars if s.name_chars else 1.0
        print(
            f"  {key:5}  name recall {recall:6.1%}   fully masked {s.fully_masked:2}/{s.names:<2}"
            f"   false-positive chars {s.other_masked_chars:4}"
            f"   {1000 * s.seconds / s.sentences:6.0f} ms/sentence"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("models", nargs="*", default=list(CANDIDATES))
    parser.add_argument("--spacy-model", default="en_core_web_lg")
    parser.add_argument("--threshold", type=float, default=0.4)
    args = parser.parse_args()
    sentences = load()

    baseline = build_detector(args.spacy_model, args.threshold)
    report(f"{args.spacy_model} (today)", evaluate(person_spans(baseline), sentences))
    for model in args.models:
        loaded = time.perf_counter()
        detector = build_detector(args.spacy_model, args.threshold, [name_recognizer(model)])
        detector.detect("Warm up the model.")
        seconds = time.perf_counter() - loaded
        report(
            f"+ {model} (loaded in {seconds:.0f} s)", evaluate(person_spans(detector), sentences)
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
