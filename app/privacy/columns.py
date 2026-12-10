"""Which dataset columns hold personal data.

Model output is mostly tables, where NER sees names out of sentence context and misses
some, and where a bare ``23456789`` has no "ID" word nearby. So columns are classified
once, at upload: by name (``customer_name``, ``policy_no``) and by values (most sampled
values detected as one entity type). At answer time every value of those columns is
masked exactly, wherever it appears.
"""

import re
from bisect import bisect_right
from collections import Counter
from collections.abc import Mapping, Sequence
from itertools import accumulate

from app.privacy.detector import PiiDetector

# Normalised column name (lower case, words joined by "_") -> entity type. First match wins.
_NAME_HINTS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern), entity)
    for pattern, entity in (
        (r"e_?mail", "EMAIL_ADDRESS"),
        (r"phone|mobile|msisdn|cell_?no|telephone|^tel$", "PHONE_NUMBER"),
        (r"kra|(^|_)pin$", "KE_KRA_PIN"),
        (r"passport", "KE_PASSPORT"),
        (r"national_?id|(^|_)id_?(no|number)$|^idno$|huduma", "KE_NATIONAL_ID"),
        (r"policy_?(no|num|number|ref|id)?$", "POLICY_NUMBER"),
        (r"claim_?(no|num|number|ref|id)$", "CLAIM_NUMBER"),
        (r"iban|(bank_?)?acc(ount)?_?(no|num|number)$", "IBAN_CODE"),
        (r"card_?(no|num|number)$", "CREDIT_CARD"),
        (r"(^|_)ip(_?address)?$", "IP_ADDRESS"),
        (
            r"(^|_)(full_?|first_?|last_?|middle_?|sur|other_?)?names?$"
            r"|policy_?holder|insured_?name|beneficiary|customer_?name|client_?name",
            "PERSON",
        ),
    )
)
_NOT_NAMES = re.compile(r"(file|dataset|table|column|sheet|product|company|branch|region)_?name")

SAMPLE_VALUES = 100
_MIN_SAMPLE = 5
_MIN_SHARE = 0.5


def normalise(column: str) -> str:
    return re.sub(r"[^0-9a-z]+", "_", column.lower()).strip("_")


def entity_from_name(column: str) -> str | None:
    name = normalise(column)
    if _NOT_NAMES.search(name):
        return None
    for pattern, entity in _NAME_HINTS:
        if pattern.search(name):
            return entity
    return None


def entity_from_values(detector: PiiDetector, column: str, values: Sequence[str]) -> str | None:
    """The entity most sampled values are, if it is at least half of them."""
    sample = [v.strip() for v in values if v and v.strip()][:SAMPLE_VALUES]
    if len(sample) < _MIN_SAMPLE:
        return None
    label = column.replace("_", " ")
    prefix = len(label) + 2  # "label: "
    # One line per value, prefixed with the column name so it can act as context.
    lines = [f"{label}: {value}" for value in sample]
    line_starts = list(accumulate((len(line) + 1 for line in lines[:-1]), initial=0))
    hits: Counter[str] = Counter()
    found: set[tuple[int, str]] = set()
    for span in detector.detect("\n".join(lines)):
        line = bisect_right(line_starts, span.start) - 1
        if span.start - line_starts[line] < prefix:
            continue  # a match inside the column name itself
        if (line, span.entity) not in found:
            found.add((line, span.entity))
            hits[span.entity] += 1
    if not hits:
        return None
    entity, count = hits.most_common(1)[0]
    return entity if count / len(sample) >= _MIN_SHARE else None


def entity_from_known(values: Sequence[str], known: Mapping[str, str]) -> str | None:
    """The entity of a column whose values come from a personal-data column.

    ``known`` maps the values of the source datasets' personal-data columns to their
    entity type. A table Bella derives keeps those values, whatever the column is now
    called, so lineage settles what name and text detection may miss. As with
    detection, at least half the sampled values must agree.
    """
    sample = [v.strip() for v in values if v and v.strip()][:SAMPLE_VALUES]
    if not sample or not known:
        return None
    hits = Counter(entity for value in sample if (entity := known.get(value)) is not None)
    if not hits:
        return None
    entity, count = hits.most_common(1)[0]
    return entity if count / len(sample) >= _MIN_SHARE else None
