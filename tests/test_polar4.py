"""Polar4 idle observations and simulated 1.4.01 job transitions."""

from dataclasses import replace
from ipaddress import IPv4Network
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import Mock

from polarprintstation.commissioning import (
    Commissioning, commissioning_identity, observed_idle, read_commissioning, verified_commissioning, write_commissioning,
)
from polarprintstation.firmware import DIAGNOSTIC, LEGACY, MODERN, adapter_for
from polarprintstation.jobs import Dispatch
from polarprintstation.maintenance_check import inspect_state
from polarprintstation.printers import Printer, PrinterWorker, validate_action
from polarprintstation.protocol import Telemetry, parse_identity, parse_mac
from polarprintstation.storage import Store


POLAR4 = Printer("polar4", "Polar4", "192.168.10.104", "P3D01032")
VERSION = [{"currentVersion": "1.4.01\n", "latestPolar3dVersion": "", "serialNumber": "P3D01032"}]
MAC = [{"wlan0MAC": "02:00:00:00:00:04"}]  # Captured shape with a fixture address.
IDLE = {"status": 0, "progress": "", "progressDetail": "", "estimatedTime": 0, "filamentUsed": 0,
        "startTime": 0, "printSeconds": 0, "bytesRead": 0, "fileSize": 0, "temperature": 0,
        "jobID": 0, "stl": None, "config": None, "sliceDetails": ""}
FILE = "fixture.stl"


class Polar4Tests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.commissioning_path = root / "commissioned.json"
        self.store = Store(root / "station.sqlite3")
        self.addCleanup(self.store.close)
        self.store.save_printer(POLAR4, IPv4Network("192.168.10.0/24"))
        self.views = {}
        self.worker = PrinterWorker(POLAR4, None, lambda view: self.views.update({POLAR4.id: view}))
        self.worker.transport = Mock()
        self.worker._event("connected", None)
        self.worker._event("getVersion", VERSION)
        self.worker._event("getMAC", MAC)
        self.worker._event("getStlFiles", [{"name": FILE}])
        self.worker._event("statusUpdate", IDLE)
        self.worker._event("temperature", "21.2")
        self.assertIsNone(observed_idle(self.worker.snapshot))
        self.worker._event("enablePrintFileUI", None)

        def issue(key, action, payload, maintenance, done):
            self.assertEqual(key, POLAR4.id)
            self.worker._command(action, payload, maintenance)
            done(None)

        self.dispatch = Dispatch(self.store, self.views, issue, lambda _: None, lambda: None)

    def commission(self, controls=(), complete=None):
        view = self.worker.snapshot
        draft = {"ready": (0, ""), "diameter_mm": 190, "height_mm": 140,
                 "profiles": ["200 Center"], "controls": controls, "complete": complete, "max_temperature_c": 200}
        record = verified_commissioning(
            view, commissioning_identity(view), {"200 Center": "layer_height = 0.2"}, None, draft,
            {"idle", "dimensions", "native_print", "controls", "completion", "heater_limit"},
        )
        entry = write_commissioning(self.commissioning_path, record)
        self.worker.profiles.update(read_commissioning(self.commissioning_path))
        self.worker._sync_commissioning()
        return entry

    def new_job(self, email=None):
        return self.store.add_job(FILE, None, POLAR4.id, "200 Center", email=email)

    def observe(self, data):
        self.worker._event("statusUpdate", data)
        self.dispatch.observe(self.worker.snapshot)

    def test_captured_idle_mac_and_version_allow_supervised_commissioning(self):
        view = self.worker.snapshot
        self.assertEqual((view.serial, view.firmware, view.mac), ("P3D01032", "1.4.01", "02:00:00:00:00:04"))
        self.assertIsNone(view.telemetry.current)
        self.assertEqual(view.actual_temperature(), 21.2)
        self.assertIsNone(view.telemetry.raw["stl"])
        self.assertNotIn("file", view.telemetry.raw)
        self.assertEqual(observed_idle(view), (0, ""))
        self.assertEqual(view.state, "Unknown")
        job = self.new_job()
        self.assertFalse(self.dispatch.candidates(job))
        self.commission()
        self.assertEqual(self.dispatch.candidates(job), [POLAR4.id])
        for action, payload in (("home", None), ("heat", 180), ("heater_off", None)):
            with self.subTest(action=action), self.assertRaises((RuntimeError, ValueError)):
                validate_action(self.worker.snapshot, action, payload, maintenance=True)
        self.worker._event("disablePrintFileUI", None)
        self.assertFalse(self.dispatch.candidates(job))
        self.assertIsNone(observed_idle(self.worker.snapshot))
        self.worker._event("enablePrintFileUI", None)
        self.worker._event("disconnected", None)
        self.worker._event("connected", None)
        self.worker._event("getVersion", VERSION)
        self.worker._event("statusUpdate", IDLE)
        self.assertIsNone(observed_idle(self.worker.snapshot))
        self.worker._event("enablePrintFileUI", None)
        self.assertEqual(observed_idle(self.worker.snapshot), (0, ""))
        self.worker._event("getVersion", [{"serialNumber": "WRONG", "currentVersion": "1.4.01\n"}])
        self.assertIsNone(observed_idle(self.worker.snapshot))

    def test_version_normalization_preserves_existing_record_on_edit(self):
        entry = self.commission()
        path = self.commissioning_path
        path.write_text(path.read_text(encoding="utf-8").replace('"1.4.01"', '"1.4.01\\n"'), encoding="utf-8")
        self.assertEqual(read_commissioning(path), {("p3d01032", "1.4.01"): entry})
        self.commission()
        self.assertEqual(read_commissioning(path), {("p3d01032", "1.4.01"): entry})
        self.assertEqual(parse_mac(" B8-27-EB-12-67-0E\n"), "b8:27:eb:12:67:0e")
        for invalid in ([], ["02:00:00:00:00:04"], [{"wlan0MAC": 42}], MAC + MAC, {"mac": "junk"}):
            with self.subTest(invalid=invalid):
                self.assertEqual(parse_mac(invalid), "")

    def test_active_model_must_be_explicit_and_consistent_for_any_idle_signature(self):
        for fields, expected in (
            ({}, None), ({"stl": None}, ""), ({"stl": ""}, ""), ({"file": None}, ""),
            ({"file": "", "stl": None}, ""), ({"stl": "/files/stl/fixture.stl", "file": FILE}, FILE),
            ({"stl": FILE}, FILE), ({"stl": " "}, None), ({"file": 0}, None), ({"stl": []}, None),
            ({"stl": "/files/stl/"}, None), ({"stl": "fixture.stl\n"}, None),
            ({"file": None, "stl": FILE}, None), ({"file": "other.stl", "stl": FILE}, None),
            ({"file": {}, "stl": None}, None),
        ):
            with self.subTest(fields=fields):
                for progress in ("", "Idle"):
                    frame = Telemetry.parse({"status": 0, "progress": progress, **fields})
                    self.assertEqual(frame.file, expected)
                    state = frame.state((0, progress.casefold()), print_enabled=True)
                    self.assertEqual(state, "Ready" if expected == "" else "Unknown")
        error = Telemetry.parse(dict(IDLE, progress="Serial Connection"))
        self.assertEqual(error.state((0, ""), print_enabled=True), "Controller not ready")

    def test_legacy_job_activity_completion_and_cancellation(self):
        self.commission(controls=["stop"], complete=[6, "Print complete"])
        first = self.new_job("legacy-fixture@example.invalid")
        self.dispatch.begin(first, POLAR4.id)
        event, payload = self.worker.transport.send.call_args.args
        self.assertEqual(event, "printFile")
        self.assertEqual(payload["stl_file"], f"http://{POLAR4.address}/files/stl/{FILE}")
        self.assertEqual(payload["config_file"], "http://127.0.0.1/files/config/200center.cfg")
        # These active and terminal frames exercise the queue; only idle was captured on hardware.
        self.observe(dict(IDLE, status=2, progress="Slicing", stl=f"/files/stl/{FILE}"))
        self.assertEqual(self.store.job(first.id).state, "Printing")
        self.observe(dict(IDLE, status=6, progress="Print complete", stl=FILE))
        self.assertEqual(self.store.job(first.id).state, "Completed")
        self.assertEqual(self.store.outbox.job_states()[first.id], "Pending")
        self.observe(IDLE)

        second = self.new_job("cancelled-fixture@example.invalid")
        self.dispatch.begin(second, POLAR4.id)
        self.observe(dict(IDLE, status=3, progress="Printing", stl=FILE))
        self.dispatch.stop(POLAR4.id)
        self.worker.transport.send.assert_called_with("killJob", None)
        self.observe({key: value for key, value in IDLE.items() if key != "stl"})
        self.assertEqual(self.store.job(second.id).state, "Stop requested")
        self.worker._event("disablePrintFileUI", None)
        self.observe(IDLE)
        self.assertEqual(self.store.job(second.id).state, "Stop requested")
        self.worker._event("enablePrintFileUI", None)
        self.observe(IDLE)
        self.assertEqual(self.store.job(second.id).state, "Canceled")
        self.assertEqual(self.store.outbox.job_states()[second.id], "Dismissed")

    def test_unattributed_legacy_completion_requires_review_without_replay(self):
        self.commission(complete=[6, "Print complete"])
        job = self.new_job("ambiguous-fixture@example.invalid")
        self.dispatch.begin(job, POLAR4.id)
        self.observe(dict(IDLE, status=3, progress="Printing", stl=FILE))
        self.observe({"status": 6, "progress": "Print complete"})
        self.assertEqual(self.store.job(job.id).state, "Needs review")
        self.assertEqual(self.store.outbox.job_states()[job.id], "Dismissed")
        self.observe(dict(IDLE, status=3, progress="Printing", stl="other.stl"))
        with self.assertRaisesRegex(RuntimeError, "must match"):
            self.dispatch.reconcile(self.store.job(job.id), "Printing")
        self.observe(dict(IDLE, status=3, progress="Printing", stl=FILE))
        self.dispatch.reconcile(self.store.job(job.id), "Printing")
        self.assertEqual(self.store.job(job.id).state, "Printing")
        self.observe(dict(IDLE, status=6, progress="Print complete", stl={}))
        self.assertEqual(self.store.job(job.id).state, "Needs review")
        with self.assertRaisesRegex(RuntimeError, "reports ready or completed"):
            self.dispatch.reconcile(self.store.job(job.id), "Completed")
        self.observe(IDLE)
        self.dispatch.reconcile(self.store.job(job.id), "Completed")
        self.assertEqual(self.store.job(job.id).state, "Completed")
        starts = [call for call in self.worker.transport.send.call_args_list if call.args[0] == "printFile"]
        self.assertEqual(len(starts), 1)

    def test_legacy_telemetry_protects_the_debian_updater(self):
        self.commission(complete=[6, "Print complete"])
        identity = parse_identity(VERSION)
        rules = self.worker.profiles
        self.assertEqual(inspect_state(Telemetry.parse(IDLE), identity, POLAR4.serial, rules), "unknown")
        for fields, expected in (
            ({"stl": None}, "idle"),
            ({"stl": FILE}, "unknown"),
            ({"stl": None, "file": FILE}, "unknown"),
            ({"stl": {}, "status": 3}, "active"),
            ({"stl": FILE, "status": 2, "progress": "Heating"}, "active"),
            ({"stl": {}, "status": 6, "progress": "Print complete"}, "unknown"),
            ({"stl": None, "status": 6, "progress": "Print complete"}, "idle"),
        ):
            with self.subTest(fields=fields):
                self.assertEqual(inspect_state(Telemetry.parse(dict(IDLE, **fields)), identity, POLAR4.serial,
                                               rules, print_enabled=True), expected)
        stale = replace(self.worker.snapshot, status_at=monotonic() - 60)
        self.assertIsNone(observed_idle(stale))

    def test_adapters_select_exact_firmware_and_validate_relative_stl_names(self):
        self.assertIs(adapter_for(" 1.4.01\r\n"), LEGACY)
        self.assertIs(adapter_for("17.10.11"), MODERN)
        self.assertIs(adapter_for("17.10.11-beta"), DIAGNOSTIC)
        files = [
            {"name": FILE, "path": "public/files/stl/" + FILE},
            {"name": "public/files/stl/other.stl"},
            {"path": "files/stl/third.STL"},
            {"name": "public/files/stl/../wrong.stl"},
            {"name": "http://example.invalid/fake.stl"},
        ]
        self.assertEqual(LEGACY.files(files), (FILE, "other.stl", "third.STL"))
        self.assertEqual(MODERN.files(files), (FILE,))
        self.assertEqual(LEGACY.status(dict(IDLE, stl="public/files/stl/" + FILE)).file, FILE)
        self.assertIsNone(LEGACY.status(dict(IDLE, stl="public/files/stl/../" + FILE)).file)
        self.assertEqual(MODERN.status({"status": 0, "progress": "Idle", "file": None,
                                       "targetTemperature": "190", "temperature_bed": "22"}).bed, 22)
        self.assertEqual(parse_mac([{"eth0MAC": "02:00:00:00:00:09"}]), "02:00:00:00:00:09")

    def test_actual_temperature_cannot_refresh_job_status_or_invent_a_target(self):
        self.commission(controls=["set_temperature"])
        before = self.worker.snapshot.status_at
        self.worker._command("heat", 195, True)
        self.assertEqual(self.worker.snapshot.last_requested_target, 195)
        self.assertIsNone(self.worker.snapshot.controller_target)
        self.worker._event("cmdResponse", "ok T:21.2 /195.0")
        self.assertIsNone(self.worker.snapshot.controller_target)
        stale = monotonic() - 60
        self.worker._update(status_at=stale)
        self.worker._event("temperature", "21.2")
        self.assertGreater(before, self.worker.snapshot.status_at)
        self.assertFalse(self.worker.snapshot.fresh())
        self.assertEqual(self.worker.snapshot.actual_temperature(), 21.2)
        self.assertIsNone(self.worker.snapshot.actual_temperature(monotonic() + 60))
        self.worker._event("statusUpdate", IDLE, received_at=stale)
        self.assertEqual(self.worker.snapshot.status_at, stale)
        self.assertFalse(self.worker.snapshot.fresh())

    def test_legacy_wire_controls_require_individual_verified_wire_approvals(self):
        entry = self.commission(controls=["home", "z_up", "set_temperature", "heater_off", "reload_offsets",
                                         "resume", "resume_cold_pause", "resume_filament", "pause", "filament"])
        view = self.worker.snapshot
        previous = replace(view, commissioning=replace(entry, control_protocol=""))
        with self.assertRaisesRegex(RuntimeError, "enabled"):
            validate_action(previous, "home", maintenance=True)
        for action, payload, commands in (
            ("home", None, (("gCode", "G28"), ("gCode", "G28"), ("gCode", "G0 X0 Z0 F300"))),
            ("z_up", None, (("gCode", "G91"), ("gCode", "G0 Z10 F300"), ("gCode", "G90"))),
            ("heat", 195, (("gCode", "M104 S195"), ("gCode", "M106 S255"))),
            ("heater_off", None, (("gCode", "M104 S0\nM107"),)),
            ("reload_offsets", None, (("gCode", "M501"),)),
        ):
            with self.subTest(action=action):
                self.assertEqual(validate_action(view, action, payload, maintenance=True), commands)
                with self.assertRaisesRegex(RuntimeError, "maintenance"):
                    validate_action(view, action, payload)
        with self.assertRaisesRegex(ValueError, "approved limits"):
            validate_action(view, "heat", 201, maintenance=True)
        for action in ("camera", "zcal", "wizard", "offsets"):
            with self.assertRaisesRegex(RuntimeError, "enabled"):
                validate_action(view, action, maintenance=True)
        for code, event in ((4, "resumeJob"), (9, "resumeColdPause"), (10, "resumeChangeFilament")):
            with self.subTest(code=code):
                telemetry = LEGACY.status(dict(IDLE, status=code, stl=FILE))
                self.assertEqual(validate_action(replace(view, telemetry=telemetry), "resume"), ((event, None),))
                modern = replace(view, firmware="17.10.11", telemetry=telemetry)
                self.assertEqual(validate_action(modern, "resume"), (("resumeJob", None),))
                if code != 4:
                    with self.assertRaisesRegex(RuntimeError, "unavailable"):
                        validate_action(replace(previous, telemetry=telemetry), "resume")

    def test_unknown_firmware_rejects_existing_commissioning_and_actuation(self):
        old = Commissioning.from_record({"serial": POLAR4.serial, "firmware": "future", "ready": [0, ""],
                                         "profiles": ["200 Center"], "controls": ["stop"]})
        self.worker.profiles[(POLAR4.serial.casefold(), "future")] = old
        self.worker._event("getVersion", [{"serialNumber": POLAR4.serial, "currentVersion": "future"}])
        self.worker._event("statusUpdate", IDLE)
        self.worker._event("getStlFiles", [{"name": FILE}])
        self.worker._event("enablePrintFileUI", None)
        view = self.worker.snapshot
        self.assertIsNone(commissioning_identity(view))
        self.assertIsNone(view.commissioning)
        self.assertEqual(view.state, "Diagnostics only")
        with self.assertRaisesRegex(RuntimeError, "diagnostics only"):
            validate_action(view, "start", (FILE, "200 Center"))
        with self.assertRaisesRegex(RuntimeError, "diagnostics only"):
            validate_action(view, "stop")

    def test_status_refresh_requires_maintenance_and_inactive_controller_evidence(self):
        self.commission()
        self.worker._event("statusUpdate", dict(IDLE, status=3, stl=FILE), received_at=monotonic() - 60)
        view = self.worker.snapshot
        with self.assertRaisesRegex(RuntimeError, "does not establish an idle"):
            self.worker._command("refresh_status", view.session, True)
        self.worker._event("statusUpdate", IDLE, received_at=monotonic() - 60)
        with self.assertRaisesRegex(RuntimeError, "maintenance"):
            self.worker._command("refresh_status", view.session, False)
        with self.assertRaisesRegex(RuntimeError, "maintenance"):
            self.worker._command("refresh_status", object(), True)
        self.worker._command("refresh_status", view.session, True)
        self.assertFalse(self.worker.snapshot.online)
        self.worker._event("connected", None)
        self.worker._event("getVersion", VERSION)
        self.worker._event("temperature", "21.2")
        self.worker._event("enablePrintFileUI", None)
        self.assertIsNone(observed_idle(self.worker.snapshot))
        self.worker._event("statusUpdate", IDLE)
        self.assertEqual(observed_idle(self.worker.snapshot), (0, ""))

    def test_stale_post_print_status_allows_supervised_refresh_after_native_enable(self):
        self.commission()
        self.observe(dict(IDLE, status=3, progress="Printing", stl=FILE))
        self.worker._event("statusUpdate", dict(IDLE, status=6), received_at=monotonic() - 60)
        self.assertIn("does not establish an idle", self.worker.snapshot.status_refresh_blocker())
        self.worker._event("enablePrintFileUI", None)
        view = self.worker.snapshot
        self.assertEqual(view.status_refresh_blocker(), "")
        self.assertFalse(view.start_ready)
        self.worker._command("refresh_status", view.session, True)
        self.assertFalse(self.worker.snapshot.online)
