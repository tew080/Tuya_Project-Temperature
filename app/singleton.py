"""Single-instance guard: a second copy would duplicate every alert and data row."""
from __future__ import annotations

import os
from pathlib import Path


def acquire_lock(path: Path):
    """Return an open file handle that holds the lock (keep a reference to it for
    the whole run), or None when another instance already holds it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle  # released automatically by the OS when the process exits
