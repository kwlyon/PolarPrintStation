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
        first = self.store.add_job("test.stl", None, "p", "200 Center")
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
        self.assertEqual(self.store.job(first.id).state, "Completed")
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
