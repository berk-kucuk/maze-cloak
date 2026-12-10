"""The NetworkManager drop-in — a real setting that doubles as a status flag.

Maze Control Center reads the live interface first (addr_assign_type /
permaddr) and falls back to this config: it parses /etc/NetworkManager/conf.d
as key=value and counts randomisation as on when the *effective*

    wifi.cloned-mac-address / ethernet.cloned-mac-address

is `random` or `stable` (see maze-tools, ``maze_status.mac_config_randomized``).
scan-rand-mac-address alone does not count: it only covers scanning. Writing
this file is therefore how Maze Cloak announces itself to the rest of the Maze
tools, and removing it is how it stands down. The keys are not written to
satisfy a detector — each one does what it says — and that is the coupling to
preserve if either side changes.

The two layers this file configures are complementary, not redundant:

  scan-rand-mac-address  randomises the address used while *scanning* for
                         networks, which is what leaks to every AP in range
                         whether or not the user ever associates.
  cloned-mac-address     randomises the address used once *associated*.

Timer-based rotation (core/rotator.py) is a third, independent layer for the
already-connected case, which NetworkManager does not cover.

The same file also carries the `[connection]` defaults for the network identity
layers — hostname, DHCP identifiers, IPv6 addressing, local discovery — rendered
by core/identity.py. One file rather than two so the identity layers share the
MAC layers' lifetime exactly: written while the cloak runs, gone when it stops.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from mazecloak.core import paths
from mazecloak.core.fsutil import atomic_write
from mazecloak.core.identity import IdentityOptions, render_connection

_HEADER = """# Managed by Maze Cloak — do not edit.
#
# This file is rewritten whenever Maze Cloak's settings change and removed when
# MAC randomisation is turned off. Other Maze tools read it to report whether
# randomisation is active, so deleting it by hand will make them say "Disabled"
# while the daemon is still running.
"""


def render(wifi_scan_rand: bool = True, cloned_mode: str = "random",
           identity: IdentityOptions | None = None) -> str:
    if cloned_mode not in ("random", "stable", "per_boot"):
        cloned_mode = "random"
    # per_boot is a stable address whose seed changes at boot — the MAC key is
    # still "stable"; the difference lives in connection.stable-id.
    mac_mode = "random" if cloned_mode == "random" else "stable"
    text = (
        f"{_HEADER}\n"
        "[device-mac-randomization]\n"
        f"wifi.scan-rand-mac-address={'yes' if wifi_scan_rand else 'no'}\n"
        "\n"
        "[connection-mac-randomization]\n"
        f"ethernet.cloned-mac-address={mac_mode}\n"
        f"wifi.cloned-mac-address={mac_mode}\n"
    )
    section = render_connection(identity or IdentityOptions(
        hide_hostname=False, rotate_dhcp_ids=False, ipv6_privacy=False,
        no_local_discovery=False, cloned_mode=cloned_mode))
    if section:
        text += "\n" + section
    return text


def is_active(path: Path | None = None) -> bool:
    """Whether *our* drop-in is in place.

    Deliberately narrower than the ecosystem-wide check in `detected_elsewhere`:
    this answers "did Maze Cloak write it", which is what the tool may safely
    remove.
    """
    return (path or paths.NM_DROPIN).exists()


def detected_elsewhere() -> bool:
    """Whether some *other* conf.d file already enables randomisation.

    Mirrors the detector in maze-tools so the GUI can explain a confusing case:
    Maze Control Center says "Enabled" while Maze Cloak is off, because a
    different tool — or a hand-written conf — got there first.

    Parsed as key=value like the maze-tools detector: a substring search
    counted `wifi.scan-rand-mac-address=no` (randomisation OFF) and commented
    lines as "enabled".
    """
    ours = paths.NM_DROPIN.name
    try:
        files = sorted(Path("/etc/NetworkManager/conf.d").glob("*.conf"))
    except OSError:
        return False
    for f in files:
        if f.name == ours:
            continue
        try:
            text = f.read_text(errors="ignore")
        except OSError:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line or line[0] in "#;[" or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key, val = key.strip().lower(), val.strip().lower()
            if key.endswith("cloned-mac-address") and val in ("random", "stable"):
                return True
    return False


def apply(wifi_scan_rand: bool = True, cloned_mode: str = "random",
          path: Path | None = None,
          identity: IdentityOptions | None = None) -> tuple[bool, str]:
    """Write the drop-in. Root only. Returns (ok, error)."""
    p = path or paths.NM_DROPIN
    try:
        # Atomic, so NetworkManager reloading mid-write never parses half a file.
        atomic_write(p, render(wifi_scan_rand, cloned_mode, identity), mode=0o644)
        return True, ""
    except OSError as e:
        return False, str(e)


def remove(path: Path | None = None) -> tuple[bool, str]:
    p = path or paths.NM_DROPIN
    try:
        p.unlink()
        return True, ""
    except FileNotFoundError:
        return True, ""
    except OSError as e:
        return False, str(e)


def reload_networkmanager() -> bool:
    """Ask NetworkManager to re-read conf.d. Root only — never prompts.

    `nmcli general reload` is a privileged D-Bus call: run as an ordinary user
    it raises a polkit password dialog. Since this is called from `sync_nm()`,
    which runs on every daemon tick, letting a non-root caller reach it turns a
    background loop into a stream of authentication prompts — so the euid check
    below is load-bearing, not a nicety. Anything that imports this module in a
    user context (the GUI, the test suite) gets a silent no-op.

    Best-effort even as root: the drop-in also takes effect on the next NM
    restart or reboot, so a machine without nmcli is not an error worth
    surfacing.
    """
    if os.geteuid() != 0:
        return False
    try:
        r = subprocess.run(["nmcli", "general", "reload", "conf"],
                           capture_output=True, text=True, timeout=10)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
