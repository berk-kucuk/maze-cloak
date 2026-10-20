"""Atomic file replacement that never follows a link planted at a temp path.

Several of the directories this package writes into are shared — /etc/maze-cloak
is group-writable by `maze`, and /run/maze belongs to the whole suite — so a
fixed temp name such as `config.json.tmp` is a name somebody else can create
first, as a symlink to a file of their choosing. Writing to it, or chmod-ing it,
would then hit that file instead, with the writer's privileges; for the root
daemon that is an arbitrary file overwrite.

mkstemp() opens with O_CREAT|O_EXCL under a random name, so the file it returns
is always a new regular file this process created. Mode and group are set on the
open descriptor, never by path, and os.replace() renames over the destination
without following a link there either.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


def atomic_write(path: Path, data: str, mode: int = 0o644,
                 gid: int | None = None) -> None:
    """Replace `path` with `data`. Raises OSError on failure.

    `gid`, when given, is applied best-effort: a non-root caller may only hand
    the file to a group it belongs to, and failing to is not worth losing the
    write over.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp",
                               dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            os.fchmod(f.fileno(), mode)
            if gid is not None:
                try:
                    os.fchown(f.fileno(), -1, gid)
                except OSError:
                    pass
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
