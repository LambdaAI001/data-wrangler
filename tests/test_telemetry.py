"""Third-party telemetry stays off."""

import os
import subprocess
import sys
from pathlib import Path


def test_importing_app_disables_haystack_telemetry(tmp_path: Path) -> None:
    # Regression: with telemetry on, importing haystack created ~/.haystack and crashed
    # the API container, whose user has no home directory. A fresh interpreter is used
    # because haystack reads the setting once, at import.
    env = {k: v for k, v in os.environ.items() if k != "HAYSTACK_TELEMETRY_ENABLED"}
    env.update({"HOME": str(tmp_path / "missing"), "USERPROFILE": str(tmp_path / "missing")})
    code = (
        "import app.agent.llm\n"
        "from haystack.telemetry import _telemetry\n"
        "print(_telemetry.telemetry is None)"
    )

    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code],
        cwd=Path(__file__).parents[1],
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )

    assert result.stdout.strip() == "True"
    assert not (tmp_path / "missing").exists()
