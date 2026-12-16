"""A bounded MJPEG receiver. JPEG decoding happens in the caller's worker."""

from http.client import HTTPConnection
from threading import Event, Thread
from time import monotonic


class JpegStream:
    def __init__(self, max_frame=3 * 1024 * 1024):
        self.max_frame = max_frame
        self.buffer = bytearray()

    def feed(self, chunk):
        self.buffer.extend(chunk)
        while self.buffer:
            start = self.buffer.find(b"\xff\xd8")
            if start < 0:
                del self.buffer[:-1]
                return
            end = self.buffer.find(b"\xff\xd9", start + 2)
            if end < 0:
                if len(self.buffer) - start > self.max_frame:
                    self.buffer.clear()
                    raise ValueError("Camera frame exceeded size limit")
                del self.buffer[:start]
                return
            if end + 2 - start <= self.max_frame:
                yield bytes(self.buffer[start:end + 2])
            del self.buffer[:end + 2]


class Camera:
    def __init__(self, address, frame, error, *, snapshot_fallback=False, port=8080):
        self.stop = Event()
        self.port = port
        self.snapshot_fallback = snapshot_fallback
        self.thread = Thread(target=self._run, args=(address, frame, error), daemon=True,
                             name="Camera-" + address)

    def start(self):
        self.thread.start()

    def _run(self, address, frame, error):
        action = "stream"
        while not self.stop.is_set():
            connection = HTTPConnection(address, self.port, timeout=3)
            try:
                connection.request("GET", f"/?action={action}")
                response = connection.getresponse()
                if response.status != 200:
                    raise OSError(f"HTTP {response.status}")
                if action == "snapshot":
                    frame(self._snapshot(response))
                    continue
                stream = JpegStream()
                delivered = 0.0
                last_jpeg = monotonic()
                while not self.stop.is_set():
                    chunk = response.read1(16384)
                    if not chunk:
                        raise ConnectionError("Camera ended the stream")
                    now = monotonic()
                    for jpeg in stream.feed(chunk):
                        last_jpeg = now
                        if now - delivered >= 0.18:
                            frame(jpeg)
                            delivered = now
                    if now - last_jpeg > 8:
                        raise TimeoutError("No JPEG frames received")
            except (OSError, ValueError) as exc:
                if self.snapshot_fallback and action == "stream":
                    action = "snapshot"
                    continue
                if not self.stop.is_set():
                    error(str(exc))
            except Exception as exc:
                if not self.stop.is_set():
                    error(f"Camera stream error: {exc}")
            finally:
                connection.close()
                if action == "snapshot":
                    self.stop.wait(1)
            self.stop.wait(3)

    def _snapshot(self, response):
        data = bytearray()
        limit = 3 * 1024 * 1024
        deadline = monotonic() + 5
        while len(data) <= limit and monotonic() < deadline and not self.stop.is_set():
            chunk = response.read1(min(16384, limit + 1 - len(data)))
            if not chunk:
                if data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"):
                    return bytes(data)
                raise ValueError("Camera did not return a JPEG snapshot")
            data.extend(chunk)
        raise OSError("Camera snapshot canceled, timed out, or exceeded the size limit")
