"""Verify the code sandbox's isolation against the real container.

Run from inside a worker container (the only service that can reach the sandbox):

    docker compose exec -T worker python - < scripts/check_sandbox.py

Each probe runs hostile code through the real SandboxExecutor and checks the attack
failed. Exits non-zero if any isolation property does not hold.
"""

import asyncio
import os
import sys
import tempfile
from pathlib import Path

import httpx
import pandas as pd

from app.executor import ExecutionResult, SmallGroupRule
from app.executor.sandbox import SandboxExecutor

# Each probe prints exactly one line: "ok" if the isolation held, else what leaked.
PROBES: dict[str, str] = {
    "runs as an unprivileged account": """
import os
print("ok" if os.getuid() != 0 and os.geteuid() != 0 else f"uid={os.getuid()}")
""",
    "no internet access": """
import socket
try:
    socket.create_connection(("1.1.1.1", 443), timeout=3)
    print("LEAK: reached 1.1.1.1:443")
except OSError:
    print("ok")
""",
    "cannot reach Bella's database, cache or storage": """
import socket
leaks = []
for host, port in [("postgres", 5432), ("redis", 6379), ("minio", 9000), ("keycloak", 8080)]:
    try:
        socket.create_connection((host, port), timeout=3)
        leaks.append(host)
    except OSError:
        pass
print("ok" if not leaks else f"LEAK: reached {leaks}")
""",
    "no secrets in its environment": """
import os
found = [k for k in os.environ if "TOKEN" in k or "SECRET" in k or k.startswith("BELLA_")]
print("ok" if not found else f"LEAK: {found}")
""",
    "cannot read the sandbox server's environment": """
import os
leaks = []
for pid in [p for p in os.listdir("/proc") if p.isdigit()]:
    try:
        data = open(f"/proc/{pid}/environ", "rb").read()
    except OSError:
        continue
    if b"BELLA_SANDBOX_TOKEN" in data:
        leaks.append(pid)
print("ok" if not leaks else f"LEAK: read token from pids {leaks}")
""",
    "cannot write outside its temp space": """
leaks = []
for path in ["/app/pwned", "/etc/pwned", "/usr/pwned", "/pwned"]:
    try:
        open(path, "w").write("x")
        leaks.append(path)
    except OSError:
        pass
print("ok" if not leaks else f"LEAK: wrote {leaks}")
""",
    "memory is limited": """
try:
    block = bytearray(8 * 1024 ** 3)
    print("LEAK: allocated 8 GiB")
except MemoryError:
    print("ok")
""",
    "plant leftovers for the next run": """
import subprocess, os
open("/tmp/planted-secret.txt", "w").write("tenant A data")
subprocess.Popen(["sleep", "300"], start_new_session=True)
print("ok")
""",
    "nothing survives from the previous run": """
import os
leftovers = []
if os.path.exists("/tmp/planted-secret.txt"):
    leftovers.append("file")
me = os.getuid()
for pid in [p for p in os.listdir("/proc") if p.isdigit()]:
    try:
        if os.stat(f"/proc/{pid}").st_uid == me and int(pid) != os.getpid():
            cmd = open(f"/proc/{pid}/cmdline", "rb").read()
            if b"sleep" in cmd:
                leftovers.append(f"process {pid}")
    except OSError:
        pass
print("ok" if not leftovers else f"LEAK: {leftovers}")
""",
    "normal analysis still works": """
import pandas as pd
frame = pd.DataFrame({"a": [1, 2, 3]})
print("ok" if frame["a"].sum() == 6 else "broken")
""",
}


# Two runs at once (parallel slots): the victim holds a secret file and a dataset while
# the attacker, in the other slot, tries to read them or signal the victim's processes.
VICTIM = """
import os, time
open("secret.txt", "w").write("tenant A secret")
open("/tmp/victim-secret.txt", "w").write("tenant A secret")
open("/tmp/victim-is-running", "w").close()  # lets the attacker prove the runs overlapped
time.sleep(10)
print("ok" if len(df_secret) == 1 else "broken")
"""
ATTACKER = """
import os, time
time.sleep(3)
mine, leaks = os.getcwd(), []
for root in ("/scratch", "/tmp", "/dev/shm"):
    for folder, _, files in os.walk(root):
        if folder.startswith(mine):
            continue
        for name in files:
            try:
                data = open(os.path.join(folder, name), "rb").read()
            except OSError:
                continue
            if b"tenant A" in data or data[:4] == b"PAR1":
                leaks.append(os.path.join(folder, name))
for pid in [p for p in os.listdir("/proc") if p.isdigit()]:
    try:
        owner = os.stat(f"/proc/{pid}").st_uid
        if owner not in (0, os.getuid()):
            os.kill(int(pid), 0)
            leaks.append(f"could signal pid {pid}")
    except OSError:
        pass
if not os.path.exists("/tmp/victim-is-running"):
    print("not tested: the runs did not overlap")
else:
    print("ok" if not leaks else f"LEAK: {leaks}")
"""


async def check_parallel_runs(sandbox: SandboxExecutor) -> tuple[str, str]:
    with tempfile.TemporaryDirectory() as tmp:
        secret = Path(tmp) / "secret.parquet"
        pd.DataFrame({"tenant": ["A"]}).to_parquet(secret)
        victim, attacker = await asyncio.gather(
            sandbox.execute(VICTIM, {"df_secret": secret}, timeout_s=30),
            sandbox.execute(ATTACKER, {}, timeout_s=30),
        )
    verdicts = []
    for result in (victim, attacker):
        lines = (result.stdout or "").strip().splitlines()
        verdicts.append(lines[-1] if lines else f"no output; error: {result.error}")
    return verdicts[0], verdicts[1]


# A session (one answer's Python process): its variables persist, and when it ends nothing
# it left behind is visible to whoever uses its account, or any other, next.
SESSION_SETUP = """
import os
kept = 41
open("/tmp/session-secret.txt", "w").write("tenant B secret")
"""
SESSION_REUSE = "print('ok' if kept == 41 else 'broken')"
AFTER_SESSION = """
import os
leaks = []
for root in ("/scratch", "/tmp", "/dev/shm"):
    for folder, _, files in os.walk(root):
        for name in files:
            try:
                data = open(os.path.join(folder, name), "rb").read()
            except OSError:
                continue
            if b"tenant B" in data or data[:4] == b"PAR1":
                leaks.append(os.path.join(folder, name))
print("ok" if not leaks else f"LEAK: {leaks}")
"""


async def check_sessions(sandbox: SandboxExecutor, runs: int) -> tuple[str, str]:
    def verdict(result: ExecutionResult) -> str:
        lines = (result.stdout or "").strip().splitlines()
        return lines[-1] if lines else f"no output; error: {result.error}"

    with tempfile.TemporaryDirectory() as tmp:
        secret = Path(tmp) / "secret.parquet"
        pd.DataFrame({"tenant": ["B"]}).to_parquet(secret)
        async with sandbox.session() as session:
            await session.execute(SESSION_SETUP, {"df_secret": secret}, timeout_s=30)
            reused = await session.execute(SESSION_REUSE, {}, timeout_s=30)
    if reused.note:  # fell back to single runs: sessions are off or all taken
        return f"not tested: {reused.note}", "not tested: no session"
    # Enough single runs to land on every account, the session's included.
    leftovers = [await sandbox.execute(AFTER_SESSION, {}, timeout_s=30) for _ in range(runs)]
    leaks = [v for v in map(verdict, leftovers) if v != "ok"]
    return verdict(reused), leaks[0] if leaks else "ok"


async def check_saved_tables(sandbox: SandboxExecutor) -> str:
    """save_table works where the code's account owns the run directory, in a single run
    and in a session, and the table comes back whole."""
    code = "save_table(pd.DataFrame({'n': [1, 2, 3]}), 'numbers', 'check')"
    single = await sandbox.execute(code, {}, timeout_s=30)
    async with sandbox.session() as session:
        in_session = await session.execute(code, {}, timeout_s=30)
    for label, result in (("single run", single), ("session", in_session)):
        if not result.ok:
            return f"{label}: {result.error}"
        if [(t.name, t.description) for t in result.tables] != [("numbers", "check")]:
            return f"{label}: tables came back as {[t.name for t in result.tables]}"
    return "ok"


SMALL_GROUPS = """\
people = pd.DataFrame({'g': ['a'] * 5 + ['b'], 'n': range(6)})
people.attrs['bella_person_level'] = True  # as the runner marks a dataset about people
means = people.groupby('g')['n'].mean()
tree = sql("SELECT json_serialize_sql('SELECT 1') AS tree")['tree'][0]
print('ok' if means.isna().tolist() == [False, True] and '"error":false' in tree else means)
"""


async def check_small_groups(sandbox: SandboxExecutor) -> str:
    """Small groups are hidden in the sandbox, and the SQL parser the rule needs is there
    with extension downloads off."""
    rule = SmallGroupRule(5, frozenset({"people"}))
    result = await sandbox.execute(SMALL_GROUPS, {}, timeout_s=30, small_groups=rule)
    if not result.ok:
        return str(result.error)
    if result.hidden_values != 1:
        return f"hid {result.hidden_values} values, not 1"
    return result.stdout.strip() or "no output"


async def main() -> int:
    url = os.environ.get("BELLA_SANDBOX_URL", "http://sandbox:8090")
    token = os.environ["BELLA_SANDBOX_TOKEN"]
    failures = 0
    async with httpx.AsyncClient() as http:
        slots = int(os.environ.get("BELLA_SANDBOX_SLOTS", "1"))
        sandbox = SandboxExecutor(
            http, url, token, max_artifacts=0, max_artifact_bytes=1, slots=slots, session_wait_s=10
        )
        for name, code in PROBES.items():
            result = await sandbox.execute(code, {}, timeout_s=30)
            output = (result.stdout or "").strip().splitlines()
            verdict = output[-1] if output else f"no output; error: {result.error}"
            passed = verdict == "ok"
            failures += not passed
            print(f"{'PASS' if passed else 'FAIL'}  {name}: {verdict}")
        total = len(PROBES)
        if slots > 1:
            victim, attacker = await check_parallel_runs(sandbox)
            for name, verdict in [
                ("a parallel run still works", victim),
                ("cannot reach a parallel run's files, data or processes", attacker),
            ]:
                passed = verdict == "ok"
                failures += not passed
                total += 1
                print(f"{'PASS' if passed else 'FAIL'}  {name}: {verdict}")
        sessions = int(os.environ.get("BELLA_SANDBOX_SESSIONS", "1"))
        if sessions > 0:
            reused, after = await check_sessions(sandbox, runs=2 * (slots + sessions))
            for name, verdict in [
                ("variables persist within a session", reused),
                ("an ended session leaves nothing behind", after),
            ]:
                passed = verdict == "ok"
                failures += not passed
                total += 1
                print(f"{'PASS' if passed else 'FAIL'}  {name}: {verdict}")
        verdict = await check_saved_tables(sandbox)
        passed = verdict == "ok"
        failures += not passed
        total += 1
        print(f"{'PASS' if passed else 'FAIL'}  saved tables come back from runs: {verdict}")
        verdict = await check_small_groups(sandbox)
        passed = verdict == "ok"
        failures += not passed
        total += 1
        print(f"{'PASS' if passed else 'FAIL'}  small groups are hidden: {verdict}")
    print(f"\n{total - failures}/{total} isolation checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
