"""Polar4 idle observations and simulated 1.4.01 job transitions."""

from dataclasses import replace
from ipaddress import IPv4Network
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import Mock

from polarprintstation.commissioning import (
    commissioning_identity, observed_idle, read_commissioning, verified_commissioning, write_commissioning,
)
from polarprintstation.jobs import Dispatch
from polarprintstation.maintenance_check import inspect_state
from polarprintstation.printers import Printer, PrinterWorker, validate_action
from polarprintstation.protocol import Telemetry, parse_identity, parse_mac
from polarprintstation.storage import Store


POLAR4 = Printer("polar4", "Polar4", "192.168.10.104", "P3D01032")
VERSION = [{"currentVersion": "1.4.01\n", "latestPolar3dVersion": "", "serialNumber": "P3D01032"}]
MAC = [{"wlan0MAC": "02:00:00:00:00:04"}]  # Captured shape with a fixture address.
IDLE = {"status": 0, "progress": "", "temperature": "21.2", "jobID": 0, "stl": None, "config": None}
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
                 "profiles": ["200 Center"], "controls": controls, "complete": complete}
        record = verified_commissioning(
            view, commissioning_identity(view), {"200 Center": "layer_height = 0.2"}, None, draft,
            {"idle", "dimensions", "native_print", "controls", "completion"},
        )
        entry = write_commissioning(self.commissioning_path, record)
        self.worker.profiles.update(read_commissioning(self.commissioning_path))
        self.worker._sync_commissioning()
        return entry

    def new_job(self):
        return self.store.add_job(FILE, None, POLAR4.id, "200 Center")

    def observe(self, data):
        self.worker._event("statusUpdate", data)
        self.dispatch.observe(self.worker.snapshot)

    def test_captured_idle_mac_and_version_allow_supervised_commissioning(self):
        view = self.worker.snapshot
        self.assertEqual((view.serial, view.firmware, view.mac), ("P3D01032", "1.4.01", "02:00:00:00:00:04"))
        self.assertEqual(view.telemetry.current, 21.2)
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
        first = self.new_job()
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
        self.observe(IDLE)

        second = self.new_job()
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

    def test_unattributed_legacy_completion_requires_review_without_replay(self):
        self.commission(complete=[6, "Print complete"])
        job = self.new_job()
        self.dispatch.begin(job, POLAR4.id)
        self.observe(dict(IDLE, status=3, progress="Printing", stl=FILE))
        self.observe(dict(IDLE, status=6, progress="Print complete"))
        self.assertEqual(self.store.job(job.id).state, "Needs review")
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
