"""The accounts code runs as in the sandbox: one per parallel slot."""

import os
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class RunAs:
    """An unprivileged OS account to run code as (POSIX only; used by the sandbox)."""

    uid: int
    gid: int


# Runs as the code's account after every execution: kills every process that account
# still has (including daemons the code forked) and deletes every file it left in the
# shared temp directories, so nothing survives into the next tenant's run.
PURGE_SCRIPT = """
import os, shutil, signal, sys
try:
    os.kill(-1, signal.SIGKILL)  # every process of this uid except this one
except ProcessLookupError:
    pass
for root in sys.argv[1:]:
    try:
        entries = list(os.scandir(root))
    except OSError:
        continue
    for entry in entries:
        try:
            if entry.stat(follow_symlinks=False).st_uid != os.getuid():
                continue
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path, ignore_errors=True)
            else:
                os.unlink(entry.path)
        except OSError:
            pass
"""


def hand_over(paths: list[Path], run_as: RunAs) -> None:
    """Give the code's account the run directory, shared with the server's group only.

    Directories are setgid (2750), so what the code writes there keeps the server's group
    and the server can read results; other accounts (parallel slots) cannot enter.
    """
    if sys.platform == "win32":
        raise RuntimeError("Running code as another user is only supported on POSIX systems.")
    server_group = os.getgid()
    for path in paths:
        if path.is_dir():  # before chown: the server cannot chmod what it no longer owns
            path.chmod(0o2750)
        os.chown(path, run_as.uid, server_group)
