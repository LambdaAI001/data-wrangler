"""Child-process entry point for SubprocessExecutor.

Run as ``python -I runner.py``. The process imports the analysis libraries first, then
reads its first message (one JSON line) from stdin, so the executor can start it before
any code is ready and the import time is not part of a run. The first message decides
what the process does:

- a run request: run it, write the result, exit (one process per run);
- ``{"mode": "session", ...}``: serve run requests, one JSON line each, until stdin
  closes. Variables persist from run to run, like a notebook; datasets are loaded when a
  request first names them. After each run the process writes ``done <id>`` on its
  original stdout (the protocol channel; the code's own output is captured, and anything
  written to file descriptor 1 goes to the process log instead).

It must stay standalone: it imports nothing from ``app`` and runs with a minimal
environment that holds no secrets.
"""

import ast
import contextlib
import functools
import io
import json
import linecache
import os
import re
import shutil
import sys
import traceback
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

CODE_FILENAME = "<code>"


class CappedWriter(io.TextIOBase):
    """Collects text up to ``limit`` characters and records whether anything was dropped."""

    def __init__(self, limit: int) -> None:
        self._parts: list[str] = []
        self._size = 0
        self._limit = limit
        self.truncated = False

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        room = self._limit - self._size
        kept = text[: max(room, 0)]
        if kept:
            self._parts.append(kept)
            self._size += len(kept)
        if len(kept) < len(text):
            self.truncated = True
        return len(text)

    def getvalue(self) -> str:
        return "".join(self._parts)


def limit_resources(memory_bytes: int, cpu_seconds: int) -> None:
    """Cap the address space, and the CPU time from now on (imports are not charged)."""
    if sys.platform == "win32":  # no rlimits on Windows; acceptable for local development only
        return
    import resource  # POSIX only

    usage = resource.getrusage(resource.RUSAGE_SELF)
    spent = int(usage.ru_utime + usage.ru_stime) + 1
    if sys.platform != "darwin":
        # macOS reserves far more address space than a process uses (hundreds of GB once
        # numpy is loaded) and refuses any RLIMIT_AS below it, so the memory cap applies on
        # Linux only: the sandbox and production. Local development on a Mac runs uncapped.
        resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
    resource.setrlimit(resource.RLIMIT_CPU, (spent + cpu_seconds, spent + cpu_seconds + 1))


def limit_session_resources(memory_bytes: int, cpu_seconds: int) -> None:
    """Cap the address space, and the CPU time of the whole session (the hard limit).

    Each run then gets its own allowance under it with :func:`allow_cpu`.
    """
    limit_resources(memory_bytes, cpu_seconds)


def allow_cpu(cpu_seconds: int) -> None:
    """Let the next run use ``cpu_seconds`` more CPU time, within the session's hard limit.

    Past the soft limit the kernel stops the process (SIGXCPU); the executor then starts
    a new session process. Wall-clock time is limited by the executor as well.
    """
    if sys.platform == "win32":
        return
    import resource

    usage = resource.getrusage(resource.RUSAGE_SELF)
    spent = int(usage.ru_utime + usage.ru_stime) + 1
    _, hard = resource.getrlimit(resource.RLIMIT_CPU)
    soft = spent + cpu_seconds
    if hard != resource.RLIM_INFINITY:
        soft = min(soft, hard)
    resource.setrlimit(resource.RLIMIT_CPU, (soft, hard))


def run_code(code: str, namespace: dict[str, Any]) -> None:
    """Execute like a notebook cell: a trailing expression's value is printed."""
    linecache.cache[CODE_FILENAME] = (len(code), None, code.splitlines(True), CODE_FILENAME)
    tree = ast.parse(code, filename=CODE_FILENAME, mode="exec")
    trailing = None
    last = tree.body[-1] if tree.body else None
    if isinstance(last, ast.Expr):
        tree.body.pop()
        trailing = ast.Expression(last.value)
    exec(compile(tree, CODE_FILENAME, "exec"), namespace)  # noqa: S102  (running code is the point)
    if trailing is not None:
        value = eval(compile(trailing, CODE_FILENAME, "eval"), namespace)  # noqa: S307
        if value is not None:
            print(repr(value))


def format_error(exc: BaseException) -> str:
    """A traceback showing only the user's code, never the runner's internals."""
    frames = [f for f in traceback.extract_tb(exc.__traceback__) if f.filename == CODE_FILENAME]
    text = "".join(traceback.format_exception_only(type(exc), exc))
    if frames:
        text = (
            "Traceback (most recent call last):\n" + "".join(traceback.format_list(frames)) + text
        )
    return text.rstrip()


class LargeDataset:
    """Stands in for a dataset too large to load as a DataFrame; explains what to do."""

    def __init__(self, variable: str) -> None:
        self._variable = variable

    def _refuse(self) -> RuntimeError:
        example = f"sql('SELECT count(*) FROM {self._variable}')"  # noqa: S608  (a hint, not a query)
        return RuntimeError(
            f"{self._variable} is too large to load into memory. Query it with SQL instead, "
            f"e.g. {example}, which returns a DataFrame."
        )

    def __getattr__(self, name: str) -> Any:
        raise self._refuse()

    def __getitem__(self, key: Any) -> Any:
        raise self._refuse()

    def __len__(self) -> int:
        raise self._refuse()

    def __repr__(self) -> str:
        return f"<{self._variable}: large dataset; query it with sql(...)>"


class SqlDatasets:
    """``sql(query)``: DuckDB over every dataset, each a view named by its variable.

    Datasets can be added between runs (a session learns of them as code names them).
    Small groups in data about people are hidden as in pandas (see SmallGroupSql).
    The connection opens on the first query: DuckDB's allocator reserves hundreds of
    megabytes of address space (more with more CPUs), which runs without SQL should not
    lose from their RLIMIT_AS budget.
    """

    def __init__(self, memory_bytes: int, groups: "SmallGroups") -> None:
        self._memory_bytes = memory_bytes
        self._groups = groups
        self._paths: dict[str, str] = {}
        self._views: set[str] = set()
        self._connection: Any = None
        self._guard: SmallGroupSql | None = None

    def add(self, variable: str, path: str) -> None:
        self._paths[variable] = path

    def _connect(self) -> Any:
        import duckdb

        return duckdb.connect(
            config={
                # Leave headroom under RLIMIT_AS for Python, pandas and the result itself.
                "memory_limit": f"{max(self._memory_bytes // (4 * 1024 * 1024), 64)}MB",
                "threads": 2,
                "autoinstall_known_extensions": False,
                "autoload_known_extensions": False,
            }
        )

    def sql(self, query: str) -> Any:
        """Run DuckDB SQL; datasets are tables named by their variables. Returns a DataFrame."""
        if self._connection is None:
            self._connection = self._connect()
        for variable, path in self._paths.items():
            if variable not in self._views:
                literal = "'" + path.replace("'", "''") + "'"
                self._connection.execute(
                    f'CREATE VIEW "{variable}" AS SELECT * FROM read_parquet({literal})'  # noqa: S608
                )
                self._views.add(variable)
        if not self._groups.active:
            return self._connection.execute(query).df()
        if self._guard is None:
            self._guard = SmallGroupSql(self._connection, self._groups)
        return self._guard.run(query)


def contains_url_key(node: Any) -> bool:
    """Whether any object anywhere in a JSON value has a ``url`` key (external data or
    images, which a chart must never load)."""
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if "url" in item:
                return True
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return False


def count_rows(spec: dict[str, Any]) -> int:
    """Rows of data inlined in a Vega-Lite spec: named datasets plus inline ``values``."""
    rows = 0
    datasets = spec.get("datasets")
    if isinstance(datasets, dict):
        rows += sum(len(v) for v in datasets.values() if isinstance(v, list))
    stack: list[Any] = [spec]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            data = item.get("data")
            if isinstance(data, dict) and isinstance(data.get("values"), list):
                rows += len(data["values"])
            stack.extend(v for k, v in item.items() if k != "datasets")
        elif isinstance(item, list):
            stack.extend(item)
    return rows


class ChartRecorder:
    """``show_chart(chart)``: saves an Altair chart as a self-contained Vega-Lite spec.

    Shares the artifact budget (count and size) with matplotlib figures, which are saved
    after the code finishes and take whatever slots are left.
    """

    def __init__(
        self, artifacts_dir: Path, max_artifacts: int, max_bytes: int, max_rows: int
    ) -> None:
        self._dir = artifacts_dir
        self._max_artifacts = max_artifacts
        self._max_bytes = max_bytes
        self._max_rows = max_rows
        self.saved: list[tuple[str, str]] = []
        """(filename, content type) of each chart saved, in order."""

    def show_chart(self, chart: Any) -> None:
        """Show an Altair chart to the user as an interactive chart."""
        to_dict = getattr(chart, "to_dict", None)
        if not callable(to_dict) or not type(chart).__module__.startswith("altair"):
            raise TypeError("show_chart() takes an Altair chart, e.g. alt.Chart(df).mark_bar()")
        if len(self.saved) >= self._max_artifacts:
            raise RuntimeError(
                f"At most {self._max_artifacts} charts can be shown per run. "
                "Combine charts or show the most important ones."
            )
        import altair as alt

        too_many = (
            f"The chart has more than {self._max_rows} rows of data. Aggregate, bin or "
            "filter the data first (e.g. groupby().sum() or sql() with GROUP BY), "
            "then chart the smaller result."
        )
        _periods_to_timestamps(chart)
        try:
            with alt.data_transformers.enable("default", max_rows=self._max_rows):
                spec = to_dict()
        except alt.MaxRowsError:
            raise ValueError(too_many) from None
        except TypeError as exc:
            raise _unserializable(exc) from None
        if not isinstance(spec, dict):
            raise TypeError("show_chart() takes an Altair chart.")
        if contains_url_key(spec):
            raise ValueError(
                "Charts cannot load external data or images (a 'url' was found). "
                "Pass a DataFrame to alt.Chart(...) instead."
            )
        if count_rows(spec) > self._max_rows:
            raise ValueError(too_many)
        try:
            body = json.dumps(spec, allow_nan=False, separators=(",", ":")).encode("utf-8")
        except ValueError:
            raise ValueError(
                "The chart data contains NaN or infinite values. Drop or fill them first."
            ) from None
        except TypeError as exc:
            raise _unserializable(exc) from None
        if len(body) > self._max_bytes:
            raise ValueError(
                f"The chart is too large ({len(body):,} bytes; the limit is "
                f"{self._max_bytes:,}). Aggregate or filter the data first."
            )
        major = alt.SCHEMA_VERSION.lstrip("v").split(".")[0]
        filename = f"chart_{len(self.saved) + 1}.vl.json"
        (self._dir / filename).write_bytes(body)
        self.saved.append((filename, f"application/vnd.vegalite.v{major}+json"))


def _unserializable(exc: TypeError) -> Exception:
    """An actionable message for chart data JSON cannot hold (other errors pass through)."""
    if "JSON serializable" not in str(exc):
        return exc
    return TypeError(
        f"The chart data has values a chart cannot show ({exc}). Convert that column "
        "first, e.g. df['col'] = df['col'].astype(str), then call show_chart again."
    )


def _periods_to_timestamps(chart: Any) -> None:
    """pandas Period columns (from ``.dt.to_period("M")``) are not JSON serializable:
    chart them as timestamps, which keeps them on a time axis."""
    import pandas as pd

    data = getattr(chart, "data", None)
    if isinstance(data, pd.DataFrame):
        periods = [c for c in data.columns if isinstance(data[c].dtype, pd.PeriodDtype)]
        if periods:
            chart.data = data.assign(**{str(c): data[c].dt.to_timestamp() for c in periods})


# Must match app.executor.artifacts (TABLE_NAME, table_filename, TABLE_DESCRIPTION_CHARS):
# the runner is standalone and cannot import them; a test keeps the two in step.
TABLE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,59}$")
TABLE_DESCRIPTION_CHARS = 300


class TableRecorder:
    """``save_table(df, name, description)``: keeps a table for later questions.

    Writes the DataFrame as Parquet into the run's artifacts directory. Bella stores it
    with the conversation after reading, profiling and scanning it like an upload, and
    later answers load it as ``df_<name>``. Saving a name again replaces that table.
    """

    def __init__(self, directory: Path, max_tables: int, max_bytes: int) -> None:
        self._dir = directory
        self._max_tables = max_tables
        self._max_bytes = max_bytes
        self.saved: dict[str, str] = {}
        """Name -> description of each table saved in this run, in order."""

    def save_table(self, df: Any, name: str, description: str = "") -> None:
        """Keep ``df`` for follow-up questions in this conversation, as ``df_<name>``."""
        import pandas as pd

        if not isinstance(df, pd.DataFrame):
            raise TypeError("save_table() takes a pandas DataFrame (sql() returns one).")
        key = re.sub(r"[^0-9a-z]+", "_", str(name).lower()).strip("_")[:60]
        if not TABLE_NAME.match(key):
            raise ValueError(
                "Name the table with letters, digits and underscores, starting with a "
                "letter, e.g. save_table(df, 'sales_clean', 'what it holds')."
            )
        if key not in self.saved and len(self.saved) >= self._max_tables:
            raise RuntimeError(f"At most {self._max_tables} tables can be saved per run.")
        frame = _plain_table(df)
        path = self._dir / f"table_{key}.parquet"
        try:
            frame.to_parquet(path, index=False)
        except Exception as exc:  # noqa: BLE001  (pyarrow raises several kinds)
            path.unlink(missing_ok=True)
            raise ValueError(
                f"The table could not be saved ({exc}). Make each column one type first, "
                "e.g. df['col'] = df['col'].astype(str)."
            ) from None
        size = path.stat().st_size
        if size > self._max_bytes:
            path.unlink()
            raise ValueError(
                f"The table is too large to save ({size:,} bytes as Parquet; the limit is "
                f"{self._max_bytes:,}). Keep the columns and rows later questions need."
            )
        self.saved[key] = " ".join(str(description).split())[:TABLE_DESCRIPTION_CHARS]


def _plain_table(df: Any) -> Any:
    """``df`` as a table of named columns: a meaningful index (a groupby's keys, say)
    becomes columns, nested column labels are joined, and period columns become
    timestamps, which every Parquet reader understands."""
    import pandas as pd

    frame = df if isinstance(df.index, pd.RangeIndex) else df.reset_index()
    if not len(frame.columns):
        raise ValueError("The table has no columns.")
    labels = [
        "_".join(str(part) for part in label if str(part))
        if isinstance(label, tuple)
        else str(label)
        for label in frame.columns
    ]
    if len(set(labels)) != len(labels):
        raise ValueError("Column names must be unique; rename the duplicates first.")
    frame = frame.set_axis(labels, axis=1)
    periods = [c for c in labels if isinstance(frame[c].dtype, pd.PeriodDtype)]
    if periods:
        frame = frame.assign(**{c: frame[c].dt.to_timestamp() for c in periods})
    return frame


PERSON_LEVEL = "bella_person_level"
"""DataFrame ``attrs`` key marking a frame whose rows are about people."""
COUNT_COLUMN = "__bella_n"

_GROUPBY_AGGREGATIONS = (
    "agg",
    "aggregate",
    "apply",
    "count",
    "describe",
    "first",
    "last",
    "max",
    "mean",
    "median",
    "min",
    "nunique",
    "prod",
    "quantile",
    "sem",
    "size",
    "std",
    "sum",
    "transform",
    "value_counts",
    "var",
)
_REDUCTIONS = (
    "count",
    "describe",
    "max",
    "mean",
    "median",
    "min",
    "mode",
    "nunique",
    "prod",
    "quantile",
    "sem",
    "std",
    "sum",
    "value_counts",
    "var",
)


class SmallGroups:
    """Hides aggregates computed over fewer than ``min_size`` rows of data about people.

    Datasets with personal-data columns hold one row per person (or per claim, policy...):
    their DataFrames carry a mark that pandas keeps through filters, column selection and
    most operations (merges, joins and concat are made to keep it too). Aggregating a
    marked frame -- groupby, pivot_table, crosstab, value_counts, or a whole-frame
    reduction such as ``.mean()`` -- hides each value that comes from fewer than
    ``min_size`` rows (NaN) and counts what it hid. Results are not marked: they are about
    groups, not people. ``sql()`` applies the same rule (see SqlDatasets).

    A safeguard against disclosing small groups by accident, not a security boundary: code
    runs in this process and could undo it, and differences between published figures, or
    ``len()`` of a filtered frame, can still reveal a small group.
    """

    def __init__(self) -> None:
        self.min_size = 0
        self.person_level: frozenset[str] = frozenset()
        self.hidden = 0
        self._depth = 0
        """>0 while an aggregation runs: its internal steps are not checked again."""
        self._forced = 0
        """>0 while crosstab runs on marked input: its internal frame counts as marked."""
        self._installed = False

    def configure(self, rule: dict[str, Any] | None) -> None:
        """Apply one run's rule (None turns the protection off) and reset the count."""
        rule = rule or {}
        self.min_size = int(rule.get("min_size", 0))
        self.person_level = frozenset(rule.get("person_level", ()))
        self.hidden = 0
        if self.active:
            self.install()

    @property
    def active(self) -> bool:
        return self.min_size > 0

    def is_marked(self, obj: Any) -> bool:
        if self._forced:
            return True
        attrs = getattr(obj, "attrs", None)
        return bool(attrs and attrs.get(PERSON_LEVEL))

    @staticmethod
    def mark(obj: Any) -> Any:
        obj.attrs[PERSON_LEVEL] = True
        return obj

    @staticmethod
    def unmark(obj: Any) -> Any:
        attrs = getattr(obj, "attrs", None)
        if attrs and PERSON_LEVEL in attrs:
            del attrs[PERSON_LEVEL]
        return obj

    @contextlib.contextmanager
    def _aggregating(self) -> Iterator[None]:
        self._depth += 1
        try:
            yield
        finally:
            self._depth -= 1

    def install(self) -> None:
        """Patch pandas, once per process; the wrappers do nothing while inactive."""
        if self._installed:
            return
        import pandas as pd
        from pandas.core.groupby.generic import DataFrameGroupBy, SeriesGroupBy

        patches: list[tuple[Any, tuple[str, ...], Callable[..., Any]]] = [
            (DataFrameGroupBy, _GROUPBY_AGGREGATIONS, self._grouped),
            (SeriesGroupBy, _GROUPBY_AGGREGATIONS, self._grouped),
            (pd.DataFrame, _REDUCTIONS, self._reduction),
            (pd.Series, _REDUCTIONS, self._reduction),
            (pd.DataFrame, ("pivot_table",), self._table),
            (pd, ("pivot_table",), self._table),
            (pd, ("crosstab",), self._crosstab),
            (pd.DataFrame, ("merge", "join"), self._combining),
            (pd, ("merge", "concat"), self._combining),
        ]
        for owner, names, wrap in patches:
            for name in names:
                if (original := getattr(owner, name, None)) is not None:
                    setattr(owner, name, wrap(original))
        self._installed = True

    def _grouped(self, method: Callable[..., Any]) -> Callable[..., Any]:
        groups = self

        @functools.wraps(method)
        def wrapper(gb: Any, *args: Any, **kwargs: Any) -> Any:
            if not groups.active or groups._depth or not groups.is_marked(gb.obj):
                return method(gb, *args, **kwargs)
            name = method.__name__
            with groups._aggregating():
                result = method(gb, *args, **kwargs)
                if name == "transform":  # one row per input row: each row's group size
                    sizes = gb.transform("size")
                elif name == "value_counts":  # the counts are the sizes
                    sizes = (
                        method(gb, *args, **{**kwargs, "normalize": False})
                        if kwargs.get("normalize")
                        else result
                    )
                else:
                    sizes = gb.size()
            if name in ("transform", "value_counts"):
                return groups._hide_where(result, sizes < groups.min_size)
            return groups._hide_small_groups(result, sizes, gb)

        return wrapper

    def _reduction(self, method: Callable[..., Any]) -> Callable[..., Any]:
        groups = self

        @functools.wraps(method)
        def wrapper(obj: Any, *args: Any, **kwargs: Any) -> Any:
            if not groups.active or groups._depth or not groups.is_marked(obj):
                return method(obj, *args, **kwargs)
            with groups._aggregating():
                result = method(obj, *args, **kwargs)
                if 0 < len(obj) < groups.min_size:
                    return groups._hide_all(result)
                if method.__name__ == "value_counts":
                    counts = (
                        method(obj, *args, **{**kwargs, "normalize": False})
                        if kwargs.get("normalize")
                        else result
                    )
                    return groups._hide_where(result, counts < groups.min_size)
            return groups.unmark(result) if hasattr(result, "attrs") else result

        return wrapper

    def _table(self, function: Callable[..., Any]) -> Callable[..., Any]:
        """pivot_table aggregates through groupby (checked there); its result is about
        groups, so it is not marked."""
        groups = self

        @functools.wraps(function)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            result = function(*args, **kwargs)
            return groups.unmark(result) if hasattr(result, "attrs") else result

        return wrapper

    def _crosstab(self, function: Callable[..., Any]) -> Callable[..., Any]:
        """crosstab builds its own unmarked frame from the inputs: it counts as marked
        when any input is."""
        groups = self

        @functools.wraps(function)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            inputs = _flat([*args[:2], kwargs.get("index"), kwargs.get("columns")])
            if not groups.active or groups._depth or not any(map(groups.is_marked, inputs)):
                return function(*args, **kwargs)
            groups._forced += 1
            try:
                result = function(*args, **kwargs)
            finally:
                groups._forced -= 1
            return groups.unmark(result)

        return wrapper

    def _combining(self, function: Callable[..., Any]) -> Callable[..., Any]:
        """merge, join and concat keep the mark when any input has it."""
        groups = self

        @functools.wraps(function)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            result = function(*args, **kwargs)
            inputs = _flat([*args, *kwargs.values()])
            if hasattr(result, "attrs") and any(map(groups.is_marked, inputs)):
                groups.mark(result)
            return result

        return wrapper

    def _hide_all(self, result: Any) -> Any:
        import numpy as np
        import pandas as pd

        self.hidden += int(getattr(result, "size", 1))
        if isinstance(result, pd.DataFrame):
            return pd.DataFrame(np.nan, index=result.index, columns=result.columns)
        if isinstance(result, pd.Series):
            return pd.Series(np.nan, index=result.index, name=result.name)
        return np.nan

    def _hide_where(self, result: Any, small: Any) -> Any:
        """``result`` with the values where ``small`` is true hidden (same shape)."""
        import pandas as pd

        mask = small.to_numpy() if isinstance(small, pd.Series | pd.DataFrame) else small
        if isinstance(result, pd.DataFrame) and mask.ndim == 1:
            self.hidden += int(mask.sum()) * result.shape[1]
            return self.unmark(result.mask(pd.Series(mask, index=result.index), axis=0))
        self.hidden += int(mask.sum())
        return self.unmark(result.mask(mask))

    def _hide_small_groups(self, result: Any, sizes: Any, gb: Any) -> Any:
        """Hide the rows of ``result`` for groups smaller than ``min_size``."""
        import pandas as pd

        if not isinstance(result, pd.DataFrame | pd.Series):
            return result
        if isinstance(sizes, pd.DataFrame):  # as_index=False: keys are columns
            sizes = sizes.set_index(list(sizes.columns[:-1]))[sizes.columns[-1]]
        small = sizes.index[sizes < self.min_size]
        if len(small) == 0:
            return self.unmark(result)
        index = result.index
        if index.equals(sizes.index) or set(small).issubset(set(index)):
            rows = index.isin(small)
        elif len(result) == len(sizes):  # one row per group, keys as columns
            rows = (sizes < self.min_size).to_numpy()
        else:  # the result cannot be lined up with its groups: hide every value
            return self._hide_all(result)
        out = result.copy()
        if isinstance(result, pd.Series):
            self.hidden += int(rows.sum())
            out[rows] = None
            return self.unmark(out)
        keys = _key_names(gb)
        values = [c for c in result.columns if c not in keys]
        self.hidden += int(rows.sum()) * len(values)
        out.loc[rows, values] = None
        return self.unmark(out)


SMALL_GROUPS = SmallGroups()
"""The process's one instance: it patches pandas, which is process-wide."""


def _flat(items: list[Any]) -> list[Any]:
    return [x for item in items for x in (item if isinstance(item, list | tuple) else [item])]


def _key_names(gb: Any) -> set[str]:
    keys = getattr(gb, "keys", None)
    if keys is None:
        return set()
    return {k for k in (keys if isinstance(keys, list) else [keys]) if isinstance(k, str)}


class SmallGroupError(Exception):
    """A query over data about people that the small-group rule cannot check."""


class SmallGroupSql:
    """The small-group rule for ``sql()``, applied by rewriting the query's syntax tree.

    A query reading a person-level view is parsed (``json_serialize_sql``). If its top-level
    SELECT aggregates, it is run with ``count(*)`` added to its columns, and the aggregate
    columns of rows from fewer than ``min_size`` rows are hidden. Aggregates anywhere else
    -- in a subquery, a CTE, a UNION, a window, or with a FILTER clause -- are refused, as
    is anything but a single SELECT: the count would not describe them. A query that does
    not aggregate returns rows about people, marked as person-level for pandas.
    """

    def __init__(self, connection: Any, groups: SmallGroups) -> None:
        self._connection = connection
        self._groups = groups
        self._aggregates: frozenset[str] = frozenset(
            name
            for (name,) in connection.execute(
                "SELECT DISTINCT function_name FROM duckdb_functions() "
                "WHERE function_type = 'aggregate'"
            ).fetchall()
        )
        self._count = self._parse(f"SELECT count(*) AS {COUNT_COLUMN}")["select_list"][0]

    def _parse(self, query: str) -> dict[str, Any]:
        tree = json.loads(
            self._connection.execute("SELECT json_serialize_sql(?)", [query]).fetchone()[0]
        )
        if tree.get("error") or len(tree.get("statements", [])) != 1:
            raise SmallGroupError(
                "Queries over data about people must be one SELECT statement "
                "(small groups are hidden from aggregates; see the instructions)."
            )
        node: dict[str, Any] = tree["statements"][0]["node"]
        return node

    def run(self, query: str) -> Any:
        groups = self._groups
        if not _mentions(query, groups.person_level):
            return self._connection.execute(query).df()
        root = self._parse(query)
        if not _tables(root) & {v.lower() for v in groups.person_level}:
            return self._connection.execute(query).df()
        columns = self._check(root)
        if columns is None:
            return groups.mark(self._connection.execute(query).df())
        root["select_list"].append(self._count)
        rewritten = self._connection.execute(
            "SELECT json_deserialize_sql(?)",
            [json.dumps({"error": False, "statements": [{"node": root}]})],
        ).fetchone()[0]
        df = self._connection.execute(rewritten).df()
        counts = df.pop(df.columns[-1])
        small = (counts < groups.min_size).to_numpy()
        hide = list(df.columns) if columns == "all" else [df.columns[i] for i in columns]
        if small.any() and hide:
            df[hide] = df[hide].astype(object)
            df.loc[small, hide] = None
            groups.hidden += int(small.sum()) * len(hide)
        return df

    def _check(self, root: dict[str, Any]) -> list[int] | str | None:
        """Positions of the top-level SELECT's aggregate columns ("all" when they cannot be
        told apart), or None when it does not aggregate; refuses what cannot be checked."""
        owned: list[dict[str, Any]] = []
        refused = self._refusal(root, root, owned)
        if refused:
            raise SmallGroupError(
                f"Small groups in data about people are hidden, and this query uses "
                f"{refused}, which cannot be checked. Aggregate in the outer SELECT only "
                f"(GROUP BY there), without FILTER clauses or window aggregates."
            )
        aggregates = root.get("type") == "SELECT_NODE" and bool(
            owned or root.get("group_expressions") or root.get("group_sets")
        )
        if not aggregates:
            return None
        select = root["select_list"]
        if any(item.get("class") == "STAR" for item in select):
            return "all"
        return [i for i, item in enumerate(select) if self._aggregates_in(item)]

    def _refusal(self, node: Any, owner: dict[str, Any], owned: list[dict[str, Any]]) -> str:
        """Walk the tree from ``node``; aggregates of the top-level SELECT go to ``owned``.
        Returns what makes the query uncheckable, or ""."""
        stack: list[tuple[Any, bool]] = [(node, True)]
        while stack:
            item, top = stack.pop()
            if isinstance(item, list):
                stack.extend((x, top) for x in item)
                continue
            if not isinstance(item, dict):
                continue
            kind = item.get("type")
            if kind == "SET_OPERATION_NODE" and self._aggregates_in(item):
                return "aggregates combined with UNION, INTERSECT or EXCEPT"
            if kind == "SELECT_NODE" and item is not owner:
                top = False
            if item.get("class") == "WINDOW" and (
                kind == "WINDOW_AGGREGATE" or item.get("function_name") in self._aggregates
            ):
                return f"the window aggregate {item.get('function_name')}() OVER (...)"
            if item.get("class") == "FUNCTION" and item.get("function_name") in self._aggregates:
                if not top:
                    return f"{item['function_name']}() inside a subquery or WITH clause"
                if item.get("filter") is not None:
                    return f"{item['function_name']}() with a FILTER clause"
                owned.append(item)
            stack.extend((v, top) for v in item.values())
        return ""

    def _aggregates_in(self, node: Any) -> bool:
        stack = [node]
        while stack:
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                if item.get("function_name") in self._aggregates:
                    return True
                stack.extend(item.values())
        return False


def _mentions(query: str, variables: frozenset[str]) -> bool:
    lowered = query.lower()
    return any(re.search(rf"\b{re.escape(v.lower())}\b", lowered) for v in variables)


def _tables(node: Any) -> set[str]:
    """Names of the tables and views a query reads, lower-cased."""
    names: set[str] = set()
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            if item.get("type") == "BASE_TABLE" and isinstance(item.get("table_name"), str):
                names.add(item["table_name"].lower())
            stack.extend(item.values())
    return names


class Interpreter:
    """Runs code in one namespace; a session keeps it from run to run."""

    def __init__(self, settings: dict[str, Any]) -> None:
        import altair as alt
        import matplotlib.pyplot as plt
        import numpy as np
        import pandas as pd

        self._settings = settings
        self._groups = SMALL_GROUPS
        self._sql = SqlDatasets(settings["memory_bytes"], self._groups)
        self.namespace: dict[str, Any] = {
            "__name__": "__main__",
            "pd": pd,
            "np": np,
            "plt": plt,
            "alt": alt,
            "sql": self._sql.sql,
        }

    def _load(self, datasets: dict[str, str]) -> None:
        import pandas as pd

        eager_limit = self._settings.get("eager_load_max_bytes", 0)
        for variable, path in datasets.items():
            self._sql.add(variable, path)
            if Path(path).stat().st_size > eager_limit:
                self.namespace[variable] = LargeDataset(variable)
                continue
            df = pd.read_parquet(path)
            if variable in self._groups.person_level:
                self._groups.mark(df)
            self.namespace[variable] = df

    def run(
        self,
        code: str,
        datasets: dict[str, str],
        artifacts_dir: Path,
        result_path: Path,
        small_groups: dict[str, Any] | None = None,
    ) -> None:
        """Run ``code`` after loading ``datasets``; write the result to ``result_path``."""
        import matplotlib.pyplot as plt

        settings = self._settings
        self._groups.configure(small_groups)
        output = CappedWriter(settings["max_output_chars"])
        error: str | None = None
        max_artifacts: int = settings["max_artifacts"]
        charts = ChartRecorder(
            artifacts_dir,
            max_artifacts=max_artifacts,
            max_bytes=settings.get("max_artifact_bytes", 5 * 1024 * 1024),
            max_rows=settings.get("max_chart_rows", 5_000),
        )
        self.namespace["show_chart"] = charts.show_chart
        tables = TableRecorder(
            artifacts_dir,
            max_tables=settings.get("max_tables", 3),
            max_bytes=settings.get("max_table_bytes", 50 * 1024 * 1024),
        )
        self.namespace["save_table"] = tables.save_table
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try:
                self._load(datasets)
                run_code(code, self.namespace)
            except BaseException as exc:  # noqa: BLE001  (everything, even SystemExit, is reported)
                error = format_error(exc)

        saved = [{"filename": name, "content_type": kind} for name, kind in charts.saved]
        room = max(max_artifacts - len(saved), 0)
        for index, number in enumerate(plt.get_fignums()[:room], start=len(saved) + 1):
            filename = f"chart_{index}.png"
            try:
                plt.figure(number).savefig(artifacts_dir / filename, dpi=110, bbox_inches="tight")
                saved.append({"filename": filename, "content_type": "image/png"})
            except Exception as exc:  # noqa: BLE001
                error = error or f"Could not save chart {index}: {exc}"
        plt.close("all")

        result = {
            "stdout": output.getvalue(),
            "output_truncated": output.truncated,
            "error": error,
            "artifacts": saved,
            "tables": [
                {"name": name, "description": description}
                for name, description in tables.saved.items()
            ],
            "hidden_values": self._groups.hidden,
        }
        # Written whole, then renamed: the executor never reads half a result.
        partial = result_path.with_name(result_path.name + ".tmp")
        partial.write_text(json.dumps(result), encoding="utf-8")
        os.replace(partial, result_path)


def _run_request(interpreter: Interpreter, request: dict[str, Any]) -> None:
    interpreter.run(
        request["code"],
        dict(request.get("datasets", {})),
        Path(request["artifacts_dir"]),
        Path(request["result_path"]),
        request.get("small_groups"),
    )


def serve_session(opening: dict[str, Any]) -> None:
    """Serve run requests until stdin closes, keeping one namespace."""
    limit_session_resources(opening["memory_bytes"], opening["session_cpu_seconds"])
    # The protocol channel is the original stdout. Stray writes to file descriptor 1 (C
    # libraries, os.write) go to the process log, never into the protocol.
    # The duplicate is not inheritable (PEP 446): processes the code starts never hold it.
    channel = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    os.dup2(2, 1)
    interpreter = Interpreter(opening)
    previous: dict[str, Any] | None = None
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        request = json.loads(line)
        if previous is not None:
            _remove_run_files(previous)  # read by the executor before it sent this request
        # This account owns the session's directory: its runs' files are created (and
        # removed) here, where the executor, in the directory's group, can only read.
        Path(request["artifacts_dir"]).mkdir(exist_ok=True)
        allow_cpu(request["cpu_seconds"])
        _run_request(interpreter, request)
        channel.write(f"done {request['id']}\n")
        previous = request


def _remove_run_files(request: dict[str, Any]) -> None:
    shutil.rmtree(request["artifacts_dir"], ignore_errors=True)
    with contextlib.suppress(OSError):
        os.unlink(request["result_path"])


def main() -> None:
    # Imported while the process waits for its request. Heavier optional libraries
    # (scipy, statsmodels, sklearn) are left to the code: preloading them would take
    # hundreds of megabytes of every run's address space limit.
    import altair  # noqa: F401
    import duckdb  # noqa: F401  (used by sql())
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot
    import numpy  # noqa: F401
    import pandas as pd
    import pyarrow.parquet  # noqa: F401  (used by pd.read_parquet)

    pd.set_option("display.max_columns", 50)
    pd.set_option("display.max_rows", 60)
    pd.set_option("display.width", 200)

    first = sys.stdin.buffer.readline()
    if not first.strip():
        return  # the executor went away without sending a request
    request = json.loads(first)
    if request.get("mode") == "session":
        serve_session(request)
        return
    # Stray writes to file descriptor 1 go to the process log, as in a session. This also
    # closes the stdout pipe here, so a process the code leaves running cannot hold it
    # open and keep the executor waiting for its end.
    os.dup2(2, 1)
    limit_resources(request["memory_bytes"], request["cpu_seconds"])
    _run_request(Interpreter(request), request)


if __name__ == "__main__":
    main()
