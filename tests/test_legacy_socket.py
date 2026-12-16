"""Optional on-host synthetic legacy Socket.IO test. It binds only to loopback."""

from importlib.util import find_spec
from queue import Queue
from socketserver import ThreadingMixIn
from threading import Thread
from time import monotonic, sleep
import unittest
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from polarprintstation.printers import Printer, PrinterWorker
from polarprintstation.transport import NativeTransport


class LoopbackServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class Quiet(WSGIRequestHandler):
    def log_message(self, format, *args):
        pass


@unittest.skipUnless(find_spec("socketio") and find_spec("requests"), "Legacy Socket.IO dependencies are required")
class LegacySocketTest(unittest.TestCase):
    def test_polling_queries_loopback(self):
        import socketio

        target = socketio.Server(async_mode="threading", allow_upgrades=False, ping_interval=1, ping_timeout=3)
        @target.on("getVersion")
        def get_version(sid):
            target.emit("getVersion", [{"serialNumber": "LOOPBACK", "currentVersion": "fixture"}], room=sid)

        app = socketio.WSGIApp(target)
        with make_server("127.0.0.1", 0, app, server_class=LoopbackServer, handler_class=Quiet) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            transport = NativeTransport("127.0.0.1", server.server_port)
            events = Queue()
            try:
                transport.connect(lambda event, data: events.put((event, data)))
                transport.send("getVersion")
                deadline = monotonic() + 4
                while monotonic() < deadline:
                    event, data = events.get(timeout=max(0.01, deadline - monotonic()))
                    if event == "getVersion":
                        self.assertEqual(data[0]["serialNumber"], "LOOPBACK")
                        break
                else:
                    self.fail("Legacy server did not return a version response")
            finally:
                transport.close()
                server.shutdown()
                thread.join(2)

    def test_legacy_reconnect_requires_a_new_status_packet_on_the_new_socket(self):
        import socketio

        target = socketio.Server(async_mode="threading", allow_upgrades=False, ping_interval=1, ping_timeout=3)
        connections = []
        idle = {"status": 0, "progress": "", "stl": None}

        @target.on("connect")
        def connected(sid, environ):
            connections.append(sid)

        @target.on("getVersion")
        def version(sid):
            target.emit("getVersion", [{"serialNumber": "LOOPBACK", "currentVersion": "1.4.01\n"}], room=sid)
            target.emit("enablePrintFileUI", room=sid)
            target.emit("temperature", "21.2", room=sid)
            if len(connections) == 1:
                target.emit("statusUpdate", idle, room=sid)

        app = socketio.WSGIApp(target)
        with make_server("127.0.0.1", 0, app, server_class=LoopbackServer, handler_class=Quiet) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            worker = PrinterWorker(Printer("loopback", "Loopback", "127.0.0.1", "LOOPBACK"),
                                   lambda: NativeTransport("127.0.0.1", server.server_port), lambda _: None)
            worker.start()
            try:
                def wait_for(predicate):
                    deadline = monotonic() + 6
                    while monotonic() < deadline:
                        view = worker.snapshot
                        if predicate(view):
                            return view
                        sleep(0.02)
                    self.fail("Expected fresh loopback events")

                first = wait_for(lambda view: view.fresh() and view.print_disabled is False)
                worker._update(status_at=monotonic() - 60)
                worker.submit("refresh_status", first.session, True).result(3)
                next_view = wait_for(lambda view: view.online and view.session is not first.session
                                     and view.serial == "LOOPBACK" and view.actual_temperature() == 21.2)
                self.assertEqual(len(connections), 2)
                self.assertFalse(next_view.fresh())
                self.assertIsNone(next_view.telemetry)
                target.emit("statusUpdate", idle, room=connections[-1])
                self.assertNotEqual(wait_for(lambda view: view.fresh()).session, first.session)
            finally:
                worker.stop.set()
                worker.thread.join(5)
                server.shutdown()
                thread.join(2)
