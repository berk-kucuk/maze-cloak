"""Core tests. No root, no real NIC — `ip link` is stubbed at the seam.

The cases worth having here are the ones where a bug is silent: a rotation that
reports success while the kernel kept the old address, a restore that puts back
a previously-randomised address, and a VPN pause that quietly banks up an
overdue rotation for the moment the tunnel drops.
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

# Point every path at a scratch dir before importing anything that reads them.
_TMP = tempfile.mkdtemp(prefix="maze-cloak-test-")
os.environ["MAZE_CLOAK_ETC"] = f"{_TMP}/etc"
os.environ["MAZE_CLOAK_RUN"] = f"{_TMP}/run"
os.environ["MAZE_CLOAK_VAR"] = f"{_TMP}/var"
os.environ["MAZE_CLOAK_NM"] = f"{_TMP}/nm/99-maze-cloak.conf"
os.environ["MAZE_CLOAK_NM_CONNECTIONS"] = f"{_TMP}/nm/system-connections"
os.environ["MAZE_CLOAK_AVAHI_PID"] = f"{_TMP}/run/avahi.pid"
os.environ["MAZE_CLOAK_EARLY_MARKER"] = f"{_TMP}/run/early.done"

import subprocess  # noqa: E402

# ── no test may shell out ────────────────────────────────────────────────────
# This suite exercises code that, in production, runs `ip link set` and
# `nmcli general reload` as root. `nmcli general reload` is a privileged D-Bus
# call: reached from an ordinary user account it raises a polkit password
# dialog, and sync_nm() is called on every daemon tick — so a single careless
# test turns `python tests/test_core.py` into a stream of authentication
# prompts on the developer's desktop.
#
# Rather than trusting each test to stub the right seam, the door is locked
# here: any subprocess launched from anywhere under test fails the run with a
# clear message instead of touching the machine.
def _no_subprocess(*args, **kwargs):
    raise AssertionError(
        f"a test tried to run an external command: {args[0] if args else kwargs}. "
        "Stub the seam in mazecloak.core instead — see the note in tests/test_core.py.")


subprocess.run = _no_subprocess
subprocess.Popen = _no_subprocess
subprocess.call = _no_subprocess
subprocess.check_output = _no_subprocess

from mazecloak.core import interfaces as ifaces  # noqa: E402
from mazecloak.core import mac as macgen         # noqa: E402
from mazecloak.core import identity, nm, paths, vpn  # noqa: E402
from mazecloak.core.config import CloakConfig, load_config, save_config  # noqa: E402
from mazecloak.core.rotator import Rotator       # noqa: E402
from mazecloak.core.state import (               # noqa: E402
    DaemonState, IfaceState, read_state, write_state,
)


class FakeNic:
    """A pretend interface whose address only changes when `set_mac` succeeds."""

    def __init__(self, name="wlan0", permanent="aa:bb:cc:11:22:33"):
        self.name = name
        self.permanent = permanent
        self.mac = permanent
        self.accept = True
        self.reverts_to = None   # simulates NetworkManager reasserting itself
        self.up = False          # admin state; the early pass reads it


class RotatorTestCase(unittest.TestCase):
    def setUp(self):
        self.nic = FakeNic()
        for p in (paths.ORIGINALS_PATH, paths.STATE_PATH):
            try:
                p.unlink()
            except OSError:
                pass

        self._saved = (ifaces.list_names, ifaces.current_mac,
                       ifaces.permanent_mac, ifaces.set_mac, vpn.is_up,
                       ifaces.is_admin_up)

        ifaces.list_names = lambda include_virtual=False: [self.nic.name]
        ifaces.current_mac = lambda n: self.nic.mac if n == self.nic.name else ""
        ifaces.permanent_mac = lambda n: self.nic.permanent if n == self.nic.name else ""
        ifaces.set_mac = self._set_mac
        vpn.is_up = lambda: False
        ifaces.is_admin_up = lambda n: self.nic.up

    def tearDown(self):
        (ifaces.list_names, ifaces.current_mac, ifaces.permanent_mac,
         ifaces.set_mac, vpn.is_up, ifaces.is_admin_up) = self._saved

    def _set_mac(self, name, mac):
        if not self.nic.accept:
            return False, "driver refused"
        self.nic.mac = self.nic.reverts_to or mac
        if self.nic.mac != mac:
            return False, f"address reverted to {self.nic.mac}"
        return True, ""

    def _rotator(self, **kw):
        cfg = CloakConfig(enabled=True, **kw)
        return Rotator(cfg, log=lambda _m: None)

    # ── rotation ──────────────────────────────────────────────────────────

    def test_rotation_changes_the_address(self):
        r = self._rotator()
        self.assertEqual(r.rotate_all(), 1)
        self.assertNotEqual(self.nic.mac, self.nic.permanent)
        self.assertTrue(macgen.is_locally_administered(self.nic.mac))

    def test_a_reverted_change_is_reported_as_failure(self):
        """The kernel keeping the old address must not count as a rotation."""
        r = self._rotator()
        self.nic.reverts_to = self.nic.permanent
        ok, err = r.rotate_one(self.nic.name)
        self.assertFalse(ok)
        self.assertIn("reverted", err)
        self.assertEqual(r.state.interfaces[self.nic.name].rotations, 0)

    def test_driver_refusal_is_recorded(self):
        r = self._rotator()
        self.nic.accept = False
        ok, _ = r.rotate_one(self.nic.name)
        self.assertFalse(ok)
        self.assertTrue(r.state.interfaces[self.nic.name].last_error)

    # ── restore ───────────────────────────────────────────────────────────

    def test_restore_returns_the_hardware_address(self):
        r = self._rotator()
        r.rotate_all()
        self.assertNotEqual(self.nic.mac, self.nic.permanent)
        r.restore_all()
        self.assertEqual(self.nic.mac, self.nic.permanent)

    def test_original_survives_a_restart_while_randomised(self):
        """A daemon restarted mid-cloak must not adopt the random address as
        the one to restore to."""
        r1 = self._rotator()
        r1.rotate_all()
        randomised = self.nic.mac

        # Restart: a fresh Rotator, and the driver has stopped reporting the
        # permanent address (the common ethtool-less case).
        ifaces.permanent_mac = lambda n: ""
        r2 = self._rotator()
        self.assertEqual(r2.original_of(self.nic.name), self.nic.permanent)

        r2.restore_all()
        self.assertEqual(self.nic.mac, self.nic.permanent)
        self.assertNotEqual(self.nic.mac, randomised)

    def test_unknown_hardware_address_is_not_invented(self):
        """With no permanent address and an already-random current one, there is
        nothing safe to record — better no original than a random one."""
        self.nic.mac = "02:11:22:33:44:55"
        ifaces.permanent_mac = lambda n: ""
        r = self._rotator()
        r._remember_original(self.nic.name)
        self.assertEqual(r.original_of(self.nic.name), "")

    # ── scheduling ────────────────────────────────────────────────────────

    def test_the_first_tick_rotates(self):
        """A daemon that has never rotated is due.

        Worth its own case because the interval test below passes vacuously if
        nothing ever rotates: it only asserts the address stopped changing.
        """
        r = self._rotator(rotate_minutes=30)
        r.tick()
        self.assertNotEqual(self.nic.mac, self.nic.permanent,
                            "the schedule never fired at all")

    def test_tick_respects_the_interval(self):
        r = self._rotator(rotate_minutes=30)
        r.tick()
        first = self.nic.mac
        self.assertNotEqual(first, self.nic.permanent)
        r.tick()
        self.assertEqual(self.nic.mac, first, "rotated twice inside one interval")

    def test_rotate_on_start_off_defers_rather_than_skips(self):
        """Declining the startup rotation must not leave the clock unstarted:
        the next tick would then treat it as overdue and rotate anyway."""
        already = "02:00:00:aa:bb:cc"
        self.nic.mac = already
        r = self._rotator(rotate_minutes=30, rotate_on_start=False)
        r.first_run()
        r.tick()
        self.assertEqual(self.nic.mac, already,
                         "rotated despite rotate_on_start=False")

    # ── the hardware address never stays on the network ───────────────────

    def test_vpn_at_start_still_rotates_an_exposed_interface(self):
        """Booting with the VPN already up used to skip the startup rotation,
        leaving the real address on the network for as long as the tunnel
        stayed up."""
        vpn.is_up = lambda: True
        r = self._rotator(pause_on_vpn=True)
        r.first_run()
        self.assertNotEqual(self.nic.mac, self.nic.permanent)
        self.assertEqual(r.state.interfaces[self.nic.name].rotations, 1)

    def test_rotate_on_start_off_still_rotates_an_exposed_interface(self):
        r = self._rotator(rotate_on_start=False)
        r.first_run()
        self.assertNotEqual(self.nic.mac, self.nic.permanent)

    def test_vpn_at_start_leaves_a_randomised_interface_alone(self):
        """Already hidden: bouncing the tunnel would buy nothing."""
        already = "02:00:00:aa:bb:cc"
        self.nic.mac = already
        vpn.is_up = lambda: True
        r = self._rotator(pause_on_vpn=True)
        r.first_run()
        self.assertEqual(self.nic.mac, already)

    def test_vpn_still_pauses_the_timer_after_the_first_rotation(self):
        vpn.is_up = lambda: True
        r = self._rotator(rotate_minutes=1, pause_on_vpn=True)
        r.first_run()
        after_start = self.nic.mac
        r._last_rotation = time.time() - 600
        r.tick()
        self.assertEqual(self.nic.mac, after_start)
        self.assertEqual(r.state.paused, "vpn")

    # ── early boot pass ───────────────────────────────────────────────────

    def test_early_pass_writes_the_dropin_and_rotates(self):
        """The daemon removed the drop-in at shutdown; NetworkManager must find
        it in place when it starts, and the link must be off its real address."""
        try:
            paths.NM_DROPIN.unlink()
        except OSError:
            pass
        r = self._rotator()
        reloads = []
        saved, nm.reload_networkmanager = nm.reload_networkmanager, lambda: reloads.append(1)
        try:
            self.assertEqual(r.early_boot(), 1)
        finally:
            nm.reload_networkmanager = saved
        self.assertTrue(nm.is_active())
        self.assertNotEqual(self.nic.mac, self.nic.permanent)
        self.assertEqual(reloads, [], "reloaded NetworkManager before it runs")

    def test_early_pass_replaces_an_address_carried_over_from_last_boot(self):
        """No restore at shutdown any more, and some drivers keep the last
        address across a warm reboot: the early pass must not reuse it."""
        carried = "02:00:00:aa:bb:cc"
        self.nic.mac = carried
        r = self._rotator()
        self.assertEqual(r.early_boot(), 1)
        self.assertNotEqual(self.nic.mac, carried)
        self.assertNotEqual(self.nic.mac, self.nic.permanent)

    def test_early_pass_on_a_live_link_leaves_a_random_address_alone(self):
        """The early unit also runs on every daemon restart, network up:
        changing a live random address there only breaks the connection."""
        live = "02:00:00:aa:bb:cc"
        self.nic.mac, self.nic.up = live, True
        r = self._rotator()
        self.assertEqual(r.early_boot(), 0)
        self.assertEqual(self.nic.mac, live)

    def test_early_pass_on_a_live_link_still_hides_the_hardware_address(self):
        self.nic.up = True
        r = self._rotator()
        self.assertEqual(r.early_boot(), 1)
        self.assertNotEqual(self.nic.mac, self.nic.permanent)

    def test_journal_never_shows_the_hardware_address(self):
        lines = []
        r = Rotator(CloakConfig(enabled=True), log=lines.append)
        r.rotate_all()
        r.restore_all()
        r.rotate_all()
        self.assertTrue(lines)
        for line in lines:
            self.assertNotIn(self.nic.permanent, line)

    # ── daemon stop: never put the hardware address on a live network ──────

    def _stop_daemon(self, reason):
        from mazecloak import daemon
        saved = (daemon.stop_reason, nm.reload_networkmanager, daemon.load_config)
        daemon.stop_reason = lambda: reason
        nm.reload_networkmanager = lambda: False
        daemon.load_config = lambda: CloakConfig(enabled=True, restore_on_stop=True)
        try:
            d = daemon.Daemon()
            d.rotator = Rotator(d.cfg, log=lambda _m: None)
            d.rotator.rotate_all()
            nm.apply()
            self.assertNotEqual(self.nic.mac, self.nic.permanent)
            d._shutdown()
        finally:
            daemon.stop_reason, nm.reload_networkmanager, daemon.load_config = saved

    def test_system_shutdown_keeps_the_random_address_and_dropin(self):
        for reason in ("shutdown", "restart", "unknown"):
            with self.subTest(reason=reason):
                self.nic.mac = self.nic.permanent
                self._stop_daemon(reason)
                self.assertNotEqual(self.nic.mac, self.nic.permanent,
                                    f"hardware address restored on {reason}")
                self.assertTrue(nm.is_active(),
                                f"identity drop-in removed on {reason}")

    def test_user_stop_still_restores(self):
        self._stop_daemon("user")
        self.assertEqual(self.nic.mac, self.nic.permanent)
        self.assertFalse(nm.is_active())

    def test_stop_reason_reads_the_job_queue(self):
        from mazecloak import daemon

        class R:
            def __init__(self, out, rc=0):
                self.stdout, self.returncode = out, rc

        cases = [
            ([R("812 reboot.target start waiting\n")], "shutdown"),
            ([R("90 poweroff.target start waiting\n")], "shutdown"),
            ([R("77 maze-cloak.service restart running\n")], "restart"),
            ([R(""), R("stopping\n")], "shutdown"),
            ([R(""), R("running\n")], "user"),
            ([R("", rc=1)], "unknown"),
            ([R("5 foo.service start waiting\n"), R("degraded\n")], "user"),
        ]
        saved = daemon.subprocess.run
        try:
            for outputs, want in cases:
                with self.subTest(want=want, out=outputs[0].stdout):
                    it = iter(outputs)
                    daemon.subprocess.run = lambda *a, **k: next(it)
                    self.assertEqual(daemon.stop_reason(), want)

            def boom(*a, **k):
                raise OSError("no systemctl")
            daemon.subprocess.run = boom
            self.assertEqual(daemon.stop_reason(), "unknown")
        finally:
            daemon.subprocess.run = saved

    def test_early_pass_does_nothing_while_disabled(self):
        r = Rotator(CloakConfig(enabled=False), log=lambda _m: None)
        self.assertEqual(r.early_boot(), 0)
        self.assertEqual(self.nic.mac, self.nic.permanent)

    def test_daemon_does_not_rotate_again_right_after_the_early_pass(self):
        r = self._rotator(rotate_on_start=True)
        r.early_boot()
        after_early = self.nic.mac
        r.first_run(early_done=True)
        self.assertEqual(self.nic.mac, after_early)

    def test_early_marker_is_consumed_once(self):
        from mazecloak import daemon
        paths.EARLY_MARKER.parent.mkdir(parents=True, exist_ok=True)
        paths.EARLY_MARKER.write_text("1")
        self.assertTrue(daemon._consume_early_marker())
        self.assertFalse(daemon._consume_early_marker())

    def test_a_vendor_address_counts_as_exposed(self):
        """No recorded original and no permanent address from the driver: an
        address without the locally administered bit is still not ours."""
        self.nic.permanent = ""
        self.nic.mac = "34:5a:60:63:85:39"
        r = self._rotator(rotate_on_start=False)
        self.assertEqual(r.exposed_targets(), [self.nic.name])

    def test_tick_rotates_once_due(self):
        r = self._rotator(rotate_minutes=1)
        r.tick()
        first = self.nic.mac
        r._last_rotation = time.time() - 120
        r.tick()
        self.assertNotEqual(self.nic.mac, first)

    def test_a_failing_rotation_does_not_retry_every_tick(self):
        """The one that takes the machine down with it.

        set_mac's fallback drops the link and brings it back up, so a rotation
        that fails on every interface must still consume its interval. Retrying
        on the next tick means the network goes down and up every two seconds
        for as long as the daemon runs.
        """
        r = self._rotator(rotate_minutes=30)
        self.nic.accept = False
        calls = []
        inner = ifaces.set_mac
        ifaces.set_mac = lambda n, m: (calls.append(n), inner(n, m))[1]
        try:
            r.tick()
            self.assertEqual(len(calls), 1, "the first tick should try once")
            r.tick()
            r.tick()
            self.assertEqual(len(calls), 1,
                             "retried a failed rotation before the interval was up")
        finally:
            ifaces.set_mac = inner

    def test_vpn_pauses_rotation(self):
        vpn.is_up = lambda: True
        r = self._rotator(rotate_minutes=1, pause_on_vpn=True)
        r.tick()
        self.assertEqual(self.nic.mac, self.nic.permanent)
        self.assertEqual(r.state.paused, "vpn")

    def test_vpn_pause_does_not_bank_an_overdue_rotation(self):
        """The clock must not keep running under the tunnel: otherwise the tick
        after a long VPN session fires immediately, whatever the interval."""
        r = self._rotator(rotate_minutes=60, pause_on_vpn=True)
        vpn.is_up = lambda: True
        r.tick()
        vpn.is_up = lambda: False
        r.tick()
        self.assertEqual(self.nic.mac, self.nic.permanent,
                         "rotated the instant the VPN dropped")

    def test_disabled_config_does_nothing(self):
        r = Rotator(CloakConfig(enabled=False), log=lambda _m: None)
        r.tick()
        self.assertEqual(self.nic.mac, self.nic.permanent)
        self.assertEqual(r.state.paused, "disabled")

    def test_manual_mode_reports_itself(self):
        r = self._rotator(rotate_enabled=False)
        r.tick()
        self.assertEqual(r.state.paused, "no-schedule")
        self.assertEqual(self.nic.mac, self.nic.permanent)

    # ── interface selection ───────────────────────────────────────────────

    def test_empty_selection_means_every_interface(self):
        r = self._rotator()
        self.assertEqual(r.targets(), [self.nic.name])

    def test_selection_ignores_interfaces_that_are_gone(self):
        r = self._rotator(interfaces=["wlan0", "eth9"])
        self.assertEqual(r.targets(), ["wlan0"])

    def test_unticking_every_interface_means_none_not_all(self):
        r = self._rotator(interfaces=[], interfaces_selected=True)
        self.assertEqual(r.targets(), [])

    # ── NetworkManager drop-in ────────────────────────────────────────────

    def test_enabling_writes_the_dropin_other_maze_tools_read(self):
        r = self._rotator(nm_integration=True)
        r.sync_nm()
        self.assertTrue(nm.is_active())
        text = paths.NM_DROPIN.read_text()
        # The exact strings maze_status.mac_randomization_enabled() greps for.
        self.assertIn("wifi.scan-rand-mac-address", text)
        self.assertIn("cloned-mac-address=random", text)

    def test_disabling_removes_the_dropin(self):
        r = self._rotator(nm_integration=True)
        r.sync_nm()
        r.cfg.enabled = False
        r.sync_nm()
        self.assertFalse(nm.is_active())


class IdentityTestCase(unittest.TestCase):
    """The layers past the MAC. Most of these bugs are silent: a key NetworkManager
    does not recognise in `[connection]` is ignored without a word, so the
    rendered text is the only place a regression shows."""

    def setUp(self):
        self.conn_dir = identity.CONNECTIONS_DIR
        self.conn_dir.mkdir(parents=True, exist_ok=True)
        for f in self.conn_dir.iterdir():
            f.unlink()
        try:
            identity.AVAHI_PID.unlink()
        except OSError:
            pass

    def _profile(self, name, body):
        (self.conn_dir / f"{name}.nmconnection").write_text(
            f"[connection]\nid={name}\n{body}")

    # ── rendering ─────────────────────────────────────────────────────────

    def test_defaults_hide_every_layer(self):
        text = nm.render(identity=CloakConfig().identity())
        for line in ("ipv4.dhcp-send-hostname=0", "ipv6.dhcp-send-hostname=0",
                     "ipv4.dhcp-client-id=mac", "ipv6.dhcp-duid=ll",
                     "ipv6.ip6-privacy=2", "ipv6.addr-gen-mode=1",
                     "connection.llmnr=0", "connection.mdns=0"):
            self.assertIn(line, text)

    def test_values_are_numeric_not_nmcli_aliases(self):
        """NetworkManager.conf rejects aliases such as `no` or `stable-privacy`
        in `[connection]` — silently, by falling back to its own default."""
        text = nm.render(identity=CloakConfig().identity())
        section = text.split("[connection]\n", 1)[1]
        for line in section.splitlines():
            key, _, value = line.partition("=")
            if key in ("ipv4.dhcp-client-id", "ipv6.dhcp-duid", "connection.stable-id"):
                continue
            self.assertRegex(value, r"^-?\d+$", line)

    def test_each_layer_switches_off_on_its_own(self):
        cfg = CloakConfig(id_hide_hostname=False, id_no_local_discovery=False)
        text = nm.render(identity=cfg.identity())
        self.assertNotIn("dhcp-send-hostname", text)
        self.assertNotIn("llmnr", text)
        self.assertIn("ipv6.dhcp-duid=ll", text)

    def test_random_mode_reseeds_ipv6_every_connection(self):
        """Without this the stable-privacy IPv6 address is identical on every
        visit to a network, re-linking the device the random MAC just hid."""
        text = nm.render(cloned_mode="random", identity=CloakConfig().identity())
        self.assertIn("connection.stable-id=${RANDOM}", text)

    def test_per_boot_is_stable_mac_with_a_boot_seed(self):
        cfg = CloakConfig(nm_cloned_mode="per_boot")
        text = nm.render(cloned_mode="per_boot", identity=cfg.identity())
        # Still the string Maze Control Center greps for.
        self.assertIn("wifi.cloned-mac-address=stable", text)
        self.assertIn("connection.stable-id=${CONNECTION}/${BOOT}", text)

    def test_stable_mode_leaves_the_stable_id_alone(self):
        cfg = CloakConfig(nm_cloned_mode="stable")
        text = nm.render(cloned_mode="stable", identity=cfg.identity())
        self.assertNotIn("stable-id", text)

    def test_everything_off_writes_no_connection_section(self):
        cfg = CloakConfig(nm_cloned_mode="stable", id_hide_hostname=False,
                          id_rotate_dhcp_ids=False, id_ipv6_privacy=False,
                          id_no_local_discovery=False)
        self.assertNotIn("[connection]\n",
                         nm.render(cloned_mode="stable", identity=cfg.identity()))

    def test_dropin_parses_as_ini(self):
        import configparser
        cp = configparser.ConfigParser(interpolation=None)
        cp.read_string(nm.render(identity=CloakConfig().identity()))
        self.assertEqual(cp["connection"]["ipv6.dhcp-duid"], "ll")

    def test_changing_an_identity_option_rewrites_the_dropin(self):
        r = Rotator(CloakConfig(enabled=True), log=lambda _m: None)
        r.sync_nm()
        self.assertIn("dhcp-send-hostname=0", paths.NM_DROPIN.read_text())
        r.cfg.id_hide_hostname = False
        r.sync_nm()
        self.assertNotIn("dhcp-send-hostname", paths.NM_DROPIN.read_text())
        self.assertNotIn("hostname", r.state.identity_layers)

    # ── audit ─────────────────────────────────────────────────────────────

    def test_hidden_wifi_is_reported(self):
        self._profile("Home", "type=wifi\n[wifi]\nssid=Home\nhidden=true\n")
        self._profile("Cafe", "type=wifi\n[wifi]\nssid=Cafe\n")
        found = identity.audit(CloakConfig().identity())
        self.assertEqual(found, [{"kind": identity.HIDDEN_SSID, "name": "Home"}])

    def test_profile_overrides_are_reported(self):
        self._profile("Work", "type=ethernet\n[ipv4]\ndhcp-send-hostname=true\n"
                              "[ipv6]\naddr-gen-mode=eui64\nip6-privacy=0\n")
        kinds = {f["kind"] for f in identity.audit(CloakConfig().identity())}
        self.assertEqual(kinds, {identity.SENDS_HOSTNAME, identity.EUI64,
                                 identity.NO_IPV6_PRIVACY})

    def test_override_is_not_a_finding_when_the_layer_is_off(self):
        self._profile("Work", "type=ethernet\n[ipv4]\ndhcp-send-hostname=true\n")
        cfg = CloakConfig(id_hide_hostname=False)
        self.assertEqual(identity.audit(cfg.identity()), [])

    def test_unreadable_or_garbage_profiles_are_skipped(self):
        (self.conn_dir / "junk.nmconnection").write_text("\x00not ini at all [[[")
        os.symlink("/etc/passwd", self.conn_dir / "link.nmconnection")
        self.assertEqual(identity.audit(CloakConfig().identity()), [])

    def test_missing_directory_is_not_an_error(self):
        self.assertEqual(identity.audit(CloakConfig().identity(),
                                        connections_dir=Path(_TMP) / "nope"), [])

    def test_avahi_counts_only_when_its_process_exists(self):
        identity.AVAHI_PID.parent.mkdir(parents=True, exist_ok=True)
        identity.AVAHI_PID.write_text(str(os.getpid()))
        kinds = [f["kind"] for f in identity.audit(CloakConfig().identity())]
        self.assertIn(identity.AVAHI, kinds)
        identity.AVAHI_PID.write_text("999999999")
        self.assertEqual(identity.audit(CloakConfig().identity()), [])

    def test_findings_survive_the_state_file_and_garbage_does_not(self):
        write_state(DaemonState(
            running=True, identity_layers=["hostname", "bogus"],
            identity_findings=[{"kind": identity.HIDDEN_SSID, "name": "Home"},
                               {"kind": "rm -rf", "name": "x"}, "str", 5]))
        got = read_state()
        self.assertEqual(got.identity_layers, ["hostname"])
        self.assertEqual(got.identity_findings,
                         [{"kind": identity.HIDDEN_SSID, "name": "Home"}])

    def test_disabling_the_cloak_clears_findings(self):
        self._profile("Home", "type=wifi\n[wifi]\nhidden=true\n")
        r = Rotator(CloakConfig(enabled=True), log=lambda _m: None)
        r.audit_identity(force=True)
        self.assertTrue(r.state.identity_findings)
        r.cfg.enabled = False
        r.audit_identity(force=True)
        self.assertEqual(r.state.identity_findings, [])


class ConfigTestCase(unittest.TestCase):
    def test_roundtrip(self):
        cfg = CloakConfig(enabled=True, rotate_minutes=15,
                          strategy=macgen.RANDOM_VENDOR)
        save_config(cfg)
        self.assertEqual(load_config().rotate_minutes, 15)

    def test_hand_edited_nonsense_is_clamped(self):
        cfg = CloakConfig.from_dict(
            {"rotate_minutes": 10 ** 9, "strategy": "wat", "nm_cloned_mode": "wat"})
        self.assertEqual(cfg.strategy, macgen.FULL_RANDOM)
        self.assertEqual(cfg.nm_cloned_mode, "random")
        self.assertLessEqual(cfg.rotate_minutes, 10080)

    def test_identity_flags_must_be_real_booleans(self):
        cfg = CloakConfig.from_dict({"id_hide_hostname": "false",
                                     "nm_cloned_mode": "per_boot"})
        self.assertIs(cfg.id_hide_hostname, True)
        self.assertEqual(cfg.nm_cloned_mode, "per_boot")

    def test_a_pre_1_4_config_gets_the_identity_layers(self):
        """Upgrading keeps the old keys and turns the new layers on."""
        cfg = CloakConfig.from_dict({"enabled": True, "nm_cloned_mode": "stable"})
        self.assertEqual(cfg.identity().layers(), list(identity.LAYERS))

    def test_unknown_keys_from_a_newer_version_are_dropped(self):
        cfg = CloakConfig.from_dict({"enabled": True, "invented_later": 1})
        self.assertTrue(cfg.enabled)

    def test_corrupt_file_falls_back_to_safe_defaults(self):
        paths.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        paths.CONFIG_PATH.write_text("{not json")
        self.assertFalse(load_config().enabled)


class StateTestCase(unittest.TestCase):
    def test_roundtrip(self):
        write_state(DaemonState(running=True,
                                interfaces={"wlan0": IfaceState(rotations=2)}))
        got = read_state()
        self.assertTrue(got.running)
        self.assertEqual(got.interfaces["wlan0"].rotations, 2)

    def test_a_stale_file_is_not_reported_as_running(self):
        """A daemon killed with SIGKILL leaves running=true behind; the GUI must
        not show a live schedule for a process that is gone."""
        write_state(DaemonState(running=True))
        old = time.time() - 600
        os.utime(paths.STATE_PATH, (old, old))
        got = read_state()
        self.assertFalse(got.running)
        self.assertEqual(got.paused, "stale")

    def test_missing_file_means_not_running(self):
        try:
            paths.STATE_PATH.unlink()
        except OSError:
            pass
        self.assertIsNone(read_state())


class MacTestCase(unittest.TestCase):
    def test_every_strategy_yields_a_local_unicast_address(self):
        for strategy in macgen.STRATEGIES:
            for _ in range(100):
                m = macgen.random_mac(strategy, current="00:1a:11:22:33:44")
                self.assertTrue(macgen.is_valid(m), m)
                first = int(m.split(":")[0], 16)
                self.assertTrue(first & 0x02, f"{strategy}: {m} not local")
                self.assertFalse(first & 0x01, f"{strategy}: {m} is multicast")

    def test_keep_vendor_preserves_the_prefix(self):
        m = macgen.random_mac(macgen.KEEP_VENDOR, current="aa:bb:cc:11:22:33")
        self.assertTrue(m.startswith("aa:bb:cc:"))
        self.assertNotEqual(m, "aa:bb:cc:11:22:33")

    def test_keep_vendor_falls_back_when_there_is_no_current_address(self):
        self.assertTrue(macgen.is_valid(
            macgen.random_mac(macgen.KEEP_VENDOR, current=None)))

    def test_a_borrowed_oui_is_never_passed_off_as_genuine(self):
        for _ in range(100):
            m = macgen.random_mac(macgen.RANDOM_VENDOR)
            self.assertEqual(macgen.vendor_of(m), "locally administered")

    def test_virtual_interfaces_are_refused(self):
        ok, err = ifaces.set_mac("lo", "02:11:22:33:44:55")
        self.assertFalse(ok)
        self.assertIn("virtual", err)


class SecurityTestCase(unittest.TestCase):
    """The config file is group-writable and a root daemon reads it. These are
    the checks that keep that boundary from being more than it is meant to be."""

    def test_interface_names_are_validated_before_becoming_argv(self):
        """set_mac builds an argv as root. It must not depend on its caller
        having filtered the name against /sys/class/net first."""
        for bad in ("../../etc/passwd", "eth0 extra", "a" * 32, "", "eth0;reboot",
                    "eth/0", "-rf"):
            ok, err = ifaces.set_mac(bad, "02:11:22:33:44:55")
            self.assertFalse(ok, f"accepted {bad!r}")
            self.assertIn("invalid interface name", err, f"for {bad!r}")

    def test_a_malformed_mac_is_refused(self):
        for bad in ("", "zz:11:22:33:44:55", "02:11:22:33:44",
                    "02:11:22:33:44:55:66", "02-11-22-33-44-55"):
            ok, _ = ifaces.set_mac("wlan0", bad)
            self.assertFalse(ok, f"accepted {bad!r}")

    def test_the_daemon_refuses_to_read_config_through_a_symlink(self):
        """A maze-group member can write the config — that is the trust model —
        but must not be able to aim the root daemon at another path."""
        from mazecloak.core.config import load_config as raw_load
        target = Path(_TMP) / "elsewhere.json"
        target.write_text(json.dumps({"enabled": True, "rotate_minutes": 5}))

        link = Path(_TMP) / "linked-config.json"
        link.unlink(missing_ok=True)
        link.symlink_to(target)

        # Untrusted read follows it; the daemon's trusted read must not.
        self.assertTrue(raw_load(link).enabled)
        self.assertFalse(raw_load(link, trusted=True).enabled,
                         "the daemon followed a symlink")

    def test_an_oversized_config_cannot_exhaust_the_daemon(self):
        from mazecloak.core.config import load_config as raw_load
        huge = Path(_TMP) / "huge.json"
        huge.write_text('{"enabled": true, "pad": "' + "x" * (256 * 1024) + '"}')
        self.assertFalse(raw_load(huge, trusted=True).enabled)

    def test_a_fifo_at_the_config_path_cannot_hang_the_daemon(self):
        from mazecloak.core.config import load_config as raw_load
        fifo = Path(_TMP) / "fifo.json"
        fifo.unlink(missing_ok=True)
        os.mkfifo(fifo)
        self.assertFalse(raw_load(fifo, trusted=True).enabled)

    def test_wrongly_typed_fields_fall_back_to_defaults(self):
        """`"false"` is truthy, Infinity overflows int(), a string iterates as
        characters — none of that may reach the root daemon."""
        cfg = CloakConfig.from_dict({
            "enabled": "false", "rotate_minutes": float("inf"),
            "rotate_request": float("nan"), "interfaces": "eth0",
        })
        self.assertFalse(cfg.enabled)
        self.assertEqual(cfg.rotate_minutes, 30)
        self.assertEqual(cfg.rotate_request, 0.0)
        self.assertEqual(cfg.interfaces, [])
        self.assertEqual(CloakConfig.from_dict([1, 2]).enabled, False)
        self.assertEqual(CloakConfig.from_dict(
            {"interfaces": ["eth0", "-x", "a b", 7]}).interfaces, ["eth0"])

    def test_config_save_does_not_follow_a_planted_temp_symlink(self):
        victim = Path(_TMP) / "victim.txt"
        victim.write_text("untouched")
        cfg_path = Path(_TMP) / "shared" / "config.json"
        cfg_path.parent.mkdir(exist_ok=True)
        planted = cfg_path.with_suffix(".json.tmp")
        planted.unlink(missing_ok=True)
        planted.symlink_to(victim)
        save_config(CloakConfig(enabled=True), cfg_path)
        self.assertEqual(victim.read_text(), "untouched")
        self.assertTrue(load_config(cfg_path).enabled)
        self.assertFalse(cfg_path.is_symlink())

    def test_a_malformed_state_file_reads_as_defaults(self):
        st_path = Path(_TMP) / "bad-state.json"
        st_path.write_text(json.dumps(
            {"running": True, "interfaces": ["x"], "pid": "nope"}))
        st = read_state(st_path)
        self.assertTrue(st.running)
        self.assertEqual(st.interfaces, {})
        self.assertEqual(st.pid, 0)

    def test_virtual_and_tunnel_interfaces_are_never_touched(self):
        for name in ("lo", "docker0", "wg0", "tun0", "virbr0", "veth1234"):
            ok, err = ifaces.set_mac(name, "02:11:22:33:44:55")
            self.assertFalse(ok, f"would have touched {name}")

    def test_the_nm_reload_never_runs_unprivileged(self):
        """`nmcli general reload` is polkit-authorised: reached as a normal user
        it raises a password dialog, and sync_nm() runs on every daemon tick."""
        self.assertNotEqual(os.geteuid(), 0, "run the suite as a normal user")
        # subprocess is blocked suite-wide, so reaching nmcli would raise
        # AssertionError rather than return False.
        self.assertFalse(nm.reload_networkmanager())


class AutostartTestCase(unittest.TestCase):
    def setUp(self):
        from mazecloak.core import autostart
        self.autostart = autostart
        self._home = tempfile.mkdtemp(prefix="maze-cloak-autostart-")
        os.environ["XDG_CONFIG_HOME"] = self._home

    def tearDown(self):
        os.environ.pop("XDG_CONFIG_HOME", None)

    def test_disabling_writes_a_user_override_not_a_deletion(self):
        """Turning autostart off must not require touching /etc."""
        ok, _ = self.autostart.set_enabled(False)
        self.assertTrue(ok)
        self.assertTrue(self.autostart.user_entry().exists())
        self.assertIn("Hidden=true", self.autostart.user_entry().read_text())
        self.assertFalse(self.autostart.is_enabled())

    def test_reenabling_removes_the_override(self):
        """Rather than writing Hidden=false, which would pin a stale Exec line."""
        self.autostart.set_enabled(False)
        self.autostart.set_enabled(True)
        self.assertFalse(self.autostart.user_entry().exists())


class I18nTestCase(unittest.TestCase):
    def _tables(self):
        from mazecloak.gui.i18n import LANGUAGES, STRINGS, table
        return STRINGS["en"], {code: table(code) for code, *_ in LANGUAGES
                               if code != "en"}

    def test_every_language_has_the_same_keys(self):
        en, tables = self._tables()
        for code, tbl in tables.items():
            self.assertTrue(tbl, f"{code}: table missing or unreadable")
            self.assertFalse(set(en) - set(tbl), f"{code}: missing keys")
            self.assertFalse(set(tbl) - set(en), f"{code}: unknown keys")

    def test_placeholders_match_across_languages(self):
        """A {path} that exists in one language and not another is a crash at
        .format() time, in whichever locale nobody tested."""
        import re
        en, tables = self._tables()
        for code, tbl in tables.items():
            for key, text in en.items():
                self.assertEqual(set(re.findall(r"{(\w+)}", text)),
                                 set(re.findall(r"{(\w+)}", tbl[key])),
                                 f"placeholder mismatch in {code}:'{key}'")

    def test_no_empty_translations(self):
        _en, tables = self._tables()
        for code, tbl in tables.items():
            for key, text in tbl.items():
                self.assertTrue(text.strip(), f"{code}:'{key}' is empty")

    def test_language_codes_are_normalised(self):
        from mazecloak.gui.i18n import normalize
        self.assertEqual(normalize("pt_BR.UTF-8"), "pt_BR")
        self.assertEqual(normalize("pt_PT"), "pt_BR")
        self.assertEqual(normalize("zh-hk"), "zh_TW")
        self.assertEqual(normalize("zh_CN.UTF-8"), "zh_CN")
        self.assertEqual(normalize("de_AT"), "de")
        self.assertIsNone(normalize("sv_SE"))
        self.assertIsNone(normalize(None))
        self.assertIsNone(normalize(""))

    def test_system_choice_follows_the_locale(self):
        from unittest import mock
        from mazecloak.gui.i18n import resolve
        env = {"LANG": "tr_TR.UTF-8"}
        with mock.patch.dict("os.environ", env, clear=True):
            self.assertEqual(resolve("system"), "tr")
            self.assertEqual(resolve("de"), "de")
        with mock.patch.dict("os.environ", {"LANG": "sv_SE.UTF-8"}, clear=True):
            self.assertEqual(resolve("system"), "en")

    def test_ui_language_defaults_to_system_and_migrates(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest import mock
        from mazecloak.core import config
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "ui.json"
            with mock.patch.object(config, "UI_CONFIG_PATH", path):
                self.assertEqual(config.load_ui().language, "system")
                # Old files wrote "en" on every save: not a choice.
                path.write_text(json.dumps({"language": "en"}))
                self.assertEqual(config.load_ui().language, "system")
                path.write_text(json.dumps({"language": "tr"}))
                self.assertEqual(config.load_ui().language, "tr")
                path.write_text(json.dumps({"language": "en", "language_v": 2}))
                self.assertEqual(config.load_ui().language, "en")
                ui = config.UiConfig()
                config.save_ui(ui)
                self.assertEqual(config.load_ui().language, "system")

    def test_unknown_language_falls_back_to_english(self):
        from mazecloak.gui.i18n import t
        self.assertEqual(t("tab_settings", "xx"), "Settings")
        self.assertEqual(t("tab_settings", "de"), "Einstellungen")


class DetectedElsewhereTestCase(unittest.TestCase):
    """nm.detected_elsewhere parses key=value instead of grepping text."""

    def _run(self, files: dict[str, str]) -> bool:
        with tempfile.TemporaryDirectory() as d:
            for name, text in files.items():
                Path(d, name).write_text(text)
            real_path = nm.Path

            def fake(p, *a):
                if str(p) == "/etc/NetworkManager/conf.d":
                    return real_path(d)
                return real_path(p, *a)
            nm.Path = fake
            try:
                return nm.detected_elsewhere()
            finally:
                nm.Path = real_path

    def test_scan_rand_off_is_not_enabled(self):
        self.assertFalse(self._run({"10-x.conf":
                                    "[device]\nwifi.scan-rand-mac-address=no\n"}))

    def test_scan_rand_alone_is_not_enabled(self):
        self.assertFalse(self._run({"10-x.conf":
                                    "[device]\nwifi.scan-rand-mac-address=yes\n"}))

    def test_commented_line_ignored(self):
        self.assertFalse(self._run({"10-x.conf":
                                    "# wifi.cloned-mac-address=random\n"}))

    def test_cloned_random_detected(self):
        self.assertTrue(self._run({"10-x.conf":
                                   "[connection]\nwifi.cloned-mac-address=random\n"}))

    def test_own_dropin_ignored(self):
        self.assertFalse(self._run({paths.NM_DROPIN.name:
                                    "[connection]\nwifi.cloned-mac-address=random\n"}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
