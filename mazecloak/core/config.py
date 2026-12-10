"""Configuration, split by who owns it.

`CloakConfig` is the daemon's contract and lives in /etc — the GUI writes it,
the daemon obeys it. `UiConfig` is theme and language, which the daemon has no
opinion about, so it stays in the user's own ~/.config where a second user on
the same machine gets their own.

Unknown keys are dropped on load rather than rejected, so a config written by a
newer version downgrades cleanly instead of refusing to start.
"""
from __future__ import annotations

import grp
import json
import math
import os
import stat
from dataclasses import dataclass, asdict, field, fields
from pathlib import Path

from mazecloak.core import paths
from mazecloak.core.fsutil import atomic_write
from mazecloak.core.identity import IdentityOptions
from mazecloak.core.interfaces import valid_ifname
from mazecloak.core.mac import FULL_RANDOM, STRATEGIES

UI_CONFIG_PATH = Path(
    os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))
) / "maze-cloak" / "ui.json"

CLONED_MODES = ("random", "per_boot", "stable")

# Rotation intervals offered in the UI, in minutes.
INTERVAL_CHOICES = (5, 10, 15, 30, 60, 120, 360, 720, 1440)

MIN_INTERVAL = 1
MAX_INTERVAL = 10080  # one week


@dataclass
class CloakConfig:
    """What the daemon does. Written by the GUI, read by the daemon."""

    # Master switch. Everything below is inert while this is False.
    enabled: bool = False

    strategy: str = FULL_RANDOM

    # Which interfaces to rotate. Empty means "every physical interface",
    # which is what a user who has never opened the Interfaces tab expects —
    # unless `interfaces_selected` is set, which marks the list as an explicit
    # choice. Without that flag, unticking the last adapter in the Interfaces
    # tab wrote [] and read back as "rotate everything".
    interfaces: list[str] = field(default_factory=list)
    interfaces_selected: bool = False

    # ── scheduling ────────────────────────────────────────────────────────
    rotate_enabled: bool = True
    rotate_minutes: int = 30
    rotate_on_start: bool = True

    # Rotating mid-tunnel tears down the link the VPN runs over, which drops
    # the tunnel and briefly exposes traffic the user believed was covered —
    # the opposite of what someone enabling this tool wants.
    pause_on_vpn: bool = True

    # Put the burned-in address back when the daemon stops. Off means a
    # randomised address outlives the tool, which is occasionally what someone
    # wants and always surprising, so it is a visible switch.
    restore_on_stop: bool = True

    # ── NetworkManager integration ────────────────────────────────────────
    # Also this tool's status flag: Maze Control Center reads the drop-in to
    # decide whether MAC randomisation is on. See core/nm.py.
    nm_integration: bool = True
    nm_wifi_scan_rand: bool = True
    # "random" (per connect) | "per_boot" (per network, until reboot)
    # | "stable" (per network, for good)
    nm_cloned_mode: str = "random"

    # ── network identity ──────────────────────────────────────────────────
    # What else names this machine on a network, written into the same
    # drop-in (see core/identity.py). Inert unless nm_integration is on.
    # On by default: a cloak that hides the adapter while announcing the
    # hostname to every DHCP server is not hiding anything.
    id_hide_hostname: bool = True
    id_rotate_dhcp_ids: bool = True
    id_ipv6_privacy: bool = True
    id_no_local_discovery: bool = True

    # ── one-shot request ──────────────────────────────────────────────────
    # Set to time.time() by the GUI to ask for an immediate rotation. The daemon
    # acts whenever the value increases, which is what lets an unprivileged
    # window trigger a privileged action without a socket or a password: it is
    # a request written to a file the daemon already watches, not a command.
    rotate_request: float = 0.0

    def sanitised(self) -> "CloakConfig":
        """Coerce and clamp anything a hand-edited file could get wrong.

        The file is group-writable and read by a root process, so every field
        is checked for type as well as range: JSON "false" is a truthy string,
        `Infinity` overflows int(), and a string where a list belongs iterates
        as characters. A field that fails falls back to its default.
        """
        defaults = CloakConfig()

        for name in ("enabled", "interfaces_selected", "rotate_enabled",
                     "rotate_on_start", "pause_on_vpn", "restore_on_stop",
                     "nm_integration", "nm_wifi_scan_rand",
                     "id_hide_hostname", "id_rotate_dhcp_ids",
                     "id_ipv6_privacy", "id_no_local_discovery"):
            if not isinstance(getattr(self, name), bool):
                setattr(self, name, getattr(defaults, name))

        if self.strategy not in STRATEGIES:
            self.strategy = FULL_RANDOM
        if self.nm_cloned_mode not in CLONED_MODES:
            self.nm_cloned_mode = "random"

        minutes = self.rotate_minutes
        if (isinstance(minutes, bool) or not isinstance(minutes, (int, float))
                or not math.isfinite(minutes)):
            minutes = defaults.rotate_minutes
        self.rotate_minutes = max(MIN_INTERVAL, min(MAX_INTERVAL,
                                                    int(minutes) or defaults.rotate_minutes))

        req = self.rotate_request
        if (isinstance(req, bool) or not isinstance(req, (int, float))
                or not math.isfinite(req) or req < 0):
            req = 0.0
        self.rotate_request = float(req)

        raw = self.interfaces if isinstance(self.interfaces, list) else []
        seen: list[str] = []
        for i in raw:
            if isinstance(i, str) and valid_ifname(i) and i not in seen:
                seen.append(i)
        self.interfaces = seen
        return self

    def identity(self) -> IdentityOptions:
        return IdentityOptions(
            hide_hostname=self.id_hide_hostname,
            rotate_dhcp_ids=self.id_rotate_dhcp_ids,
            ipv6_privacy=self.id_ipv6_privacy,
            no_local_discovery=self.id_no_local_discovery,
            cloned_mode=self.nm_cloned_mode,
        )

    def selects(self, name: str) -> bool:
        """Whether `name` is one of the interfaces to rotate."""
        if self.interfaces or self.interfaces_selected:
            return name in self.interfaces
        return True

    def to_dict(self) -> dict:
        # language_v 2: "language" is the user's choice. Before it, every save
        # wrote the language on screen, so an old "en" meant nothing chosen.
        return {**asdict(self), "language_v": 2}

    @classmethod
    def from_dict(cls, d: dict) -> "CloakConfig":
        if not isinstance(d, dict):
            return cls()
        valid = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in valid}).sanitised()


def load_config(path: Path | None = None, trusted: bool = False) -> CloakConfig:
    """Read the daemon config.

    `trusted=True` is used by the root daemon and adds a refusal to follow a
    symlink at the config path. /etc/maze-cloak is group-writable by design, so
    a `maze` member can replace config.json — which is the intended trust model,
    they can write its contents anyway — but they should not be able to aim a
    root process at an arbitrary path and have it opened. O_NOFOLLOW is the
    cheap way to keep the daemon reading the file it thinks it is reading.

    Every failure returns defaults rather than raising: the defaults are "do
    nothing", which is the safe direction for a config error to fail in.
    """
    p = path or paths.CONFIG_PATH
    try:
        # O_NOFOLLOW fails with ELOOP on a symlink rather than opening the
        # target. O_NONBLOCK keeps a FIFO planted at the path from hanging the
        # open forever, and the S_ISREG check below refuses it — and any device
        # node — before a single byte is read.
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC
        if trusted:
            flags |= os.O_NOFOLLOW
        fd = os.open(p, flags)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise PermissionError(f"{p} is not a regular file")
            chunks, size = [], 0
            while size <= _MAX_CONFIG_BYTES:
                chunk = os.read(fd, 8192)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            if size > _MAX_CONFIG_BYTES:
                raise ValueError(f"{p} is larger than {_MAX_CONFIG_BYTES} bytes")
            raw = b"".join(chunks).decode("utf-8")
        finally:
            os.close(fd)
        return CloakConfig.from_dict(json.loads(raw))
    except Exception:  # noqa: BLE001 — see the docstring: never raise
        return CloakConfig()


# A config file is a few hundred bytes. Capping the read stops a group-writable
# path from being used to make the daemon allocate without bound.
_MAX_CONFIG_BYTES = 64 * 1024


def save_config(cfg: CloakConfig, path: Path | None = None) -> None:
    """Persist the daemon's config.

    Raises PermissionError when the caller is neither root nor in the `maze`
    group — the GUI catches that and says so rather than pretending it saved.
    """
    p = path or paths.CONFIG_PATH
    # os.replace keeps the temp file's inode, so the destination inherits the
    # temp file's mode AND its ownership — both have to be set here, not just
    # the mode.
    #
    # Ownership is the half that used to be missed. tmpfiles.d declares this
    # file root:maze 0664 so that every member of the `maze` group can change
    # the settings, but a GUI save replaced it with one owned by the saving
    # user and their personal group. The permissions still looked right, and on
    # a single-user machine nothing broke — but a second `maze` member silently
    # lost the ability to save, and the file only returned to root:maze at the
    # next boot, when systemd-tmpfiles runs. Put the group back explicitly; a
    # saver outside the group keeps their own, and tmpfiles restores it at boot.
    #
    # The temp file is a fresh mkstemp() name, never a fixed one: this
    # directory is writable by every `maze` member, and a predictable
    # `config.json.tmp` could be pre-created as a symlink into another member's
    # home — see core/fsutil.py.
    try:
        maze_gid: int | None = grp.getgrnam(paths.GROUP).gr_gid
    except KeyError:
        maze_gid = None
    atomic_write(p, json.dumps(cfg.sanitised().to_dict(), indent=2),
                 mode=0o664, gid=maze_gid)


def config_writable(path: Path | None = None) -> bool:
    """Whether this process can save. Drives the GUI's limited-mode banner."""
    p = path or paths.CONFIG_PATH
    if p.exists():
        return os.access(p, os.W_OK)
    return p.parent.exists() and os.access(p.parent, os.W_OK)


# ── UI preferences (per user) ────────────────────────────────────────────────

@dataclass
class UiConfig:
    theme: str = "dark"
    language: str = "system"   # "system" or a code from gui.i18n.LANGUAGES
    start_hidden: bool = True
    notify: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


def load_ui() -> UiConfig:
    # Local import: the daemon loads this module too and has no use for the
    # GUI's string tables.
    from mazecloak.gui.i18n import SYSTEM, normalize
    try:
        d = json.loads(UI_CONFIG_PATH.read_text())
    except (OSError, ValueError):
        return UiConfig()
    ui = UiConfig()
    if not isinstance(d, dict):
        return ui
    if d.get("theme") in ("dark", "light"):
        ui.theme = d["theme"]
    lang = d.get("language")
    if lang != SYSTEM:
        code = normalize(lang)
        if code and not (code == "en" and d.get("language_v") != 2):
            ui.language = code
    for name in ("start_hidden", "notify"):
        if isinstance(d.get(name), bool):
            setattr(ui, name, d[name])
    return ui


def save_ui(cfg: UiConfig) -> None:
    try:
        UI_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        UI_CONFIG_PATH.write_text(json.dumps(cfg.to_dict(), indent=2))
    except OSError:
        pass  # a lost theme preference is not worth an error dialog
