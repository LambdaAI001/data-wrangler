"""Privacy for one answer: the vault, the guarded generator, the step summary."""

from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import anyio
from haystack.components.generators.chat.types import ChatGenerator

from app.privacy.detector import PiiDetector
from app.privacy.guard import PrivacyGuard
from app.privacy.known_values import DatasetLike, ParquetSource, known_values
from app.privacy.report import build_record
from app.privacy.vault import PrivacyVault

OnMasked = Callable[[dict[str, int]], Awaitable[None]]


class PrivacySession:
    def __init__(self, detector: PiiDetector, on_masked: OnMasked) -> None:
        self.vault = PrivacyVault(detector)
        self._on_masked = on_masked
        self._reported = 0
        self._question = ""

    async def prepare(self, datasets: Sequence[DatasetLike], source: ParquetSource) -> None:
        """Load the values of the datasets' personal-data columns for exact masking."""
        self.vault.add_known(await known_values(datasets, source))

    def guard(self, generator: ChatGenerator) -> PrivacyGuard:
        return PrivacyGuard(generator, self.vault, notify=self._report)

    async def annotate(self, trace: list[dict[str, Any]], question: str) -> None:
        """Add ``model_output`` (each tool output as the model saw it, when it differs) and
        note the question for the record."""
        self._question = question

        def run() -> None:
            for entry in trace:
                output = entry.get("output")
                if isinstance(output, str):
                    masked = self.vault.mask(output)
                    if masked != output:
                        entry["model_output"] = masked

        await anyio.to_thread.run_sync(run)

    @property
    def summary(self) -> dict[str, Any]:
        """The privacy record saved with the answer (see report.py)."""
        return build_record(self.vault, self._question)

    async def _report(self) -> None:
        if self.vault.total != self._reported:
            self._reported = self.vault.total
            await self._on_masked(self.vault.counts)
