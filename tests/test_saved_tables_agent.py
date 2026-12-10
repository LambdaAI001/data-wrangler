"""Tables the agent saves (save_table) and the ones it kept earlier in the conversation."""

import json
import uuid
from collections.abc import Mapping
from typing import Any, cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator

from app.agent.datasets import TableNotSavedError, assign_variables
from app.agent.events import AgentEvent, TableSavedEvent, ToolResultEvent
from app.agent.service import AgentOutcome, AgentService, KeepTable
from app.core.config import Settings
from app.db.models import Artifact, SavedTable
from app.executor import ArtifactFile, ExecutionResult, TableFile
from tests.fakes import (
    FakeExecutor,
    FakeStorage,
    ScriptedChatGenerator,
    answer,
    make_dataset,
    tool_call,
)

pytestmark = pytest.mark.anyio

CLEAN = TableFile("claims_clean", "claims with numeric amounts", b"PAR1 table PAR1")


def saved_table(name: str, key: str, *, description: str = "") -> SavedTable:
    return SavedTable(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        name=name,
        description=description,
        parquet_storage_key=key,
        parquet_size_bytes=10,
        row_count=3,
        column_count=2,
        profile={"columns": [{"name": "insured", "dtype": "str", "pii": "PERSON"}]},
    )


class Keeper:
    """Stands in for SavedTableStore: records what it was asked to keep."""

    def __init__(self, storage: FakeStorage | None = None, refuse: str | None = None) -> None:
        self.kept: list[tuple[TableFile, frozenset[uuid.UUID], Mapping[str, str]]] = []
        self._storage = storage
        self._refuse = refuse

    async def __call__(
        self, table: TableFile, sources: frozenset[uuid.UUID], known: Mapping[str, str]
    ) -> SavedTable:
        if self._refuse is not None:
            raise TableNotSavedError(self._refuse)
        self.kept.append((table, sources, known))
        key = f"tables/{uuid.uuid4()}.parquet"
        if self._storage is not None:
            self._storage.objects[key] = table.data
        return saved_table(table.name, key)


class Turn:
    def __init__(self, settings: Settings, replies: list[Any], *results: ExecutionResult) -> None:
        self.executor = FakeExecutor(*results)
        self.storage = FakeStorage()
        self.claims = make_dataset("Claims", "claims.parquet")
        self.storage.objects["claims.parquet"] = b"PAR1"
        self.events: list[AgentEvent] = []
        self.service = AgentService(
            settings,
            cast(ChatGenerator, ScriptedChatGenerator(replies)),
            self.executor,
            self.storage,
        )

    async def _record(self, file: ArtifactFile) -> Artifact:
        return Artifact(id=uuid.uuid4(), filename=file.filename, content_type=file.content_type)

    async def _emit(self, event: AgentEvent) -> None:
        self.events.append(event)

    async def ask(
        self,
        keep_table: KeepTable | None,
        saved: list[SavedTable] | None = None,
        sources: dict[uuid.UUID, frozenset[uuid.UUID]] | None = None,
    ) -> AgentOutcome:
        return await self.service.answer(
            "Clean the claims and total them",
            history=[],
            datasets=[self.claims],
            record_artifact=self._record,
            emit=self._emit,
            saved_tables=saved or [],
            saved_sources=sources,
            keep_table=keep_table,
        )

    def outputs(self) -> list[str]:
        return [e.output for e in self.events if isinstance(e, ToolResultEvent)]


async def test_a_saved_table_is_kept_with_the_datasets_it_came_from(settings: Settings) -> None:
    turn = Turn(
        settings,
        [
            tool_call("run_python", code="save_table(df_claims.dropna(), 'claims_clean')"),
            answer("Saved the cleaned claims."),
        ],
        ExecutionResult(stdout="", tables=[CLEAN]),
    )
    keeper = Keeper()

    await turn.ask(keeper)

    [(table, sources, _)] = keeper.kept
    assert table == CLEAN
    assert sources == {turn.claims.id}
    [event] = [e for e in turn.events if isinstance(e, TableSavedEvent)]
    assert (event.name, event.variable, event.rows) == ("claims_clean", "df_claims_clean", 3)
    assert event.personal_data == ["PERSON"]
    [output] = turn.outputs()
    assert "claims_clean: saved as df_claims_clean (3 rows, 2 columns)" in output
    assert "Personal data columns (masked like any dataset's): PERSON" in output


async def test_a_failed_run_keeps_no_tables(settings: Settings) -> None:
    turn = Turn(
        settings,
        [tool_call("run_python", code="save_table(df_claims, 'x')\n1/0"), answer("Failed.")],
        ExecutionResult(stdout="", error="ZeroDivisionError", tables=[CLEAN]),
    )
    keeper = Keeper()

    await turn.ask(keeper)

    assert keeper.kept == []
    assert "only by runs that finish without an error" in turn.outputs()[0]


async def test_a_refused_table_is_explained_to_the_model(settings: Settings) -> None:
    turn = Turn(
        settings,
        [tool_call("run_python", code="save_table(df_claims, 'x')"), answer("Done.")],
        ExecutionResult(stdout="", tables=[CLEAN]),
    )

    await turn.ask(Keeper(refuse="This conversation already keeps 20 tables."))

    assert (
        "claims_clean: not saved. This conversation already keeps 20 tables." in (turn.outputs()[0])
    )
    assert not any(isinstance(e, TableSavedEvent) for e in turn.events)


async def test_without_a_store_nothing_is_kept(settings: Settings) -> None:
    turn = Turn(
        settings,
        [tool_call("run_python", code="save_table(df_claims, 'x')"), answer("Done.")],
        ExecutionResult(stdout="", tables=[CLEAN]),
    )

    await turn.ask(None)

    assert "Tables cannot be saved here." in turn.outputs()[0]


async def test_earlier_tables_are_listed_and_loaded_like_datasets(settings: Settings) -> None:
    earlier = saved_table("claims_clean", "tables/v1.parquet", description="numeric amounts")
    turn = Turn(
        settings,
        [
            tool_call("list_datasets"),
            tool_call("run_python", code="save_table(df_claims_clean.head(), 'top')"),
            answer("Done."),
        ],
        ExecutionResult(stdout="", tables=[TableFile("top", "", b"PAR1 x PAR1")]),
    )
    turn.storage.objects["tables/v1.parquet"] = b"PAR1"
    keeper = Keeper()

    await turn.ask(keeper, [earlier], {earlier.id: frozenset({turn.claims.id})})

    listed = json.loads(turn.outputs()[0])
    assert listed[-1]["variable"] == "df_claims_clean"
    assert listed[-1]["saved_in_this_conversation"] is True
    assert listed[-1]["description"] == "numeric amounts"
    [(_, datasets)] = turn.executor.calls
    assert list(datasets) == ["df_claims_clean"]
    # A table made from a saved table comes from that table's own sources.
    [(_, sources, _)] = keeper.kept
    assert sources == {turn.claims.id}


async def test_replacing_a_listed_table_points_later_runs_at_the_new_version(
    settings: Settings,
) -> None:
    earlier = saved_table("claims_clean", "tables/v1.parquet")
    turn = Turn(
        settings,
        [
            tool_call("run_python", code="save_table(df_claims, 'claims_clean')"),
            tool_call("run_python", code="print(len(df_claims_clean))"),
            answer("Done."),
        ],
        ExecutionResult(stdout="", tables=[CLEAN]),
        ExecutionResult(stdout="3"),
    )
    keeper = Keeper(turn.storage)

    await turn.ask(keeper, [earlier])

    # The replaced version's file is gone; the next run loads the new one.
    assert "tables/v1.parquet" not in turn.storage.downloads
    assert turn.storage.downloads[-1].startswith("tables/")
    [event] = [e for e in turn.events if isinstance(e, TableSavedEvent)]
    assert event.variable == "df_claims_clean"


def test_datasets_keep_their_names_before_saved_tables() -> None:
    sales = make_dataset("Sales", "sales.parquet")
    table = saved_table("sales", "tables/s.parquet")

    views = assign_variables([sales], None, [table], {table.id: frozenset({sales.id})})

    assert [(v.variable, v.saved) for v in views] == [("df_sales", False), ("df_sales_2", True)]
    assert views[0].sources == {sales.id}
    assert views[1].sources == {sales.id}
