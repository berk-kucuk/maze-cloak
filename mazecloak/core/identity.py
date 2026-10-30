"""Network identity — everything besides the MAC that names this machine.

A random MAC hides the adapter, but a DHCP request carrying "berk-laptop", a
client identifier that never changes, or an IPv6 address derived from a
per-network secret re-link every visit just as well. This module owns those
leaks, in two halves:

  render_connection()  the `[connection]` defaults written into the same
                       NetworkManager drop-in as the MAC layers (core/nm.py).
                       NetworkManager only consults them for profiles that
                       leave the property at its "use the default" value,
                       which is every profile nobody has hand-tuned.

  audit()              what the defaults cannot fix: saved profiles that
                       override them, Wi-Fi networks saved as *hidden* (their
                       name is broadcast in every probe request, everywhere),
                       and Avahi announcing the hostname on the local network.
                       Reported, never changed — each of those is a choice the
                       user made, and silently undoing it breaks a network.

Values are written in the numeric form NetworkManager.conf requires: the
`[connection]` section does not accept nmcli's aliases (see
NetworkManager.conf(5), "CONNECTION SECTION").
"""
from __future__ import annotations

import configparser
import os
from dataclasses import dataclass
from pathlib import Path

# Where NetworkManager keeps saved profiles. Root-only (0700), which is why the
# audit runs in the daemon and the GUI reads the result from the state file.
CONNECTIONS_DIR = Path(os.environ.get(
    "MAZE_CLOAK_NM_CONNECTIONS", "/etc/NetworkManager/system-connections"))

AVAHI_PID = Path(os.environ.get("MAZE_CLOAK_AVAHI_PID", "/run/avahi-daemon/pid"))

# connection.stable-id per address mode. The stable-id seeds everything
# NetworkManager derives "stably": the cloned MAC in `stable` mode, the
# stable-privacy IPv6 interface identifier, and `stable` DHCP identifiers.
#
#   random    ${RANDOM}: a fresh seed every activation. Without it the IPv6
#             stable-privacy address stays the same on every visit to a network
#             even though the MAC changes — the MAC layer would be undone by
#             the address one.
#   per_boot  same identity on a network until the next reboot. Captive
#             portals keep working within a session; a new day is a new device.
#   stable    left unset, so NetworkManager uses the profile UUID: the same
#             identity on a network for good.
STABLE_IDS = {
    "random": "${RANDOM}",
    "per_boot": "${CONNECTION}/${BOOT}",
}

# The layers, in the order the GUI lists them.
LAYERS = ("hostname", "dhcp_ids", "ipv6", "discovery")


@dataclass(frozen=True)
class IdentityOptions:
    hide_hostname: bool = True
    rotate_dhcp_ids: bool = True
    ipv6_privacy: bool = True
    no_local_discovery: bool = True
    cloned_mode: str = "random"

    def layers(self) -> list[str]:
        flags = (self.hide_hostname, self.rotate_dhcp_ids,
                 self.ipv6_privacy, self.no_local_discovery)
        return [name for name, on in zip(LAYERS, flags) if on]


def render_connection(opts: IdentityOptions) -> str:
    """The `[connection]` section, or "" when there is nothing to write."""
    lines: list[str] = []

    stable_id = STABLE_IDS.get(opts.cloned_mode)
    if stable_id:
        lines.append(f"connection.stable-id={stable_id}")

    if opts.hide_hostname:
        # Ternary: -1 default, 0 no, 1 yes. Covers the FQDN option too — with
        # nothing to send there is nothing to encode.
        lines += ["ipv4.dhcp-send-hostname=0", "ipv6.dhcp-send-hostname=0"]

    if opts.rotate_dhcp_ids:
        # Both identifiers follow the *current* MAC, so they change exactly
        # when it does. NetworkManager's own fallback for the DHCPv6 DUID is a
        # permanent one derived from /etc/machine-id: one value, sent to every
        # network the machine ever joins.
        lines += ["ipv4.dhcp-client-id=mac", "ipv6.dhcp-duid=ll"]

    if opts.ipv6_privacy:
        # 2 = use temporary addresses and prefer them for outgoing traffic;
        # addr-gen-mode 1 = stable-privacy, never the MAC-derived EUI-64.
        lines += ["ipv6.ip6-privacy=2", "ipv6.addr-gen-mode=1"]

    if opts.no_local_discovery:
        # 0 = off. Only systemd-resolved honours these; with another DNS
        # backend they are inert, which is the right failure.
        lines += ["connection.llmnr=0", "connection.mdns=0"]

    if not lines:
        return ""
    return "[connection]\n" + "\n".join(lines) + "\n"


# ── audit ────────────────────────────────────────────────────────────────────

# Finding kinds. The GUI owns the wording; the daemon only names the problem.
HIDDEN_SSID = "hidden_ssid"        # probe requests carry the network's name
SENDS_HOSTNAME = "sends_hostname"  # profile forces the hostname into DHCP
EUI64 = "eui64"                    # profile derives IPv6 from the MAC
NO_IPV6_PRIVACY = "no_ipv6_privacy"
AVAHI = "avahi"                    # hostname announced over mDNS

KINDS = (HIDDEN_SSID, SENDS_HOSTNAME, EUI64, NO_IPV6_PRIVACY, AVAHI)

# A saved-profile directory is a handful of small files; these caps keep a
# planted directory of thousands from turning a two-second tick into a crawl.
_MAX_PROFILES = 256
_MAX_PROFILE_BYTES = 64 * 1024

_TRUE = {"true", "yes", "1"}


def _read_profile(path: Path) -> configparser.ConfigParser | None:
    try:
        st = path.lstat()
        # Regular files only: a symlink or FIFO in a root-only directory is not
        # something NetworkManager wrote, and not something to follow.
        if not path.is_file() or path.is_symlink() or st.st_size > _MAX_PROFILE_BYTES:
            return None
        text = path.read_text(errors="replace")
    except OSError:
        return None
    # interpolation=None: keyfile values may contain '%' and '$' literally.
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cp.read_string(text)
    except configparser.Error:
        return None
    return cp


def _get(cp: configparser.ConfigParser, section: str, key: str) -> str:
    try:
        return cp.get(section, key, fallback="").strip().lower()
    except configparser.Error:
        return ""


def audit(opts: IdentityOptions,
          connections_dir: Path | None = None) -> list[dict]:
    """Leaks the drop-in cannot close. Never raises; returns [] on any failure.

    Profile overrides are only reported for layers that are switched on: a
    profile sending its hostname is not a finding for someone who chose to
    send it.
    """
    findings: list[dict] = []
    d = connections_dir or CONNECTIONS_DIR
    try:
        files = sorted(p for p in d.iterdir() if p.suffix == ".nmconnection")
    except OSError:
        files = []

    for path in files[:_MAX_PROFILES]:
        cp = _read_profile(path)
        if cp is None:
            continue
        name = cp.get("connection", "id", fallback=path.stem) or path.stem
        name = name[:64]
        ctype = _get(cp, "connection", "type")

        if ctype in ("wifi", "802-11-wireless") and _get(cp, "wifi", "hidden") in _TRUE:
            findings.append({"kind": HIDDEN_SSID, "name": name})

        if opts.hide_hostname and any(
                _get(cp, s, "dhcp-send-hostname") in _TRUE for s in ("ipv4", "ipv6")):
            findings.append({"kind": SENDS_HOSTNAME, "name": name})

        if opts.ipv6_privacy:
            if _get(cp, "ipv6", "addr-gen-mode") in ("eui64", "0"):
                findings.append({"kind": EUI64, "name": name})
            if _get(cp, "ipv6", "ip6-privacy") in ("0", "1", "disabled",
                                                   "enabled-prefer-public-addr"):
                findings.append({"kind": NO_IPV6_PRIVACY, "name": name})

    if opts.no_local_discovery and _avahi_running():
        findings.append({"kind": AVAHI, "name": ""})

    return findings


def _avahi_running() -> bool:
    try:
        pid = int(AVAHI_PID.read_text().strip())
    except (OSError, ValueError):
        return False
    return pid > 0 and Path(f"/proc/{pid}").exists()


def sanitise_findings(raw) -> list[dict]:
    """Findings as read back from the world-readable state file."""
    out: list[dict] = []
    if not isinstance(raw, list):
        return out
    for f in raw[:_MAX_PROFILES * 4]:
        if (isinstance(f, dict) and f.get("kind") in KINDS
                and isinstance(f.get("name", ""), str)):
            out.append({"kind": f["kind"], "name": f.get("name", "")[:64]})
    return out
