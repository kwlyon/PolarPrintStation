from dataclasses import replace
from ipaddress import IPv4Network
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
import unittest

from polarprintstation.cameras import JpegStream
from polarprintstation.commissioning import Commissioning, demo_commissioning
from polarprintstation.jobs import Dispatch
from polarprintstation.mesh import Mesh, read_mesh, staged_name, write_stl
from polarprintstation.printers import Printer, PrinterWorker, Snapshot
from polarprintstation.protocol import Telemetry
from polarprintstation.simulator import CAPTURED, FIRMWARE, Simulator
from polarprintstation.slicing import SliceSettings, cura_command, inspect_toolpath
from polarprintstation.storage import Store, printer_address

NETWORK = IPv4Network("192.168.10.0/24")
FACET = (((0.0, 0.0, 0.0), (4.0, 0.0, 0.0), (0.0, 4.0, 3.0)),)


class ModelTests(unittest.TestCase):
    def test_transform_and_binary_round_trip(self):
        model = Mesh(FACET).transformed(2, (0, 0, 90))
        for actual, expected in zip(model.dimensions, (8, 8, 6)):
            self.assertAlmostEqual(actual, expected)
        model.validate(14, 10)
        with self.assertRaises(ValueError):
            model.validate(10, 10)
        with self.assertRaises(ValueError):
            model.validate(14, 5)
        with TemporaryDirectory() as directory:
            path = Path(directory) / staged_name("model", "a" * 12)
            write_stl(path, model)
            for actual, expected in zip(read_mesh(path).dimensions, model.dimensions):
                self.assertAlmostEqual(actual, expected)

    def test_obj_triangulates_faces_and_checks_indices(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "model.obj"
            path.write_text("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf -4 -3 -2 -1\n", encoding="utf-8")
            self.assertEqual(len(read_mesh(path).facets), 2)
            path.write_text("v 0 0 0\nf 0 1 2\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                read_mesh(path)

    def test_cura_argv_and_preview(self):
        with TemporaryDirectory() as directory:
            local = Path(directory)
            definition = local / "test.def.json"
            definition.write_text("{}", encoding="utf-8")
            gcode = local / "test.gcode"
            args = cura_command("CuraEngine", definition, local / "part.stl", gcode,
                                SliceSettings(infill=35, supports=True))
            self.assertEqual(args[:3], ["CuraEngine", "slice", "-j"])
            self.assertEqual(Path(args[3]), definition.resolve())
            self.assertIn("infill_sparse_density=35", args)
            self.assertIn("support_enable=true", args)
            with self.assertRaises(ValueError):
                SliceSettings(layer=20).options()
            gcode.write_text(";TIME:42\n;Filament used: 0.12m\n;LAYER:0\nM82\nG1 X1 Y2 E0.5\n"
                             "G92 E0\nG91\nM83\nG1 X2 Y3 E1\nG1 X1 Y0 E-0.1\n",
                             encoding="utf-8")
            preview = inspect_toolpath(gcode)
            self.assertEqual(preview.seconds, 42)
            self.assertEqual(preview.filament_mm, 120)
            self.assertEqual(preview.layers[0], [(0, 0, 1, 2), (1, 2, 3, 5)])

    def test_camera_frame_split_and_size_limit(self):
        stream = JpegStream(max_frame=10)
        self.assertEqual(list(stream.feed(b"header\xff")), [])
        self.assertEqual(list(stream.feed(b"\xd8a\xff\xd9\xff\xd8b")), [b"\xff\xd8a\xff\xd9"])
        self.assertEqual(list(stream.feed(b"\xff\xd9")), [b"\xff\xd8b\xff\xd9"])
        with self.assertRaises(ValueError):
            list(stream.feed(b"\xff\xd8" + b"a" * 11))


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.temp = Path(self.directory.name)
        self.store = Store(self.temp / "test.sqlite3")
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(lambda: self.store.close())
        self.printer = Printer("p", "Test", "192.168.10.101", "SIM01", "200 Center")
        self.store.save_printer(self.printer, NETWORK)
        self.profile = demo_commissioning("SIM01", FIRMWARE)
        self.views = {"p": Snapshot(self.printer, online=True, serial="SIM01", firmware=FIRMWARE,
                                    telemetry=Telemetry.parse(dict(CAPTURED, status=0, progress="Demo ready")),
                                    status_at=monotonic(), files=("test.stl",), files_at=monotonic(),
                                    commissioning=self.profile, simulated=True)}
        self.sent = []
        self.notices = []
        self.dispatch = Dispatch(self.store, self.views, self.issue, self.notices.append, lambda: None)

    def issue(self, key, action, data, maintenance, done):
        self.sent.append((key, action, data, maintenance, done))

    def test_registry_duplicate_addresses_serials_and_network(self):
        with self.assertRaises(ValueError):
            self.store.save_printer(Printer("q", "Other", self.printer.address), NETWORK)
        with self.assertRaises(ValueError):
            self.store.save_printer(Printer("q", "Other", "192.168.10.102", "sim01"), NETWORK)
        self.assertEqual(self.store.printers(), [self.printer])
        with self.assertRaises(ValueError):
            printer_address("192.168.9.102", NETWORK)
        with self.assertRaises(ValueError):
            printer_address("8.8.8.8", IPv4Network("0.0.0.0/0"))

    def test_permanent_removal_enforces_maintenance_and_preserves_models(self):
        model = self.temp / "local.stl"
        model.write_bytes(b"local model")
        local = self.store.add_job(model.name, model, "", "200 Center")
        remote = self.store.add_job("test.stl", None, "p", "200 Center")
        self.store.transition(remote.id, "Queued", "Completed")
        with self.assertRaises(PermissionError):
            self.store.delete_jobs([local.id, remote.id])
        with self.assertRaisesRegex(ValueError, "No jobs were deleted"):
            self.store.delete_jobs([remote.id, local.id], maintenance=True, finished_only=True)
        self.assertIsNotNone(self.store.job(remote.id))
        self.assertEqual(self.store.delete_jobs([remote.id, local.id, local.id], maintenance=True), 2)
        self.assertEqual(self.store.jobs(), [])
        self.assertEqual(model.read_bytes(), b"local model")
        self.assertEqual(self.views["p"].files, ("test.stl",))
        self.assertEqual(self.sent, [])

    def test_bulk_removal_rolls_back_if_a_row_disappears_and_accepts_active_jobs(self):
        finished = self.store.add_job("finished.stl", None, "p", "200 Center")
        current = self.store.add_job("current.stl", None, "p", "200 Center")
        self.store.transition(finished.id, "Queued", "Canceled")
        other = Store(self.temp / "test.sqlite3")
        try:
            other.reserve(current.id, "p")
            with self.assertRaisesRegex(ValueError, "No jobs were deleted"):
                self.store.delete_jobs([finished.id, current.id], maintenance=True, finished_only=True)
            self.assertEqual(other.job(finished.id).state, "Canceled")
            other.transition(current.id, "Starting", "Printing")
            with self.assertRaisesRegex(ValueError, "No jobs were deleted"):
                self.store.delete_jobs([finished.id, current.id, "missing"], maintenance=True)
            self.assertEqual(other.job(finished.id).state, "Canceled")
            self.assertEqual(other.occupied("p").state, "Printing")
            self.assertEqual(self.dispatch.delete([finished.id, current.id], maintenance=True), 2)
            self.assertIsNone(other.occupied("p"))
            self.assertEqual(self.sent, [])
        finally:
            other.close()

    def test_deleting_upload_cannot_trigger_start(self):
        path = self.temp / "upload.stl"
        path.write_bytes(b"staged file")
        job = self.store.add_job(path.name, path, "p", "200 Center")
        self.dispatch.begin(job, "p")
        self.assertEqual(self.sent[0][1], "upload")
        self.assertEqual(self.dispatch.delete([job.id], maintenance=True), 1)
        self.sent[0][-1](None)
        self.dispatch.observe(replace(self.views["p"], files_revision=1, files=(path.name,)))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.dispatch.waiting, {})
        self.assertTrue(path.exists())

    def test_deleting_start_holds_off_new_dispatch_until_fresh_status(self):
        from unittest.mock import patch

        first = self.store.add_job("test.stl", None, "p", "200 Center")
        second = self.store.add_job("test.stl", None, "p", "200 Center")
        self.dispatch.begin(first, "p")
        self.dispatch.delete([first.id], maintenance=True)
        self.assertIsNone(self.store.occupied("p"))
        self.assertEqual(self.dispatch.candidates(second), [])
        self.sent[0][-1](None)
        deadline = self.dispatch.pending_starts["p"][1]
        with patch("polarprintstation.jobs.monotonic", return_value=deadline + 1):
            self.dispatch.observe(replace(self.views["p"], online=False))
            self.assertEqual(self.dispatch.candidates(second), [])
            refreshed = replace(self.views["p"], status_at=deadline)
            self.views["p"] = refreshed
            self.dispatch.observe(refreshed)
        self.assertEqual(self.dispatch.candidates(second), ["p"])

    def test_only_one_start_and_recovery_never_requests_start(self):
        first = self.store.add_job("test.stl", None, "p", "200 Center")
        second = self.store.add_job("test.stl", None, "p", "200 Center")
        self.dispatch.begin(first, "p")
        with self.assertRaises(RuntimeError):
            self.dispatch.begin(second, "p")
        self.assertEqual(len(self.sent), 1)
        self.store.close()
        self.store = Store(self.temp / "test.sqlite3")
        self.store.recover()
        self.assertEqual(self.store.job(first.id).state, "Needs review")
        self.assertEqual(self.store.job(second.id).state, "Queued")
        new_dispatch = Dispatch(self.store, self.views, self.issue, self.notices.append, lambda: None)
        new_dispatch.observe(self.views["p"])
        self.assertEqual(len(self.sent), 1)
        new_dispatch.reconcile(self.store.job(first.id), "Failed")
        self.assertEqual(self.store.job(first.id).state, "Failed")
        self.assertEqual(new_dispatch.candidates(self.store.job(second.id)), ["p"])
        self.assertEqual(len(self.sent), 1)

    def test_confirm_active_completion_and_stop(self):
        first = self.store.add_job("test.stl", None, "p", "200 Center", email="modern-fixture@example.invalid")
        self.dispatch.begin(first, "p")
        current = self.views["p"]
        active = replace(current, telemetry=Telemetry.parse(dict(CAPTURED, status=3, progress="Printing",
                                                                  file="test.stl", estimatedTime=17)))
        self.dispatch.observe(active)
        self.assertEqual(self.store.job(first.id).state, "Printing")
        self.assertEqual(self.store.job(first.id).estimate, 17)
        complete = replace(current, telemetry=Telemetry.parse(dict(CAPTURED, status=6, progress="Demo complete",
                                                                    file="test.stl")))
        self.dispatch.observe(complete)
        self.dispatch.observe(complete)
        self.assertEqual(self.store.job(first.id).state, "Completed")
        self.assertEqual(self.store.outbox.job_states(), {first.id: "Pending"})
        self.assertEqual(len(self.sent), 1)

        second = self.store.add_job("test.stl", None, "p", "200 Center")
        self.dispatch.begin(second, "p")
        self.dispatch.observe(active)
        self.views["p"] = active
        self.dispatch.stop("p")
        self.assertEqual(self.store.job(second.id).state, "Stop requested")
        self.dispatch.observe(current)
        self.assertEqual(self.store.job(second.id).state, "Canceled")

    def test_upload_verified_before_start_and_failed_upload_can_retry(self):
        path = self.temp / "new.stl"
        write_stl(path, Mesh(FACET))
        job = self.store.add_job(path.name, path, "", "200 Center")
        self.dispatch.begin(job, "p")
        self.assertEqual([value[1] for value in self.sent], ["upload"])
        self.sent[0][-1](None)
        current = self.views["p"]
        self.dispatch.observe(current)
        self.assertEqual(len(self.sent), 1)
        fresh = replace(current, files_revision=1, files=(path.name,))
        self.dispatch.observe(fresh)
        self.assertEqual([value[1] for value in self.sent], ["upload", "start"])
        self.dispatch.observe(replace(current, online=False))
        self.assertEqual(self.store.job(job.id).state, "Needs review")
        self.assertEqual(len(self.sent), 2)

    def test_reordering_and_crash_interrupted_upload(self):
        first = self.store.add_job("a.stl", self.temp / "a.stl", "", "200 Center")
        second = self.store.add_job("b.stl", self.temp / "b.stl", "", "200 Center")
        self.store.move(second.id, -1)
        self.assertEqual([entry.id for entry in self.store.jobs()], [second.id, first.id])
        self.store.reserve(second.id, "p")
        self.store.recover()
        self.assertEqual(self.store.job(second.id).state, "Failed")

    def test_model_to_mock_print_and_reconnect_without_replay(self):
        now = [100.]
        simulator = Simulator("SIM01", clock=lambda: now[0])
        view = {}
        worker = PrinterWorker(self.printer, lambda: simulator, lambda state: view.update(p=state), demo=True)
        worker.start()
        self.addCleanup(worker.thread.join, 2)
        self.addCleanup(worker.stop.set)

        def await_view(condition):
            deadline = monotonic() + 4
            while monotonic() < deadline:
                result = view.get("p")
                if result and condition(result):
                    return result
                sleep(0.03)
            self.fail("Expected simulator state did not arrive")

        await_view(lambda state: state.state == "Ready")
        model = self.temp / "prepared.stl"
        write_stl(model, Mesh(FACET))
        job = self.store.add_job(model.name, model, "", "200 Center")
        commands = []
        def issue(key, action, data, maintenance, done):
            commands.append(action)
            worker.submit(action, data, maintenance).result(3)
            done(None)
        dispatch = Dispatch(self.store, view, issue, self.notices.append, lambda: None)
        dispatch.begin(job, "p")
        dispatch.observe(await_view(lambda state: model.name in state.files))
        now[0] += 5
        dispatch.observe(await_view(lambda state: state.state == "Printing"))
        self.assertEqual(self.store.job(job.id).state, "Printing")
        worker.submit("pause").result(2)
        now[0] += 1
        await_view(lambda state: state.state == "Paused")
        worker.submit("resume").result(2)
        now[0] += 30
        dispatch.observe(await_view(lambda state: state.state == "Completed"))
        self.assertEqual(self.store.job(job.id).state, "Completed")
        self.assertEqual(commands, ["upload", "start"])
        worker.submit("demo_clear").result(2)
        now[0] += 1
        await_view(lambda state: state.state == "Ready")

    def test_commissioning_rejects_serial_connection(self):
        record = {"serial": "P3D02412", "firmware": "17.10.11", "ready": [1, "Serial Connection"]}
        with self.assertRaises(ValueError):
            Commissioning.from_record(record)

    def test_hardware_idle_signatures_reach_queue_dispatch(self):
        for name, serial, address, firmware, commissioned, progress in (
            ("Polar1", "P3D02412", "192.168.10.101", "17.10.11", "", ""),
            ("Polar2", "P3D05429", "192.168.10.102", "17.10.11", "Idle", "Idle"),
            ("Polar3", "P3D02413", "192.168.10.103", "17.10.11", "", "Idle"),
            ("Polar4", "P3D01032", "192.168.10.104", "1.4.01", "Idle", ""),
        ):
            with self.subTest(printer=name):
                printer = Printer("p", name, address, serial)
                self.store.save_printer(printer, NETWORK)
                profile = Commissioning.from_record({
                    "serial": serial, "firmware": firmware, "ready": [0, commissioned], "profiles": ["200 Center"],
                })
                worker = PrinterWorker(printer, None, lambda _: None, {(serial.casefold(), firmware): profile})
                # Distribute the firmware observations without opening a socket.
                worker._update(online=True, session=object())
                worker._event("getVersion", [{"serialNumber": serial, "currentVersion": firmware}])
                worker._event("getStlFiles", [{"name": "test.stl"}])
                field = "stl" if firmware == "1.4.01" else "file"
                worker._event("statusUpdate", {"status": 0, "progress": progress, field: None})
                job = self.store.add_job("test.stl", None, "p", "200 Center")
                self.views["p"] = worker.snapshot
                if not progress:
                    self.assertFalse(self.dispatch.candidates(job))
                    self.assertEqual(self.dispatch.start_blockers(job, "p"),
                                     ["Waiting for native firmware to enable print start"])
                else:
                    self.assertEqual(self.dispatch.candidates(job), ["p"])
                worker._event("enablePrintFileUI", None)
                self.views["p"] = worker.snapshot
                self.assertEqual(self.views["p"].state, "Ready")
                self.assertEqual(self.dispatch.candidates(job), ["p"])
                self.dispatch.begin(job, "p")
                self.assertEqual(self.sent[-1][1:3], ("start", ("test.stl", "200 Center")))
                worker._event("statusUpdate", {"status": 3, "progress": "Printing", field: "test.stl"})
                self.dispatch.observe(worker.snapshot)
                self.assertEqual(self.store.job(job.id).state, "Printing")
                worker._event("enablePrintFileUI", None)
                worker._event("statusUpdate", {"status": 0, "progress": progress, field: None})
                self.views["p"] = worker.snapshot
                self.dispatch.observe(worker.snapshot)
                self.assertEqual(self.store.job(job.id).state, "Ended")
                self.assertIsNone(self.store.occupied("p"))

    def test_post_print_requires_clear_model_and_new_native_permission(self):
        from unittest.mock import Mock

        first = self.store.add_job("test.stl", None, "p", "200 Center")
        second = self.store.add_job("test.stl", None, "p", "200 Center")
        for firmware, field in (("17.10.11", "file"), ("1.4.01", "stl")):
            with self.subTest(firmware=firmware):
                profile = Commissioning.from_record({
                    "serial": self.printer.serial, "firmware": firmware, "ready": [0, ""],
                    "profiles": ["200 Center"],
                })
                worker = PrinterWorker(self.printer, None, lambda _: None,
                                       {(self.printer.serial.casefold(), firmware): profile})
                worker.transport = Mock()
                worker._event("connected", None)
                worker._event("getVersion", [{"serialNumber": self.printer.serial, "currentVersion": firmware}])
                worker._event("getStlFiles", [{"name": first.filename}])

                def status(code, progress, model):
                    worker._event("statusUpdate", {"status": code, "progress": progress, field: model})
                    self.views["p"] = worker.snapshot
                    self.dispatch.observe(worker.snapshot)

                worker._event("enablePrintFileUI", None)
                status(0, "", None)
                self.dispatch.begin(first, "p")
                worker._command("start", (first.filename, first.profile), False)
                status(3, "Printing", first.filename)
                self.assertEqual(self.store.job(first.id).state, "Printing")
                status(6, "", None)
                self.assertEqual(worker.snapshot.state, "Print ended")
                self.assertIn("Waiting for the printer to re-enable printing after the last job",
                              self.dispatch.start_blockers(second, "p"))
                self.assertEqual(self.store.job(first.id).state, "Printing")
                worker._event("enablePrintFileUI", None)
                status(6, "", first.filename)
                self.assertEqual(self.dispatch.candidates(second), [])
                worker._event("disablePrintFileUI", None)
                status(6, "", None)
                self.assertEqual(self.dispatch.candidates(second), [])
                worker._event("enablePrintFileUI", None)
                status(6, "", None)
                self.assertEqual(self.store.job(first.id).state, "Ended")
                self.assertEqual(self.dispatch.candidates(second), ["p"])
                path = self.temp / "upload.stl"
                worker._command("upload", (path, lambda percent: None), False)
                self.assertEqual(worker.transport.upload.call_args.args[0], path)
                worker._command("start", (second.filename, second.profile), False)
                self.assertEqual(worker.transport.send.call_args.args[0], "printFile")
                self.assertFalse(worker.snapshot.start_ready)
                self.assertEqual(self.store.delete_jobs([first.id], maintenance=True, finished_only=True), 1)
                first = self.store.add_job("test.stl", None, "p", "200 Center")

    def test_status_six_cannot_override_unknown_or_unsafe_telemetry(self):
        from polarprintstation.printers import validate_action

        view = self.views["p"]
        view = replace(view, print_disabled=False, print_reenabled=True)
        for sample in (
                {"status": 6, "progress": ""},
                {"status": 6, "progress": "", "file": {}},
                {"status": 6, "progress": None, "file": None},
                {"status": 6, "progress": "Serial Connection", "file": None},
                {"status": 6, "progress": "Still printing", "file": None},
                {"status": 0, "progress": "Uncommissioned state", "file": None}):
            with self.subTest(sample=sample), self.assertRaises(RuntimeError):
                validate_action(replace(view, telemetry=Telemetry.parse(sample)),
                                "start", ("test.stl", "200 Center"))

    def test_print_anyway_is_rechecked_before_upload_and_start(self):
        from unittest.mock import Mock

        profile_key = (self.printer.serial.casefold(), FIRMWARE)
        worker = PrinterWorker(self.printer, None, lambda _: None, {profile_key: self.profile},
                               demo=True, demo_default=False)
        worker.transport = Mock()
        view = replace(self.views["p"], session=object(), print_disabled=False, print_reenabled=True,
                       telemetry=Telemetry.parse(dict(CAPTURED, status=0, progress="Standby")))
        self.views["p"] = worker.snapshot = view
        path = self.temp / "new.stl"
        job = self.store.add_job(path.name, path, "p", "200 Center")
        self.assertEqual(self.dispatch.candidates(job), [])
        override = self.dispatch.override_options(job)["p"]
        with self.assertRaisesRegex(RuntimeError, "requires Maintenance"):
            self.dispatch.begin(job, "p", override=override)
        self.dispatch.begin(job, "p", override=override, maintenance=True)
        _, action, payload, maintenance, uploaded = self.sent[-1]
        self.assertEqual(action, "force_upload")
        worker._command(action, payload, maintenance)
        worker.transport.upload.assert_called_once()
        uploaded(None)
        verified = replace(view, files_revision=1, files=(path.name,))
        self.dispatch.observe(verified)
        _, action, payload, maintenance, _ = self.sent[-1]
        self.assertEqual(action, "force_start")
        worker.snapshot = verified
        with self.assertRaisesRegex(RuntimeError, "requires Maintenance"):
            worker._command(action, payload, False)
        for changed in (
                replace(verified, session=object()), replace(verified, print_disabled=True),
                replace(verified, print_reenabled=False), replace(verified, status_at=monotonic() - 60),
                replace(verified, files_at=monotonic() - 60), replace(verified, files=()),
                replace(verified, identity_conflict=True), replace(verified, commissioning=None),
                replace(verified, printer=replace(self.printer, enabled=False)),
                replace(verified, telemetry=Telemetry.parse({"status": 0, "progress": "Standby"})),
                replace(verified, telemetry=Telemetry.parse(dict(CAPTURED, status=3, progress="Printing")))):
            with self.subTest(changed=changed), self.assertRaises(RuntimeError):
                worker.snapshot = changed
                if changed.commissioning is None:
                    worker.profiles.pop(profile_key, None)
                else:
                    worker.profiles[profile_key] = self.profile
                worker._command(action, payload, maintenance)
        self.assertFalse(any(call.args[0] == "printFile" for call in worker.transport.send.call_args_list))
        worker.snapshot = verified
        worker._command(action, payload, maintenance)
        self.assertEqual(worker.transport.send.call_args.args[0], "printFile")
        self.assertIsNone(worker.snapshot.start_override)

    def test_print_anyway_preserves_queue_and_telemetry_requirements(self):
        view = replace(self.views["p"], session=object(), print_disabled=False, print_reenabled=True)
        job = self.store.add_job("test.stl", None, "p", "200 Center")
        for status, progress in ((0, "Fault"), (0, "Heating"), (0, "Serial Connection"), (1, "Standby")):
            with self.subTest(status=status, progress=progress):
                self.views["p"] = replace(view, telemetry=Telemetry.parse(dict(CAPTURED, status=status, progress=progress)))
                self.assertEqual(self.dispatch.override_options(job), {})
        self.views["p"] = replace(view, telemetry=Telemetry.parse(dict(CAPTURED, status=0, progress="Standby")))
        self.assertTrue(self.dispatch.override_options(job))
        held = self.store.add_job("test.stl", None, "p", "200 Center")
        self.store.reserve(held.id, "p")
        self.assertEqual(self.dispatch.override_options(job), {})

    def test_blank_readiness_clears_on_reconnect_and_rejects_ambiguous_telemetry(self):
        from unittest.mock import Mock
        from polarprintstation.printers import validate_action

        firmware = "17.10.11"
        profile = Commissioning.from_record({
            "serial": self.printer.serial, "firmware": firmware, "ready": [0, ""], "profiles": ["200 Center"],
        })
        with self.assertRaises(ValueError):
            Commissioning.from_record({"serial": self.printer.serial, "firmware": firmware, "ready": [1, ""]})
        worker = PrinterWorker(self.printer, None, lambda _: None, {(self.printer.serial.casefold(), firmware): profile})
        worker.transport = Mock()
        worker.snapshot = replace(self.views["p"], commissioning=profile, simulated=False, firmware=firmware)
        blank = {"status": 0, "progress": "", "file": None}
        worker._event("statusUpdate", blank)
        with self.assertRaisesRegex(RuntimeError, "Waiting for native firmware"):
            validate_action(worker.snapshot, "start", ("test.stl", "200 Center"))
        worker._event("enablePrintFileUI", None)
        self.assertEqual(validate_action(worker.snapshot, "start", ("test.stl", "200 Center"))[0][0], "printFile")
        stale = replace(worker.snapshot, status_at=monotonic() - 60)
        with self.assertRaisesRegex(RuntimeError, "Status telemetry is stale"):
            validate_action(stale, "start", ("test.stl", "200 Center"))
        for serial, reported in ((self.printer.serial, "other firmware"), ("wrong-serial", firmware)):
            worker._event("getVersion", [{"serialNumber": serial, "currentVersion": reported}])
            with self.assertRaisesRegex(RuntimeError, "Commissioning is required"):
                validate_action(worker.snapshot, "start", ("test.stl", "200 Center"))
        worker._event("getVersion", [{"serialNumber": self.printer.serial, "currentVersion": firmware}])
        worker._event("getStlFiles", [{"name": "test.stl"}])
        for data in (
            {"status": 0, "file": None},
            dict(blank, progress=None), dict(blank, progress=" "), dict(blank, progress="Starting"),
            dict(blank, file="other.stl"), {"status": 0, "progress": ""}, dict(blank, file=42),
        ):
            with self.subTest(data=data):
                worker._event("statusUpdate", data)
                with self.assertRaises(RuntimeError):
                    validate_action(worker.snapshot, "start", ("test.stl", "200 Center"))
        worker._event("statusUpdate", blank)
        worker._event("disablePrintFileUI", None)
        with self.assertRaisesRegex(RuntimeError, "Native firmware has disabled"):
            validate_action(worker.snapshot, "start", ("test.stl", "200 Center"))
        worker._event("enablePrintFileUI", None)
        worker._event("disconnected", None)
        worker._event("connected", None)
        worker._event("getVersion", [{"serialNumber": self.printer.serial, "currentVersion": firmware}])
        worker._event("getStlFiles", [{"name": "test.stl"}])
        worker._event("statusUpdate", blank)
        with self.assertRaisesRegex(RuntimeError, "Waiting for native firmware"):
            validate_action(worker.snapshot, "start", ("test.stl", "200 Center"))
        self.assertEqual(Telemetry.parse(blank).state(print_enabled=True), "Unknown")

    def test_queue_explains_concurrent_blockers_for_assigned_printer(self):
        held = self.store.add_job("test.stl", None, "p", "200 Center")
        self.store.reserve(held.id, "p")
        waiting = self.store.add_job("missing.stl", None, "p", "200 Radius")
        profile = replace(self.profile, profiles=("200 Center",))
        telemetry = Telemetry.parse({"status": 1, "progress": "Serial Connection", "file": "external.stl"})
        old = monotonic() - 60
        self.views["p"] = replace(self.views["p"], telemetry=telemetry, status_at=old, files_at=old,
                                  commissioning=profile, print_disabled=True, identity_conflict=True)
        self.views["other"] = self.views["p"]
        options = self.dispatch.start_options(waiting)
        self.assertEqual(list(options), ["p"])
        self.assertEqual(options["p"], [
            "Status telemetry is stale",
            "Printer identity conflicts with the registry",
            "Onboard profile '200 Radius' is not approved for this printer",
            "Printer reports active file 'external.stl'",
            "Reported status 1, progress 'serial connection' differs from commissioned ready status 0, progress 'demo ready'",
            "Controller reports Controller not ready",
            "Native firmware has disabled print start",
            "Printer file list is stale",
            "File 'missing.stl' is missing from the printer file list",
            "Printer is reserved by 'test.stl' (Starting)",
        ])
        self.assertFalse(self.dispatch.candidates(waiting))

    def test_local_dispatch_explains_build_volume_and_filename_collision(self):
        job = self.store.add_job("test.stl", self.temp / "test.stl", "p", "200 Center")
        self.views["p"] = replace(self.views["p"], commissioning=replace(self.profile, diameter=None))
        self.assertEqual(self.dispatch.start_blockers(job, "p"), [
            "File 'test.stl' is already stored on the printer",
            "Measured build diameter and height are required for local STL jobs",
        ])
