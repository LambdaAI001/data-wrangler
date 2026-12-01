"""Child-process entry point for SubprocessExecutor.

Run as ``python -I runner.py request.json``. It must stay standalone: it imports nothing
from ``app`` and runs with a minimal environment that holds no secrets.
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
    if sys.platform == "win32":  # no rlimits on Windows; acceptable for local development only
        return
    import resource  # POSIX only

    resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 1))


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
    """``sql(query)``: DuckDB over every dataset, each a view named by its variable."""
    import duckdb  # imported after the limits apply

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

    def sql(query: str) -> Any:
        """Run DuckDB SQL; datasets are tables named by their variables. Returns a DataFrame."""
        return con.execute(query).df()

    return sql


def main(request_path: str) -> None:
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    limit_resources(request["memory_bytes"], request["cpu_seconds"])

    import matplotlib  # imported after the limits apply

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    import pandas as pd

    pd.set_option("display.max_columns", 50)
    pd.set_option("display.max_rows", 60)
    pd.set_option("display.width", 200)

    output = CappedWriter(request["max_output_chars"])
    error: str | None = None
    namespace: dict[str, Any] = {"__name__": "__main__", "pd": pd, "np": np, "plt": plt}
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

    artifacts_dir = Path(request["artifacts_dir"])
    saved = []
    for index, number in enumerate(plt.get_fignums()[: request["max_artifacts"]], start=1):
        filename = f"chart_{index}.png"
        try:
            plt.figure(number).savefig(artifacts_dir / filename, dpi=110, bbox_inches="tight")
            saved.append(filename)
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
    main(sys.argv[1])
