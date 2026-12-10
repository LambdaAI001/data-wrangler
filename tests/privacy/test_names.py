"""The multilingual name recognizer: words to names, and long texts in windows.

A fake model stands in for the exported one (scripts/export_name_model.py): it labels a
token as a person when the token is in its list, so the tests check the recognizer's own
logic: windows, word pieces, B-/I- labels and the threshold.
"""

from dataclasses import dataclass
from typing import Any

import numpy as np
import pytest

from app.privacy import names
from app.privacy.names import MultilingualNameRecognizer

LABELS = {0: ("O", ""), 1: ("B", "PER"), 2: ("I", "PER"), 3: ("B", "LOC")}


@dataclass
class Encoding:
    ids: list[int]
    offsets: list[tuple[int, int]]
    word_ids: list[int | None]


class Tokenizer:
    """Splits on spaces; words longer than 6 letters become two pieces (as subwords)."""

    def __init__(self) -> None:
        self.vocabulary: dict[str, int] = {}

    def encode(self, text: str, add_special_tokens: bool = False) -> Encoding:
        ids: list[int] = []
        offsets: list[tuple[int, int]] = []
        words: list[int | None] = []
        position = 0
        for number, word in enumerate(text.split(" ")):
            pieces = [word[:6], word[6:]] if len(word) > 6 else [word]
            start = position
            for piece in pieces:
                ids.append(self.vocabulary.setdefault(piece, len(self.vocabulary) + 10))
                offsets.append((start, start + len(piece)))
                words.append(number)
                start += len(piece)
            position += len(word) + 1
        return Encoding(ids, offsets, words)


class Session:
    """Labels tokens by their text; records the size of every window it is given."""

    def __init__(self, tokenizer: Tokenizer, labels: dict[str, tuple[int, float]]) -> None:
        vocabulary = tokenizer.vocabulary
        self._labels = {
            vocabulary.setdefault(word, len(vocabulary) + 10): label
            for word, label in labels.items()
        }
        self.windows: list[int] = []

    def run(self, outputs: list[str], inputs: dict[str, Any]) -> list[Any]:
        ids = inputs["input_ids"][0]
        self.windows.append(len(ids))
        logits = np.zeros((1, len(ids), len(LABELS)), dtype=np.float32)
        logits[0, :, 0] = 10.0  # "O", unless listed
        for position, token in enumerate(ids):
            if int(token) in self._labels:
                label, confidence = self._labels[int(token)]
                # The softmax gives the label exactly ``confidence``.
                logits[0, position, :] = 0.0
                others = len(LABELS) - 1
                logits[0, position, label] = np.log(confidence * others / (1 - confidence))
        return [logits]


def recognizer(labels: dict[str, tuple[int, float]], threshold: float = 0.5) -> Any:
    tokenizer = Tokenizer()
    session = Session(tokenizer, labels)

    class Fake(MultilingualNameRecognizer):
        def load(self) -> None:
            self._tokenizer = tokenizer
            self._session = session
            self._labels = dict(LABELS)
            self._bos, self._eos = 1, 2

    return Fake("unused", threshold), session


def found(text: str, results: list[Any]) -> list[str]:
    return [text[r.start : r.end] for r in results]


def test_consecutive_person_words_are_one_name() -> None:
    model, _ = recognizer({"Wambui": (1, 0.99), "Kamau": (2, 0.99), "Otieno": (1, 0.99)})
    text = "Mteja Wambui Kamau alilipa na Otieno"

    results = model.analyze(text, ["PERSON"])

    assert found(text, results) == ["Wambui Kamau", "Otieno"]
    assert {r.entity_type for r in results} == {"PERSON"}
    assert results[0].recognition_metadata["recognizer_name"] == "MultilingualNameRecognizer"


def test_a_word_in_pieces_is_masked_whole() -> None:
    # "Nyambura" is two pieces, "Nyambu" + "ra": the name covers both.
    model, _ = recognizer({"Nyambu": (1, 0.99)})
    text = "Bi Nyambura amelipa"

    assert found(text, model.analyze(text, ["PERSON"])) == ["Nyambura"]


def test_a_new_b_label_starts_a_new_name_and_other_entities_are_ignored() -> None:
    model, _ = recognizer({"Amina": (1, 0.99), "Juma": (1, 0.99), "Nairobi": (3, 0.99)})
    text = "Amina Juma Nairobi"

    assert found(text, model.analyze(text, ["PERSON"])) == ["Amina", "Juma"]


def test_unsure_names_fall_below_the_threshold() -> None:
    model, _ = recognizer({"Wambui": (1, 0.6)}, threshold=0.9)

    assert model.analyze("Mteja Wambui", ["PERSON"]) == []


def test_nothing_is_run_unless_names_are_asked_for() -> None:
    model, session = recognizer({"Wambui": (1, 0.99)})

    assert model.analyze("Wambui", ["EMAIL_ADDRESS"]) == []
    assert model.analyze("   ", ["PERSON"]) == []
    assert session.windows == []


@pytest.mark.parametrize("position", [0, 300, 509, 510, 700, 1399])
def test_long_texts_run_in_overlapping_windows_and_miss_no_name(position: int) -> None:
    model, session = recognizer({"Wambui": (1, 0.99)})
    words = ["neno"] * 1400
    words[position] = "Wambui"
    text = " ".join(words)

    results = model.analyze(text, ["PERSON"])

    assert found(text, results) == ["Wambui"]
    assert max(session.windows) <= names._WINDOW + 2  # with <s> and </s>
    assert len(session.windows) == 4  # 1,400 tokens in windows of 510 that share 128
