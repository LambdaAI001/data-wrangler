"""How datasets appear to the agent: as named DataFrame variables, loaded on demand."""

import keyword
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.db.models import Dataset
from app.infra.storage import ObjectStore

_RESERVED = frozenset({"pd", "np", "plt"})


@dataclass(frozen=True, slots=True)
class AgentDataset:
    variable: str
    id: uuid.UUID
    name: str
    sheet_name: str | None
    row_count: int | None
    column_count: int | None
    profile: dict[str, Any]
    parquet_key: str


def assign_variables(datasets: Sequence[Dataset]) -> list[AgentDataset]:
    """Give each ready dataset a unique, valid Python variable name such as ``df_sales``."""
    used: set[str] = set(_RESERVED)
    views = []
    for dataset in datasets:
        if dataset.parquet_storage_key is None:
            continue
        base = "df_" + (re.sub(r"[^0-9a-zA-Z]+", "_", dataset.name).strip("_").lower() or "data")
        base = base[:60]
        variable, counter = base, 2
        while variable in used or keyword.iskeyword(variable):
            variable, counter = f"{base}_{counter}", counter + 1
        used.add(variable)
        views.append(
            AgentDataset(
                variable=variable,
                id=dataset.id,
                name=dataset.name,
                sheet_name=dataset.sheet_name,
                row_count=dataset.row_count,
                column_count=dataset.column_count,
                profile=dataset.profile or {},
                parquet_key=dataset.parquet_storage_key,
            )
        )
    return views


class DatasetFiles:
    """Downloads each dataset's Parquet file once per agent run, only when code uses it."""

    def __init__(self, storage: ObjectStore, directory: Path) -> None:
        self._storage = storage
        self._directory = directory
        self._paths: dict[str, Path] = {}

    async def for_code(self, code: str, datasets: Sequence[AgentDataset]) -> dict[str, Path]:
        referenced = [d for d in datasets if re.search(rf"\b{re.escape(d.variable)}\b", code)]
        for dataset in referenced:
            if dataset.variable not in self._paths:
                path = self._directory / f"{dataset.id}.parquet"
                await self._storage.download_file(dataset.parquet_key, path)
                self._paths[dataset.variable] = path
        return {d.variable: self._paths[d.variable] for d in referenced}
