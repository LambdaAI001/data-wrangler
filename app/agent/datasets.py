"""How datasets appear to the agent: as named DataFrame variables, loaded on demand."""

import keyword
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import anyio

from app.db.models import Dataset, SavedTable
from app.infra.storage import ObjectStore

_RESERVED = frozenset({"pd", "np", "plt"})


class TableNotSavedError(Exception):
    """Why a table saved with ``save_table`` was not kept; the message is for the model."""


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
    large: bool = False
    """Too large to preload as a DataFrame; reachable through sql() only."""
    column_notes: dict[str, str] = field(default_factory=dict)
    """What columns mean, as the data's owners described them."""
    saved: bool = False
    """A table Bella saved earlier in this conversation (``save_table``)."""
    description: str = ""
    """Saved tables: what it holds, as Bella described it when saving it."""
    sources: frozenset[uuid.UUID] = frozenset()
    """The uploaded or imported datasets its data comes from: itself for a dataset, the
    datasets a saved table was computed from."""


def variable_for(name: str, used: set[str]) -> str:
    """A valid Python variable for ``name`` (``df_sales``), unique among ``used``."""
    base = "df_" + (re.sub(r"[^0-9a-zA-Z]+", "_", name).strip("_").lower() or "data")
    base = base[:60]
    variable, counter = base, 2
    while variable in used or keyword.iskeyword(variable):
        variable, counter = f"{base}_{counter}", counter + 1
    return variable


def assign_variables(
    datasets: Sequence[Dataset],
    eager_load_max_bytes: int | None = None,
    saved_tables: Sequence[SavedTable] = (),
    saved_sources: Mapping[uuid.UUID, frozenset[uuid.UUID]] | None = None,
) -> list[AgentDataset]:
    """Give each ready dataset, then each saved table, a unique Python variable name such
    as ``df_sales``. Datasets come first, so a saved table never takes a dataset's name.

    ``saved_sources`` gives each saved table's source datasets (by table id).
    """
    used: set[str] = set(_RESERVED)

    def large(size: int | None) -> bool:
        return eager_load_max_bytes is not None and (size or 0) > eager_load_max_bytes

    views = []
    for dataset in datasets:
        if dataset.parquet_storage_key is None:
            continue
        variable = variable_for(dataset.name, used)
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
                column_notes=dict(dataset.column_notes or {}),
                large=large(dataset.parquet_size_bytes),
                sources=frozenset({dataset.id}),
            )
        )
    for table in saved_tables:
        variable = variable_for(table.name, used)
        used.add(variable)
        views.append(
            AgentDataset(
                variable=variable,
                id=table.id,
                name=table.name,
                sheet_name=None,
                row_count=table.row_count,
                column_count=table.column_count,
                profile=table.profile,
                parquet_key=table.parquet_storage_key,
                large=large(table.parquet_size_bytes),
                saved=True,
                description=table.description,
                sources=(saved_sources or {}).get(table.id, frozenset()),
            )
        )
    return views


class ParquetSource(Protocol):
    async def get(self, key: str) -> Path: ...


class RunLocalFiles:
    """Downloads into a directory that lives for one agent run (no cross-run cache)."""

    def __init__(self, storage: ObjectStore, directory: Path) -> None:
        self._storage = storage
        self._directory = directory

    async def get(self, key: str) -> Path:
        path = self._directory / f"{uuid.uuid5(uuid.NAMESPACE_URL, key).hex}.parquet"
        if not await anyio.Path(path).exists():
            await self._storage.download_file(key, path)
        return path


class DatasetFiles:
    """Fetches a dataset's Parquet file only when code references its variable."""

    def __init__(self, source: ParquetSource) -> None:
        self._source = source
        self._paths: dict[str, Path] = {}
        self.used: set[uuid.UUID] = set()
        """The datasets the answer's code has drawn on so far (a saved table counts as the
        datasets it came from): what a table it saves is computed from."""

    async def for_code(self, code: str, datasets: Sequence[AgentDataset]) -> dict[str, Path]:
        referenced = [d for d in datasets if re.search(rf"\b{re.escape(d.variable)}\b", code)]
        for dataset in referenced:
            self.used |= dataset.sources
            if dataset.variable not in self._paths:
                self._paths[dataset.variable] = await self._source.get(dataset.parquet_key)
        return {d.variable: self._paths[d.variable] for d in referenced}

    def forget(self, variable: str) -> None:
        """Drop a variable's file: its table was replaced, so fetch the new one."""
        self._paths.pop(variable, None)
