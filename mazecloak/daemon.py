"""Maze Cloak privileged daemon.

Runs as root under systemd. It is the only component that touches an interface,
and it never listens on anything: it reads the config file the GUI writes and
publishes a state file the GUI reads. No socket means no protocol to get wrong
and no listening surface to harden.

The config is polled by mtime rather than watched with inotify because the file
is replaced (os.replace) rather than edited in place, which is the case inotify
watches handle worst, and a one-second poll of a single stat() costs nothing.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time

from mazecloak import __version__
from mazecloak.core import nm, paths, vpn
from mazecloak.core.config import CloakConfig, load_config as _load_config
from mazecloak.core.rotator import Rotator
from mazecloak.core.state import clear_state, write_state


def load_config() -> CloakConfig:
    """Config as the daemon reads it: never through a symlink. See core/config."""
    return _load_config(trusted=True)


# How often to look for config changes and re-evaluate the schedule. Rotation
# intervals are minutes at the shortest, so this only bounds how quickly the
# daemon reacts to the GUI, not rotation accuracy.
_TICK = 2.0


def _log(msg: str) -> None:
    print(msg, flush=True)


class Daemon:
    def __init__(self) -> None:
        self.cfg: CloakConfig = load_config()
        self.rotator = Rotator(self.cfg, log=_log)
        self._config_mtime = self._mtime()
        self._stop = False

    def _mtime(self) -> float:
        try:
            return paths.CONFIG_PATH.stat().st_mtime
        except OSError:
            return 0.0

    def _reload_if_changed(self) -> None:
        mtime = self._mtime()
        if mtime == self._config_mtime:
            return
        self._config_mtime = mtime
        old = self.cfg
        self.cfg = load_config()
        self.rotator.cfg = self.cfg
        _log(f"[config] reloaded (enabled={self.cfg.enabled}, "
             f"strategy={self.cfg.strategy}, "
             f"every={self.cfg.rotate_minutes}m)")

        # Turning the master switch on should act now, not at the next interval
        # — the user just asked for it and is watching the window.
        if self.cfg.enabled and not old.enabled:
            self.rotator.first_run()
        # Turning it off should hand the interfaces back immediately.
        elif old.enabled and not self.cfg.enabled and self.cfg.restore_on_stop:
            self.rotator.restore_all()

        # An explicit "rotate now" from the GUI. Checked after the on/off
        # handling above so that enabling the cloak and asking for a rotation in
        # the same write does not rotate twice.
        elif self.cfg.rotate_request > old.rotate_request and self.cfg.enabled:
            # Honoured even under a VPN. pause_on_vpn holds back the *timer* —
            # rotations nobody asked for at that moment. "Rotate now" is the
            # user asking, with the tunnel in plain view, and accepting the
            # few seconds it takes to reconnect.
            _log("[request] immediate rotation"
                 f"{' (VPN is up — the tunnel will reconnect)' if vpn.is_up() else ''}")
            self.rotator.rotate_all()

    def _publish(self) -> None:
        state = self.rotator.refresh_state()
        state.running = True
        state.version = __version__
        state.pid = os.getpid()
        write_state(state)

    def run(self) -> int:
        if os.geteuid() != 0:
            _log("maze-cloak daemon must run as root")
            return 1

        _log(f"Maze Cloak daemon {__version__} starting "
             f"(config={paths.CONFIG_PATH})")

        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, self._on_signal)

        self.rotator.state.started_at = time.time()
        self.rotator.sync_nm()
        self.rotator.first_run(early_done=_consume_early_marker())

        while not self._stop:
            try:
                self._reload_if_changed()
                self.rotator.tick()
                self._publish()
            except Exception as e:  # noqa: BLE001 — a bad tick must not be fatal
                _log(f"[error] tick failed: {e}")
            # Sleep in slices so a SIGTERM is answered promptly rather than
            # after the remainder of the tick.
            deadline = time.time() + _TICK
            while not self._stop and time.time() < deadline:
                time.sleep(0.2)

        return self._shutdown()

    def _on_signal(self, _signum, _frame) -> None:
        self._stop = True

    def _shutdown(self) -> int:
        reason = stop_reason()
        _log(f"Maze Cloak daemon stopping ({reason})")
        if reason != "user":
            # The machine is going down, or this unit is being restarted (a
            # package upgrade does that). Either way the network is still up:
            # NetworkManager is not ordered against this unit and leaves links
            # configured when it exits. Restoring here put the burned-in
            # address on the live link — on the same IP lease the random one
            # held — for the seconds until shutdown finished, and removing the
            # drop-in dropped the identity layers in the same window. Neither
            # buys anything: the next boot's early pass (or the restarted
            # daemon) hands out a fresh address and rewrites the drop-in.
            _log("[restore] skipped — the network is still up and the hardware "
                 "address would be sent on it; the next start re-randomises")
            clear_state()
            return 0
        if self.cfg.restore_on_stop:
            restored = self.rotator.restore_all()
            _log(f"[restore] {restored} interface(s) returned to their hardware address")
        # The drop-in is a claim that randomisation is active, so it must not
        # outlive the daemon that makes it true.
        if nm.is_active():
            nm.remove()
            nm.reload_networkmanager()
        clear_state()
        return 0


# Targets whose start job means the machine is going down.
_SHUTDOWN_TARGETS = frozenset({
    "shutdown.target", "reboot.target", "poweroff.target", "halt.target",
    "kexec.target", "final.target", "soft-reboot.target",
})


def stop_reason() -> str:
    """Why this daemon is being stopped: "shutdown", "restart", "user" or
    "unknown".

    Asked of systemd's job queue: a system shutdown queues a start job for one
    of the targets above, `systemctl restart` holds a restart job for our own
    unit until the stop half finishes. Only "user" — a plain stop or disable —
    may hand the hardware address back to a live network. Anything systemd
    cannot confirm is "unknown" and treated like a shutdown: a skipped restore
    costs nothing (the driver reloads the burned-in address at the next boot),
    a wrong one is the leak this exists to prevent.
    """
    try:
        r = subprocess.run(["systemctl", "list-jobs", "--no-legend", "--plain"],
                           capture_output=True, text=True, timeout=5)
        if r.returncode != 0:
            return "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    for line in r.stdout.splitlines():
        cols = line.split()
        if len(cols) < 3:
            continue
        unit, jtype = cols[1], cols[2]
        if unit in _SHUTDOWN_TARGETS and jtype == "start":
            return "shutdown"
        if unit == paths.SERVICE_UNIT and jtype in ("restart", "try-restart",
                                                    "reload-or-restart"):
            return "restart"
    try:
        r = subprocess.run(["systemctl", "is-system-running"],
                           capture_output=True, text=True, timeout=5)
        if r.stdout.strip() == "stopping":
            return "shutdown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return "user"


def _consume_early_marker() -> bool:
    """Whether maze-cloak-early.service ran this boot. Read once, then removed,
    so a daemon restarted hours later does its own startup rotation again."""
    try:
        paths.EARLY_MARKER.unlink()
        return True
    except OSError:
        return False


def run_early() -> int:
    """maze-cloak-early.service: one pass before NetworkManager, then exit.

    Never fails the boot. Every error is logged and the unit exits 0 — a
    network that comes up with the hardware address is a privacy problem, a
    boot that stalls on this unit would be a worse one.
    """
    if os.geteuid() != 0:
        _log("maze-cloak early pass must run as root")
        return 1
    try:
        cfg = load_config()
        if not cfg.enabled:
            _log("[early] cloak disabled — nothing to do")
            return 0
        rotator = Rotator(cfg, log=_log)
        rotated = rotator.early_boot()
        _log(f"[early] drop-in in place, {rotated} interface(s) given a "
             f"fresh address")
        try:
            paths.EARLY_MARKER.write_text(f"{time.time()}\n")
        except OSError:
            pass
    except Exception as e:  # noqa: BLE001 — see the docstring
        _log(f"[early] failed: {e}")
    return 0


def main() -> int:
    if "--version" in sys.argv:
        print(f"maze-cloak-daemon {__version__}")
        return 0
    if "--early" in sys.argv:
        return run_early()
    return Daemon().run()


if __name__ == "__main__":
    sys.exit(main())
