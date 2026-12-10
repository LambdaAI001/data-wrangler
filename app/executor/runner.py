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
import io
import json
import linecache
import os
import shutil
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
    The connection opens on the first query: DuckDB's allocator reserves hundreds of
    megabytes of address space (more with more CPUs), which runs without SQL should not
    lose from their RLIMIT_AS budget.
    """

    def __init__(self, memory_bytes: int) -> None:
        self._memory_bytes = memory_bytes
        self._paths: dict[str, str] = {}
        self._views: set[str] = set()
        self._connection: Any = None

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
        return self._connection.execute(query).df()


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


class Interpreter:
    """Runs code in one namespace; a session keeps it from run to run."""

    def __init__(self, settings: dict[str, Any]) -> None:
        import altair as alt
        import matplotlib.pyplot as plt
        import numpy as np
        import pandas as pd

        self._settings = settings
        self._sql = SqlDatasets(settings["memory_bytes"])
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
            small = Path(path).stat().st_size <= eager_limit
            self.namespace[variable] = pd.read_parquet(path) if small else LargeDataset(variable)

    def run(
        self, code: str, datasets: dict[str, str], artifacts_dir: Path, result_path: Path
    ) -> None:
        """Run ``code`` after loading ``datasets``; write the result to ``result_path``."""
        import matplotlib.pyplot as plt

        settings = self._settings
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
