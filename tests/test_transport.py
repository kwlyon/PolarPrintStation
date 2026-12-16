from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
import unittest

from polarprintstation.cameras import Camera
from polarprintstation.printers import Printer, PrinterWorker, validate_action
from polarprintstation.protocol import Telemetry, native_job, parse_files, parse_identity
from polarprintstation.simulator import CAPTURED, Simulator
from polarprintstation.transport import upload_stl


def eventually(predicate, timeout=4):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if predicate():
            return
        sleep(0.02)
    raise AssertionError("Condition did not become true")


class ProtocolTests(unittest.TestCase):
    def test_captured_state_and_malformed_data(self):
        status = Telemetry.parse(CAPTURED)
        self.assertEqual(status.current, 21.4)
        self.assertEqual(status.state((1, "serial connection")), "Controller not ready")
        self.assertNotIn("securityCode", status.raw)
        self.assertIsNone(Telemetry.parse({"status": "NaN"}))
        self.assertEqual(Telemetry.parse({"status": "77", "temperature": None}).state(), "Unknown")

    def test_identity_and_file_listing(self):
        self.assertEqual(parse_identity([{"serialNumber": "P3D02412", "currentVersion": "17.10.11"}]),
                         ("P3D02412", "17.10.11"))
        self.assertIsNone(parse_identity({"serialNumber": "P3D02412"}))
        self.assertEqual(parse_files([None, {"name": "../bad.stl"}, {"name": "part.stl", "path": "/remote"}]),
                         ("part.stl",))

    def test_payload_uses_firmware_constant_and_encoded_basename(self):
        data = native_job("http://192.168.10.101", "test +2.stl", "200 Center")
        self.assertEqual(data["job_id"], "123")
        self.assertEqual(data["config_file"], "http://127.0.0.1/files/config/200center.cfg")
        self.assertTrue(data["stl_file"].endswith("test%20%2B2.stl"))
        with self.assertRaises(ValueError):
            native_job("http://192.168.10.101", "part.gcode", "200 Center")

    def test_native_multipart_http(self):
        received = {}

        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                received["path"] = self.path
                received["body"] = self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(303)
                self.send_header("Location", "http://127.0.0.1:9/do-not-follow")
                self.end_headers()

            def log_message(self, fmt, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Receiver) as server, TemporaryDirectory() as directory:
            thread = Thread(target=server.handle_request, daemon=True)
            thread.start()
            path = Path(directory) / "model.stl"
            path.write_bytes(b"fixture STL")
            progress = []
            upload_stl("127.0.0.1", path, progress.append, Event(), server.server_port)
            thread.join(2)
        self.assertEqual(received["path"], "/uploadStl")
        self.assertIn(b'name="stlFile"; filename="model.stl"', received["body"])
        self.assertIn(b"fixture STL", received["body"])
        self.assertEqual(progress[-1], 100)

    def test_legacy_camera_stream_falls_back_to_http_snapshot(self):
        paths = []
        images = []
        received = Event()
        jpeg = b"\xff\xd8fixture JPEG\xff\xd9"

        class Receiver(BaseHTTPRequestHandler):
            def do_GET(self):
                paths.append(self.path)
                self.send_response(200 if self.path == "/?action=snapshot" else 503)
                self.end_headers()
                if self.path == "/?action=snapshot":
                    self.wfile.write(jpeg)

            def log_message(self, fmt, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Receiver) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            errors = []

            def frame(data):
                images.append(data)
                received.set()

            camera = Camera("127.0.0.1", frame, errors.append, snapshot_fallback=True, port=server.server_port)
            camera.start()
            try:
                self.assertTrue(received.wait(5), errors)
            finally:
                camera.stop.set()
                camera.thread.join(2)
                server.shutdown()
                thread.join(2)
        self.assertEqual(paths, ["/?action=stream", "/?action=snapshot"])
        self.assertEqual(images, [jpeg])


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.views = {}
        self.workers = []
        for index in (1, 2):
            printer = Printer(str(index), f"Test {index}", f"192.168.10.{100 + index}")
            worker = PrinterWorker(printer, lambda i=index: Simulator(f"DEMO{i}"),
                                   lambda state: self.views.update({state.printer.id: state}), demo=True)
            self.workers.append(worker)
            worker.start()
        eventually(lambda: all(self.views.get(key) and self.views[key].state == "Ready" for key in ("1", "2")))

    def tearDown(self):
        for worker in self.workers:
            worker.stop.set()
        for worker in self.workers:
            worker.thread.join(timeout=2)

    def test_failure_and_reconnect_are_isolated(self):
        first, second = self.workers
        first.submit("scenario", "Disconnect").result(2)
        eventually(lambda: self.views["1"].state == "Disconnected")
        self.assertEqual(self.views["2"].state, "Ready")
        with self.assertRaises(ConnectionError):
            first.submit("start", ("3DBenchy-Thing763622.stl", "200 Center")).result(2)
        first.submit("scenario", "Normal").result(2)
        eventually(lambda: self.views["1"].state == "Ready")

    def test_gates_unready_heat_and_unapproved_commands(self):
        good = self.views["1"]
        self.assertEqual(validate_action(good, "heat", 185, True), (("setTemperature", "185"),))
        for bad in ("NaN", 250, -1):
            with self.assertRaises(ValueError):
                validate_action(good, "heat", bad, True)
        with self.assertRaises(RuntimeError):
            validate_action(good, "console", "M115")
        with self.assertRaises(ValueError):
            validate_action(good, "console", "G0 X98", True)
        self.workers[0].submit("scenario", "Controller not ready").result(2)
        eventually(lambda: self.views["1"].state == "Controller not ready")
        with self.assertRaises(RuntimeError):
            validate_action(self.views["1"], "start", ("3DBenchy-Thing763622.stl", "200 Center"))

    def test_malformed_status_and_interrupted_upload(self):
        worker = self.workers[0]
        worker.submit("scenario", "Malformed telemetry").result(2)
        eventually(lambda: self.views["1"].state == "Stale telemetry")
        self.assertEqual(self.views["2"].state, "Ready")
        worker.submit("scenario", "Interrupted upload").result(2)
        eventually(lambda: self.views["1"].state == "Ready")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "aborted.stl"
            path.write_bytes(b"STL fixture")
            with self.assertRaises(OSError):
                worker.submit("upload", (path, lambda percent: None)).result(2)
        worker.submit("refresh").result(2)
        self.assertNotIn("aborted.stl", self.views["1"].files)
