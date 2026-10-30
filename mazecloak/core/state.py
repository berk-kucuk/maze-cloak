"""The daemon's runtime report.

One direction only: the daemon writes, the GUI reads. Keeping it one-way is why
there is no socket protocol here — the GUI never asks the daemon a question, it
reads the answer the daemon already published.

Lives on tmpfs, so its absence is the honest signal that the daemon is not
running.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, asdict, field, fields
from pathlib import Path

from mazecloak.core import identity, paths
from mazecloak.core.fsutil import atomic_write


@dataclass
class IfaceState:
    mac: str = ""
    original: str = ""      # what to restore to; "" when never captured
    rotations: int = 0
    last_rotation: float = 0.0
    last_error: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class DaemonState:
    running: bool = False
    version: str = ""
    pid: int = 0
    started_at: float = 0.0
    last_rotation: float = 0.0
    next_rotation: float = 0.0
    # "" when rotating normally; otherwise why it is not — "vpn", "disabled",
    # "no-schedule". The GUI shows this verbatim-ish, so the set is small.
    paused: str = ""
    interfaces: dict[str, IfaceState] = field(default_factory=dict)
    # Network identity layers the daemon has written into the drop-in, and the
    # leaks it found that the drop-in cannot close (core/identity.py). Both are
    # empty when the drop-in is not in place.
    identity_layers: list[str] = field(default_factory=list)
    identity_findings: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["interfaces"] = {k: v.to_dict() if hasattr(v, "to_dict") else v
                           for k, v in self.interfaces.items()}
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "DaemonState":
        """Rebuild from JSON, keeping only fields of the expected type.

        The GUI reads this on a timer from inside a Qt slot, where an
        uncaught exception aborts the whole process — so a malformed file has
        to come back as defaults, never as a TypeError three calls later.
        """
        if not isinstance(d, dict):
            return cls()
        out = cls()
        _copy_typed(out, d, exclude={"interfaces", "identity_layers",
                                     "identity_findings"})
        layers = d.get("identity_layers")
        if isinstance(layers, list):
            out.identity_layers = [x for x in layers if x in identity.LAYERS]
        out.identity_findings = identity.sanitise_findings(
            d.get("identity_findings"))
        raw = d.get("interfaces")
        if isinstance(raw, dict):
            for name, s in raw.items():
                if isinstance(name, str) and isinstance(s, dict):
                    st = IfaceState()
                    _copy_typed(st, s)
                    out.interfaces[name] = st
        return out


def _copy_typed(target, src: dict, exclude: frozenset | set = frozenset()) -> None:
    """Copy fields from `src` whose JSON type matches the dataclass default."""
    for f in fields(target):
        if f.name in exclude or f.name not in src:
            continue
        default, value = getattr(target, f.name), src[f.name]
        if isinstance(default, bool):
            ok = isinstance(value, bool)
        elif isinstance(default, (int, float)):
            ok = isinstance(value, (int, float)) and not isinstance(value, bool)
            if ok:
                value = type(default)(value)
        else:
            ok = isinstance(value, type(default))
        if ok:
            setattr(target, f.name, value)


def _write_json(path: Path, payload: dict) -> None:
    """Publish a small report atomically. Failure is never fatal.

    Written as root into /run/maze, which the rest of the suite shares, so the
    temp file is a fresh mkstemp() name rather than a fixed `.json.tmp` that a
    planted symlink could redirect — see core/fsutil.py.
    """
    try:
        # 0644: every local user may read the report.
        atomic_write(path, json.dumps(payload, indent=2), mode=0o644)
    except (OSError, ValueError):
        pass  # never let a failed status write take the daemon down


def _suite_status(state: DaemonState) -> dict:
    """This tool's line in the Maze suite status contract.

    One question, answered plainly: is this machine currently using a MAC
    address other than the one burned into the adapter. Maze Guard files this
    alongside an attack so the incident report can say whether the attacker
    saw the real hardware address.
    """
    randomised = False
    if state.running and not state.paused:
        for iface in (state.interfaces or {}).values():
            mac = getattr(iface, "mac", "") or ""
            orig = getattr(iface, "original", "") or ""
            if mac and orig and mac.lower() != orig.lower():
                randomised = True
                break
            if int(getattr(iface, "rotations", 0) or 0) > 0:
                randomised = True
                break
    return {
        "app": "maze-cloak",
        "at": time.time(),
        "running": bool(state.running),
        "paused": state.paused or "",
        "mac_randomised": randomised,
        # Whether DHCP requests leave without the hostname — the identity
        # layer Maze Guard can most usefully cite next to an incident.
        "hostname_hidden": bool(state.running
                                and "hostname" in (state.identity_layers or [])),
    }


def write_state(state: DaemonState, path: Path | None = None) -> None:
    _write_json(path or paths.STATE_PATH, state.to_dict())
    # The suite report rides along with the daemon's own, so the two can never
    # drift: one write, one truth.
    _write_json(paths.STATUS_PATH, _suite_status(state))


def read_state(path: Path | None = None) -> DaemonState | None:
    """The daemon's last report, or None when it is not running.

    A state file whose mtime is far in the past means the daemon died without
    clearing it — SIGKILL, or the box lost power with /run on disk. Treating
    that as "not running" keeps the GUI from showing a rotation schedule that
    nothing is executing.
    """
    p = path or paths.STATE_PATH
    try:
        # stat before read, and both inside the try: the daemon can remove the
        # file between the two calls, and this runs inside a Qt slot.
        mtime = p.stat().st_mtime
        raw = json.loads(p.read_text())
    except (OSError, ValueError):
        return None
    state = DaemonState.from_dict(raw)
    if state.running and time.time() - mtime > _STALE_AFTER:
        state.running = False
        state.paused = "stale"
    return state


def clear_state(path: Path | None = None) -> None:
    try:
        (path or paths.STATE_PATH).unlink()
    except OSError:
        pass
    # Leave no stale claim behind: a status file outliving the daemon would
    # tell Maze Guard the MAC was randomised long after it stopped being.
    try:
        paths.STATUS_PATH.unlink()
    except OSError:
        pass


# The daemon rewrites state every tick; three missed ticks is dead, not slow.
_STALE_AFTER = 90.0


# ── original addresses, across restarts ──────────────────────────────────────

def load_originals(path: Path | None = None) -> dict[str, str]:
    """Burned-in addresses captured before the first rotation.

    Persisted because the alternative — reading the current address at startup
    — records an already-randomised address as the "original" whenever the
    daemon is restarted while active, and restore-on-stop then puts back a
    random address forever.
    """
    from mazecloak.core.mac import is_valid
    p = path or paths.ORIGINALS_PATH
    try:
        d = json.loads(p.read_text())
        return {str(k): v.lower() for k, v in d.items()
                if isinstance(v, str) and is_valid(v)}
    except (OSError, ValueError, AttributeError):
        return {}


def save_originals(originals: dict[str, str], path: Path | None = None) -> None:
    p = path or paths.ORIGINALS_PATH
    try:
        atomic_write(p, json.dumps(originals, indent=2), mode=0o600)
    except OSError:
        pass
