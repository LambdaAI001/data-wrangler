"""Small groups: aggregates over too few rows of data about people are hidden (runner.py)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import duckdb
import httpx
import numpy as np
import pandas as pd
import pytest
from pydantic import SecretStr

from app.agent.datasets import DatasetFiles, assign_variables
from app.agent.tools import AgentToolbox
from app.core.config import Settings
from app.db.models import Artifact
from app.executor import ArtifactFile, ExecutionResult, SmallGroupRule
from app.executor.runner import (
    COUNT_COLUMN,
    SMALL_GROUPS,
    SmallGroupError,
    SmallGroups,
    SmallGroupSql,
)
from app.executor.sandbox import SandboxExecutor
from app.executor.subprocess import SubprocessExecutor
from app.sandbox.server import SandboxSettings, create_app
from tests.executor_support import LIMITS
from tests.fakes import FakeExecutor, make_dataset

K = 5


def claims() -> pd.DataFrame:
    """Nairobi has 6 claims, Mombasa 2, Kisumu 1."""
    return pd.DataFrame(
        {
            "region": ["Nairobi"] * 6 + ["Mombasa"] * 2 + ["Kisumu"],
            "insured": [f"person {i}" for i in range(9)],
            "amount": [100.0, 200, 300, 400, 500, 600, 7000, 9000, 50_000],
            "gender": ["F", "M", "F", "M", "F", "M", "F", "F", "M"],
        }
    )


@pytest.fixture
def groups() -> Iterator[SmallGroups]:
    SMALL_GROUPS.configure({"min_size": K, "person_level": ["df_claims"]})
    yield SMALL_GROUPS
    SMALL_GROUPS.configure(None)


@pytest.fixture
def people(groups: SmallGroups) -> pd.DataFrame:
    df = claims()
    groups.mark(df)
    return df


# -- pandas -------------------------------------------------------------------------------


def test_group_means_from_too_few_rows_are_hidden(
    groups: SmallGroups, people: pd.DataFrame
) -> None:
    means = people.groupby("region")["amount"].mean()

    assert means["Nairobi"] == 350
    assert np.isnan(means["Mombasa"])
    assert np.isnan(means["Kisumu"])
    assert groups.hidden == 2


def test_keys_stay_visible_when_groups_are_columns(
    groups: SmallGroups, people: pd.DataFrame
) -> None:
    totals = people.groupby("region", as_index=False).agg(total=("amount", "sum"))

    assert list(totals["region"]) == ["Kisumu", "Mombasa", "Nairobi"]
    assert totals["total"].isna().tolist() == [True, True, False]


def test_small_counts_are_hidden(groups: SmallGroups, people: pd.DataFrame) -> None:
    counts = people["region"].value_counts()
    shares = people["region"].value_counts(normalize=True)
    sizes = people.groupby("region").size()

    assert counts["Nairobi"] == 6
    assert counts[["Mombasa", "Kisumu"]].isna().all()
    assert shares[["Mombasa", "Kisumu"]].isna().all()
    assert sizes.isna().tolist() == [True, True, False]


def test_a_reduction_over_a_small_selection_is_hidden(people: pd.DataFrame) -> None:
    mombasa = people[people["region"] == "Mombasa"]

    assert np.isnan(mombasa["amount"].mean())
    assert mombasa[["amount"]].sum().isna().all()
    assert people["amount"].max() == 50_000  # nine rows: shown


def test_crosstabs_and_pivot_tables_hide_small_cells(people: pd.DataFrame) -> None:
    table = pd.crosstab(people["region"], people["gender"])
    pivot = people.pivot_table(index="region", values="amount", aggfunc="mean")

    assert table.isna().all().all()  # every region x gender cell has under five claims
    # The hidden groups' rows are all NaN, which pivot_table drops (dropna=True).
    assert pivot["amount"].to_dict() == {"Nairobi": 350}


def test_the_mark_follows_the_rows_but_not_the_aggregates(
    groups: SmallGroups, people: pd.DataFrame
) -> None:
    policies = pd.DataFrame({"region": ["Nairobi", "Mombasa"], "office": ["HQ", "Coast"]})
    merged = people.merge(policies, on="region")
    totals = people.groupby("region")["amount"].sum()

    assert groups.is_marked(merged)
    assert groups.is_marked(people[people["amount"] > 0][["region", "amount"]])
    assert not groups.is_marked(totals)
    assert totals.sum() == 2_100  # three rows, but an aggregate: not checked again


def test_frames_not_about_people_are_left_alone(groups: SmallGroups) -> None:
    rates = pd.DataFrame({"region": ["a", "b"], "rate": [0.1, 0.2]})

    assert rates.groupby("region")["rate"].mean().tolist() == [0.1, 0.2]
    assert groups.hidden == 0


def test_nothing_is_hidden_without_a_rule(people: pd.DataFrame) -> None:
    SMALL_GROUPS.configure(None)

    assert people.groupby("region")["amount"].mean().notna().all()


# -- SQL ----------------------------------------------------------------------------------


@pytest.fixture
def sql(groups: SmallGroups, tmp_path: Path) -> Iterator[Any]:
    path = tmp_path / "claims.parquet"
    claims().to_parquet(path)
    connection = duckdb.connect()
    connection.execute(f"CREATE VIEW df_claims AS SELECT * FROM read_parquet('{path}')")  # noqa: S608
    connection.execute("CREATE VIEW df_rates AS SELECT 'Kisumu' AS region, 0.1 AS rate")
    guard = SmallGroupSql(connection, groups)
    yield guard.run
    connection.close()


def test_sql_hides_aggregates_of_small_groups(groups: SmallGroups, sql: Any) -> None:
    df = sql(
        "SELECT region, count(*) AS claims, avg(amount) AS mean FROM df_claims "
        "GROUP BY region ORDER BY region"
    )

    assert list(df.columns) == ["region", "claims", "mean"]
    assert list(df["region"]) == ["Kisumu", "Mombasa", "Nairobi"]
    assert df[["claims", "mean"]].isna().sum().tolist() == [2, 2]
    assert df.loc[2, "mean"] == 350
    assert groups.hidden == 4


def test_sql_hides_a_whole_table_aggregate_over_a_small_selection(sql: Any) -> None:
    df = sql("SELECT max(amount) AS top FROM df_claims WHERE region = 'Kisumu'")

    assert COUNT_COLUMN not in df.columns
    assert df["top"].isna().all()


def test_sql_row_results_are_marked_for_pandas(groups: SmallGroups, sql: Any) -> None:
    rows = sql("SELECT region, amount FROM df_claims WHERE amount > 150")

    assert groups.is_marked(rows)
    assert rows.groupby("region")["amount"].mean().isna().sum() == 2


@pytest.mark.parametrize(
    ("query", "reason"),
    [
        (
            "SELECT * FROM (SELECT region, avg(amount) AS m FROM df_claims GROUP BY region)",
            "inside a subquery",
        ),
        (
            "WITH t AS (SELECT region, sum(amount) AS s FROM df_claims GROUP BY region) "
            "SELECT * FROM t",
            "inside a subquery or WITH",
        ),
        ("SELECT region, avg(amount) OVER (PARTITION BY region) FROM df_claims", "window"),
        ("SELECT sum(amount) FILTER (WHERE region = 'Kisumu') FROM df_claims", "FILTER"),
        (
            "SELECT count(*) FROM df_claims UNION ALL SELECT count(*) FROM df_claims",
            "UNION",
        ),
        ("SELECT 1; SELECT avg(amount) FROM df_claims", "one SELECT"),
        ("CREATE TABLE copy AS SELECT * FROM df_claims", "one SELECT"),
    ],
)
def test_sql_refuses_what_it_cannot_check(sql: Any, query: str, reason: str) -> None:
    with pytest.raises(SmallGroupError, match=reason):
        sql(query)


def test_sql_over_other_tables_is_untouched(groups: SmallGroups, sql: Any) -> None:
    df = sql("WITH r AS (SELECT avg(rate) AS m FROM df_rates) SELECT * FROM r")

    assert df["m"].tolist() == [0.1]
    assert not groups.is_marked(df)


def test_sql_aggregates_with_having_and_ordering(sql: Any) -> None:
    df = sql(
        "SELECT region, sum(amount) AS total FROM df_claims GROUP BY ALL "
        "HAVING count(*) > 1 ORDER BY sum(amount) DESC"
    )

    assert list(df["region"]) == ["Mombasa", "Nairobi"]
    assert df["total"].isna().tolist() == [True, False]


# -- through the executor -----------------------------------------------------------------


@pytest.mark.anyio
async def test_a_run_reports_what_it_hid(tmp_path: Path) -> None:
    path = tmp_path / "claims.parquet"
    claims().to_parquet(path)
    code = (
        "print(df_claims.groupby('region')['amount'].mean().round(1).to_dict())\n"
        "print(sql('SELECT region, min(amount) AS low FROM df_claims GROUP BY 1 ORDER BY 1'))"
    )
    executor = SubprocessExecutor(LIMITS)

    result = await executor.execute(
        code, {"df_claims": path}, 30, SmallGroupRule(K, frozenset({"df_claims"}))
    )
    plain = await executor.execute(code, {"df_claims": path}, 30)

    assert result.error is None, result.error
    assert "'Kisumu': nan" in result.stdout
    assert "'Nairobi': 350.0" in result.stdout
    assert result.hidden_values == 4
    assert plain.hidden_values == 0
    assert "'Kisumu': 50000.0" in plain.stdout


@pytest.mark.anyio
async def test_a_refused_query_is_an_error_the_model_can_act_on(tmp_path: Path) -> None:
    path = tmp_path / "claims.parquet"
    claims().to_parquet(path)

    result = await SubprocessExecutor(LIMITS).execute(
        "sql('SELECT avg(amount) OVER () FROM df_claims')",
        {"df_claims": path},
        30,
        SmallGroupRule(K, frozenset({"df_claims"})),
    )

    assert result.error is not None
    assert "SmallGroupError" in result.error
    assert "Aggregate in the outer SELECT" in result.error


@pytest.mark.anyio
async def test_a_session_applies_each_runs_rule(tmp_path: Path) -> None:
    path = tmp_path / "claims.parquet"
    claims().to_parquet(path)
    rule = SmallGroupRule(K, frozenset({"df_claims"}))
    mean = "print(df_claims.groupby('region')['amount'].mean().isna().sum())"

    async with SubprocessExecutor(LIMITS).session() as session:
        first = await session.execute(mean, {"df_claims": path}, 30, rule)
        off = await session.execute(mean, {"df_claims": path}, 30, None)
        again = await session.execute(mean, {"df_claims": path}, 30, rule)

    assert (first.stdout.strip(), first.hidden_values) == ("2", 2)
    assert (off.stdout.strip(), off.hidden_values) == ("0", 0)
    assert (again.stdout.strip(), again.hidden_values) == ("2", 2)


@pytest.mark.anyio
async def test_the_sandbox_carries_the_rule_and_the_count(tmp_path: Path) -> None:
    path = tmp_path / "claims.parquet"
    claims().to_parquet(path)
    app = create_app(SandboxSettings(token=SecretStr("token"), log_json=False))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://sandbox"
    ) as http:
        sandbox = SandboxExecutor(
            http, "http://sandbox", "token", max_artifacts=1, max_artifact_bytes=1_000_000
        )
        result = await sandbox.execute(
            "print(df_claims['region'].value_counts().to_dict())",
            {"df_claims": path},
            timeout_s=30,
            small_groups=SmallGroupRule(K, frozenset({"df_claims"})),
        )

    assert result.error is None, result.error
    assert result.hidden_values == 2
    assert "'Nairobi': 6.0" in result.stdout


# -- the rule on the wire -----------------------------------------------------------------


def test_the_rule_round_trips() -> None:
    rule = SmallGroupRule(5, frozenset({"df_b", "df_a"}))

    assert rule.to_request() == {"min_size": 5, "person_level": ["df_a", "df_b"]}
    assert SmallGroupRule.from_request(rule.to_request()) == rule
    assert SmallGroupRule.from_request(None) is None


@pytest.mark.parametrize(
    "value",
    [
        [],
        {"min_size": "5"},
        {"min_size": True},
        {"min_size": 101},
        {"min_size": -1},
        {"min_size": 5, "person_level": "df_a"},
        {"min_size": 5, "person_level": ["df a; drop"]},
    ],
)
def test_malformed_rules_are_refused(value: object) -> None:
    with pytest.raises(ValueError, match="must be"):
        SmallGroupRule.from_request(value)


# -- what the agent sends and is told -----------------------------------------------------


class Paths:
    async def get(self, key: str) -> Path:
        return Path("/data") / key


async def _record(file: ArtifactFile) -> Artifact:
    raise AssertionError("no charts here")


async def _emit(event: object) -> None:
    return None


def toolbox(settings: Settings, executor: FakeExecutor, min_group_size: int) -> AgentToolbox:
    people = make_dataset("Claims", "claims.parquet")
    people.profile = {
        "pii_scanned": True,
        "columns": [{"name": "insured", "dtype": "str", "pii": "PERSON"}],
    }
    rates = make_dataset("Rates", "rates.parquet")
    return AgentToolbox(
        assign_variables([people, rates], eager_load_max_bytes=10**9),
        DatasetFiles(Paths()),
        executor,
        _record,
        _emit,
        settings,
        min_group_size=min_group_size,
    )


@pytest.mark.anyio
async def test_datasets_with_personal_data_are_person_level(settings: Settings) -> None:
    executor = FakeExecutor()

    await toolbox(settings, executor, 5).run_python("df_claims.merge(df_rates)")
    await toolbox(settings, executor, 0).run_python("df_claims.merge(df_rates)")

    assert executor.rules == [SmallGroupRule(5, frozenset({"df_claims"})), None]


@pytest.mark.anyio
async def test_the_model_is_told_what_was_hidden_before_the_output(settings: Settings) -> None:
    executor = FakeExecutor(ExecutionResult(stdout="Kisumu NaN", hidden_values=3))

    output = await toolbox(settings, executor, 5).run_python("print(df_claims)")

    assert output.startswith("Small groups: 3 values computed from fewer than 5 rows")
    assert "never estimate" in output
    assert output.index("Small groups") < output.index("Output:")
