"""Child-process entry point for SubprocessExecutor.

Run as ``python -I runner.py``. The process imports the analysis libraries first, then
reads one request (JSON) from stdin, so the executor can start it before any code is
ready and the import time is not part of a run. Each process serves exactly one request.
It must stay standalone: it imports nothing from ``app`` and runs with a minimal
environment that holds no secrets.
"""

import ast
import contextlib
import io
import json
import linecache
import sys
import traceback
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
    resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
    resource.setrlimit(resource.RLIMIT_CPU, (spent + cpu_seconds, spent + cpu_seconds + 1))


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


def _sql_function(datasets: dict[str, str], memory_bytes: int) -> Any:
    """``sql(query)``: DuckDB over every dataset, each a view named by its variable.

    The connection opens on the first query: DuckDB's allocator reserves hundreds of
    megabytes of address space (more with more CPUs), which runs without SQL should not
    lose from their RLIMIT_AS budget.
    """
    import duckdb

    connection: list[Any] = []

    def connect() -> Any:
        con = duckdb.connect(
            config={
                # Leave headroom under RLIMIT_AS for Python, pandas and the result itself.
                "memory_limit": f"{max(memory_bytes // (4 * 1024 * 1024), 64)}MB",
                "threads": 2,
                "autoinstall_known_extensions": False,
                "autoload_known_extensions": False,
            }
        )
        for variable, path in datasets.items():
            literal = "'" + path.replace("'", "''") + "'"
            con.execute(f'CREATE VIEW "{variable}" AS SELECT * FROM read_parquet({literal})')  # noqa: S608
        return con

    def sql(query: str) -> Any:
        """Run DuckDB SQL; datasets are tables named by their variables. Returns a DataFrame."""
        if not connection:
            connection.append(connect())
        return connection[0].execute(query).df()

    return sql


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


def main() -> None:
    # Imported while the process waits for its request. Heavier optional libraries
    # (scipy, statsmodels, sklearn) are left to the code: preloading them would take
    # hundreds of megabytes of every run's address space limit.
    import altair as alt
    import duckdb  # noqa: F401  (used by sql())
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    import pandas as pd
    import pyarrow.parquet  # noqa: F401  (used by pd.read_parquet)

    pd.set_option("display.max_columns", 50)
    pd.set_option("display.max_rows", 60)
    pd.set_option("display.width", 200)

    raw = sys.stdin.buffer.read()
    if not raw:
        return  # the executor went away without sending a request
    request = json.loads(raw)
    limit_resources(request["memory_bytes"], request["cpu_seconds"])

    output = CappedWriter(request["max_output_chars"])
    error: str | None = None
    artifacts_dir = Path(request["artifacts_dir"])
    max_artifacts: int = request["max_artifacts"]
    charts = ChartRecorder(
        artifacts_dir,
        max_artifacts=max_artifacts,
        max_bytes=request.get("max_artifact_bytes", 5 * 1024 * 1024),
        max_rows=request.get("max_chart_rows", 5_000),
    )
    namespace: dict[str, Any] = {
        "__name__": "__main__",
        "pd": pd,
        "np": np,
        "plt": plt,
        "alt": alt,
        "show_chart": charts.show_chart,
    }
    eager_limit = request.get("eager_load_max_bytes", 0)
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        try:
            datasets: dict[str, str] = request["datasets"]
            namespace["sql"] = _sql_function(datasets, request["memory_bytes"])
            for variable, path in datasets.items():
                small = Path(path).stat().st_size <= eager_limit
                namespace[variable] = pd.read_parquet(path) if small else LargeDataset(variable)
            run_code(request["code"], namespace)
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
    }
    Path(request["result_path"]).write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main()
