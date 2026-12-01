"""AgentService with a scripted LLM, a fake executor and in-memory storage."""

import uuid
from pathlib import Path
from typing import Any, cast

import anyio
import pytest
from haystack.components.generators.chat import FallbackChatGenerator
from haystack.components.generators.chat.types import ChatGenerator
from haystack_integrations.components.generators.nvidia import NvidiaChatGenerator
from pydantic import SecretStr

from app.agent.datasets import DatasetFiles, RunLocalFiles, assign_variables
from app.agent.events import AgentEvent, ArtifactEvent, ToolCallEvent, ToolResultEvent
from app.agent.llm import build_chat_generator
from app.agent.prompts import MAX_STEPS_ANSWER, VERIFY_PROMPT
from app.agent.service import AgentOutcome, AgentService, AgentUnavailableError, HistoryMessage
from app.core.config import Settings
from app.db.models import Artifact, Dataset, DatasetStatus
from app.executor import ArtifactFile, ExecutionResult
from app.infra.parquet_cache import ParquetCache
from tests.fakes import FakeExecutor, FakeStorage, ScriptedChatGenerator, answer, tool_call

pytestmark = pytest.mark.anyio

WORKSPACE_ID = uuid.uuid4()
PROFILE = {"columns": [{"name": "net_worth", "dtype": "str", "non_numeric_values": [".."]}]}


def _dataset(name: str, key: str | None = "k.parquet") -> Dataset:
    return Dataset(
        id=uuid.uuid4(),
        workspace_id=WORKSPACE_ID,
        name=name,
        original_filename=f"{name}.csv",
        content_type="text/csv",
        size_bytes=1,
        upload_group_id=uuid.uuid4(),
        original_storage_key="o",
        parquet_storage_key=key,
        row_count=2,
        column_count=1,
        profile=PROFILE,
        status=DatasetStatus.READY if key else DatasetStatus.FAILED,
    )


class Run:
    """One agent turn with everything observable."""

    def __init__(self, settings: Settings, replies: list[Any], *results: ExecutionResult) -> None:
        self.generator = ScriptedChatGenerator(replies)
        self.executor = FakeExecutor(*results)
        self.storage = FakeStorage()
        self.storage.objects["balance.parquet"] = b"PAR1"
        self.storage.objects["other.parquet"] = b"PAR1"
        self.events: list[AgentEvent] = []
        self.recorded: list[ArtifactFile] = []
        self.service = AgentService(
            settings, cast(ChatGenerator, self.generator), self.executor, self.storage
        )

    async def _record(self, file: ArtifactFile) -> Artifact:
        self.recorded.append(file)
        return Artifact(id=uuid.uuid4(), filename=file.filename, content_type=file.content_type)

    async def _emit(self, event: AgentEvent) -> None:
        self.events.append(event)

    async def ask(
        self,
        question: str = "What was net worth in 2007?",
        history: list[HistoryMessage] | None = None,
    ) -> AgentOutcome:
        datasets = [_dataset("Balance", "balance.parquet"), _dataset("Other", "other.parquet")]
        return await self.service.answer(
            question,
            history=history or [],
            datasets=datasets,
            record_artifact=self._record,
            emit=self._emit,
        )


async def test_full_turn_emits_events_and_records_trace(settings: Settings) -> None:
    chart = ArtifactFile("chart_1.png", "image/png", b"\x89PNG")
    run = Run(
        settings,
        [
            tool_call("list_datasets"),
            tool_call("describe_dataset", dataset="df_balance"),
            tool_call("run_python", code="print(df_balance.shape)"),
            answer("Net worth was **NZ$949,278m**.", model="mistralai/mistral-large-4-1t-a52b"),
        ],
        ExecutionResult(stdout="(2, 1)\n", artifacts=[chart]),
    )

    outcome = await run.ask()

    assert outcome.answer == "Net worth was **NZ$949,278m**."
    assert outcome.model == "mistralai/mistral-large-4-1t-a52b"
    assert outcome.verified
    assert not outcome.reprompted
    assert (outcome.prompt_tokens, outcome.completion_tokens) == (50, 22)
    assert [entry["tool"] for entry in outcome.tool_calls] == [
        "list_datasets",
        "describe_dataset",
        "run_python",
    ]
    assert [type(e).__name__ for e in run.events] == [
        "ToolCallEvent",
        "ToolResultEvent",
        "ToolCallEvent",
        "ToolResultEvent",
        "ToolCallEvent",
        "ArtifactEvent",
        "ToolResultEvent",
    ]
    code_call = run.events[4]
    assert isinstance(code_call, ToolCallEvent)
    assert code_call.arguments == {"code": "print(df_balance.shape)"}
    assert isinstance(run.events[5], ArtifactEvent)
    assert run.events[5].call_id == code_call.call_id
    assert outcome.artifact_ids == [run.events[5].artifact_id]
    assert run.recorded == [chart]

    # Only the dataset the code referenced was downloaded and passed to the executor.
    [(_, paths)] = run.executor.calls
    assert list(paths) == ["df_balance"]


async def test_describe_dataset_returns_profile_including_codes(settings: Settings) -> None:
    run = Run(
        settings,
        [
            tool_call("describe_dataset", dataset="Balance"),
            tool_call("run_python", code="1"),
            answer("ok"),
        ],
    )

    outcome = await run.ask()

    assert '".."' in outcome.tool_calls[0]["output"]
    assert '"variable": "df_balance"' in outcome.tool_calls[0]["output"]


async def test_unknown_dataset_is_reported_to_the_model(settings: Settings) -> None:
    run = Run(
        settings,
        [
            tool_call("describe_dataset", dataset="df_missing"),
            tool_call("run_python", code="1"),
            answer("ok"),
        ],
    )

    outcome = await run.ask()

    first = outcome.tool_calls[0]
    assert first["is_error"]
    assert "Available variables: df_balance, df_other" in first["output"]


async def test_failing_code_is_returned_so_the_model_can_fix_it(settings: Settings) -> None:
    run = Run(
        settings,
        [
            tool_call("run_python", code="df_balance['missing']"),
            tool_call("run_python", code="print(df_balance.columns)"),
            answer("fixed"),
        ],
        ExecutionResult(stdout="", error="KeyError: 'missing'"),
        ExecutionResult(stdout="Index(['net_worth'])"),
    )

    outcome = await run.ask()

    failed, succeeded = outcome.tool_calls
    assert failed["is_error"]
    assert "KeyError: 'missing'" in failed["output"]
    assert not succeeded["is_error"]
    result_events = [e for e in run.events if isinstance(e, ToolResultEvent)]
    assert [e.is_error for e in result_events] == [True, False]
    # The model saw the error text in the tool message before retrying.
    tool_result = run.generator.calls[1][-1].tool_call_result
    assert tool_result is not None
    assert "KeyError" in tool_result.result
    assert outcome.verified


async def test_answer_without_code_is_sent_back_for_verification(settings: Settings) -> None:
    run = Run(
        settings,
        [
            answer("Net worth was about 900 billion."),
            tool_call("run_python", code="print(df_balance)"),
            answer("Verified: NZ$949,278m."),
        ],
        ExecutionResult(stdout="949278"),
    )

    outcome = await run.ask()

    assert outcome.reprompted
    assert outcome.verified
    assert outcome.answer == "Verified: NZ$949,278m."
    second_run_messages = run.generator.calls[1]
    assert second_run_messages[-1].text == VERIFY_PROMPT
    assert second_run_messages[-2].text == "Net worth was about 900 billion."
    assert sum(1 for m in second_run_messages if m.is_from("system")) == 1


async def test_verification_reprompt_happens_only_once(settings: Settings) -> None:
    run = Run(settings, [answer("Hello! Ask me about your data."), answer("Hello again!")])

    outcome = await run.ask("hi")

    assert len(run.generator.calls) == 2
    assert outcome.reprompted
    assert not outcome.verified
    assert outcome.answer == "Hello again!"


async def test_history_is_sent_to_the_model(settings: Settings) -> None:
    run = Run(settings, [tool_call("run_python", code="1"), answer("ok")])
    history = [
        HistoryMessage("user", "old question"),
        HistoryMessage("assistant", "old answer"),
    ]

    await run.ask("new question", history=history)

    texts = [m.text for m in run.generator.calls[0] if not m.is_from("system")]
    assert texts == ["old question", "old answer", "new question"]


async def test_history_window_keeps_only_recent_messages(settings: Settings) -> None:
    settings = settings.model_copy(update={"agent_history_messages": 1})
    run = Run(settings, [tool_call("run_python", code="1"), answer("ok")])
    history = [HistoryMessage("user", "older"), HistoryMessage("assistant", "newer")]

    await run.ask("now", history=history)

    texts = [m.text for m in run.generator.calls[0] if not m.is_from("system")]
    assert texts == ["newer", "now"]


async def test_step_limit_gives_an_honest_answer(settings: Settings) -> None:
    settings = settings.model_copy(update={"agent_max_steps": 2})
    run = Run(settings, [tool_call("run_python", code="1"), tool_call("run_python", code="2")])

    outcome = await run.ask()

    assert outcome.answer == MAX_STEPS_ANSWER
    assert not outcome.reprompted


async def test_provider_failure_becomes_llm_unavailable(settings: Settings) -> None:
    run = Run(settings, [ConnectionError("nvidia is down")])

    with pytest.raises(AgentUnavailableError) as caught:
        await run.ask()

    assert "nvidia" not in caught.value.message


async def test_fallback_model_answers_when_primary_fails(settings: Settings) -> None:
    primary = ScriptedChatGenerator([RuntimeError("429 Too Many Requests")])
    fallback = ScriptedChatGenerator(
        [tool_call("run_python", model="fallback-model", code="1"), answer("ok", "fallback-model")]
    )
    # After a failure the primary is tried again first on every step; script that too.
    primary._replies.append(RuntimeError("429 Too Many Requests"))
    generator = FallbackChatGenerator(chat_generators=[primary, fallback])
    service = AgentService(settings, generator, FakeExecutor(), FakeStorage())

    async def record(file: ArtifactFile) -> Artifact:
        raise AssertionError("no artifacts expected")

    async def emit(_: AgentEvent) -> None:
        return None

    outcome = await service.answer("q", history=[], datasets=[], record_artifact=record, emit=emit)

    assert outcome.model == "fallback-model"
    assert outcome.answer == "ok"


async def test_no_generator_configured(settings: Settings) -> None:
    service = AgentService(settings, None, FakeExecutor(), FakeStorage())

    async def record(file: ArtifactFile) -> Artifact:
        raise AssertionError

    async def emit(_: AgentEvent) -> None:
        return None

    with pytest.raises(AgentUnavailableError):
        await service.answer("q", history=[], datasets=[], record_artifact=record, emit=emit)


def test_generator_models_come_from_settings(settings: Settings) -> None:
    assert build_chat_generator(settings) is None  # no API key in test settings

    configured = settings.model_copy(
        update={
            "nvidia_api_key": SecretStr("nvapi-test"),
            "llm_model": "primary/model",
            "llm_fallback_model": "fallback/model",
        }
    )
    generator = build_chat_generator(configured)
    assert isinstance(generator, FallbackChatGenerator)
    models = [cast(NvidiaChatGenerator, g).model for g in generator.chat_generators]
    assert models == ["primary/model", "fallback/model"]

    single = build_chat_generator(configured.model_copy(update={"llm_fallback_model": None}))
    assert isinstance(single, NvidiaChatGenerator)


async def test_only_whole_variable_names_count_as_references(tmp_path: Path) -> None:
    # Guards the word boundaries: df_sales must not match inside df_sales_2024.
    storage = FakeStorage()
    storage.objects.update({"a.parquet": b"A", "b.parquet": b"B"})
    sales, sales_2024 = _dataset("Sales", "a.parquet"), _dataset("Sales 2024", "b.parquet")
    views = assign_variables([sales, sales_2024])
    files = DatasetFiles(RunLocalFiles(storage, tmp_path))

    paths = await files.for_code("print(df_sales_2024.shape)", views)

    assert list(paths) == ["df_sales_2024"]


async def test_parquet_cache_downloads_each_key_once(tmp_path: Path) -> None:
    storage = FakeStorage()
    storage.objects["k.parquet"] = b"PAR1data"
    downloads = 0
    original = storage.download_file

    async def counting(key: str, path: Path) -> None:
        nonlocal downloads
        downloads += 1
        await original(key, path)

    storage.download_file = counting  # type: ignore[method-assign]
    cache = ParquetCache(storage, tmp_path / "cache", max_bytes=1_000)

    async with anyio.create_task_group() as tasks:
        for _ in range(5):  # concurrent requests for the same file
            tasks.start_soon(cache.get, "k.parquet")
    path = await cache.get("k.parquet")

    assert downloads == 1
    assert path.read_bytes() == b"PAR1data"


async def test_parquet_cache_evicts_least_recently_used(tmp_path: Path) -> None:
    storage = FakeStorage()
    for name in ("a", "b", "c"):
        storage.objects[name] = b"x" * 400
    cache = ParquetCache(storage, tmp_path / "cache", max_bytes=1_000)

    first = await cache.get("a")
    await cache.get("b")
    await cache.get("c")  # 1,200 bytes > 1,000: the oldest (a) goes

    assert not first.exists()
    assert len(list((tmp_path / "cache").glob("*.parquet"))) == 2


def test_large_datasets_are_marked_sql_only() -> None:
    small, big = _dataset("Small"), _dataset("Big")
    small.parquet_size_bytes, big.parquet_size_bytes = 1_000, 10_000

    views = assign_variables([small, big], eager_load_max_bytes=5_000)

    assert [(v.variable, v.large) for v in views] == [("df_small", False), ("df_big", True)]


def test_variable_names_are_unique_valid_and_skip_unready_datasets() -> None:
    datasets = [
        _dataset("Household balance sheet"),
        _dataset("Household  balance-sheet!"),
        _dataset("2024"),
        _dataset("Failed upload", key=None),
    ]

    views = assign_variables(datasets)

    assert [v.variable for v in views] == [
        "df_household_balance_sheet",
        "df_household_balance_sheet_2",
        "df_2024",
    ]
    assert all(v.variable.isidentifier() for v in views)
