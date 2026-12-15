"""Optional on-host synthetic legacy Socket.IO test. It binds only to loopback."""

from importlib.util import find_spec
from queue import Queue
from socketserver import ThreadingMixIn
from threading import Thread
from time import monotonic
import unittest
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from polarprintstation.transport import NativeTransport


@unittest.skipUnless(find_spec("socketio") and find_spec("requests"), "Legacy Socket.IO dependencies are required")
class LegacySocketTest(unittest.TestCase):
    def test_polling_queries_loopback(self):
        import socketio

        class LoopbackServer(ThreadingMixIn, WSGIServer):
            daemon_threads = True

        class Quiet(WSGIRequestHandler):
            def log_message(self, format, *args):
                pass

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
