"""Dataset plumbing for the agent (variables, lazy files, the Parquet cache) and the LLM
client factory."""

from pathlib import Path
from typing import cast

import anyio
import pytest
from haystack.components.generators.chat import FallbackChatGenerator
from haystack_integrations.components.generators.nvidia import NvidiaChatGenerator
from pydantic import SecretStr

from app.agent.datasets import DatasetFiles, RunLocalFiles, assign_variables
from app.agent.llm import build_chat_generator
from app.core.config import Settings
from app.infra.parquet_cache import ParquetCache
from tests.fakes import FakeStorage, make_dataset

pytestmark = pytest.mark.anyio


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
    sales, sales_2024 = make_dataset("Sales", "a.parquet"), make_dataset("Sales 2024", "b.parquet")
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
    small, big = make_dataset("Small"), make_dataset("Big")
    small.parquet_size_bytes, big.parquet_size_bytes = 1_000, 10_000

    views = assign_variables([small, big], eager_load_max_bytes=5_000)

    assert [(v.variable, v.large) for v in views] == [("df_small", False), ("df_big", True)]


def test_variable_names_are_unique_valid_and_skip_unready_datasets() -> None:
    datasets = [
        make_dataset("Household balance sheet"),
        make_dataset("Household  balance-sheet!"),
        make_dataset("2024"),
        make_dataset("Failed upload", key=None),
    ]

    views = assign_variables(datasets)

    assert [v.variable for v in views] == [
        "df_household_balance_sheet",
        "df_household_balance_sheet_2",
        "df_2024",
    ]
    assert all(v.variable.isidentifier() for v in views)
