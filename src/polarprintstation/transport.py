"""Polling Socket.IO client and bounded, single-origin HTTP transfers."""

from collections.abc import Callable
from http.client import HTTPConnection, HTTPException
from pathlib import Path
import re
from threading import Event
from time import monotonic
from typing import Protocol
from uuid import uuid4

from .native_supports import config_digest, support_config
from .protocol import INCOMING, NATIVE_PROFILES, ONBOARD_PROFILES, SUPPORT_VARIANTS, stl_name

TimeoutSeconds = 4
MaxUpload = 100 * 1024 * 1024
MaxOnboardConfig = 128 * 1024
Receiver = Callable[[str, object], None]


class Transport(Protocol):
    def connect(self, sink: Receiver) -> None: ...
    def close(self) -> None: ...
    def send(self, event: str, payload: object = None) -> None: ...
    def upload(self, path: Path, progress: Callable[[int], None], stop: Event) -> None: ...
    def tick(self) -> None: ...


def multipart_parts(name, boundary):
    name = stl_name(name)
    start = (f"--{boundary}\r\n"
             f'Content-Disposition: form-data; name="stlFile"; filename="{name}"\r\n'
             "Content-Type: application/octet-stream\r\n\r\n").encode("utf-8")
    return start, f"\r\n--{boundary}--\r\n".encode("ascii")


def upload_stl(address, path, progress, stop, port=80):
    path = Path(path)
    boundary = "PolarPrintStation-" + uuid4().hex
    start, end = multipart_parts(path.name, boundary)
    connection = HTTPConnection(address, port=port, timeout=TimeoutSeconds)
    deadline = monotonic() + 180
    try:
        with path.open("rb") as model:
            size = path.stat().st_size
            if not 0 < size <= MaxUpload:
                raise ValueError("STL size must be between 1 byte and 100 MiB")
            if stop.is_set():
                raise RuntimeError("Upload canceled")
            connection.putrequest("POST", "/uploadStl")
            connection.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")
            connection.putheader("Content-Length", str(len(start) + size + len(end)))
            connection.endheaders()
            connection.send(start)
            sent = 0
            reported = -1
            while sent < size:
                if stop.is_set() or monotonic() >= deadline:
                    raise TimeoutError("Upload canceled or timed out")
                chunk = model.read(min(size - sent, 65536))
                if not chunk:
                    raise OSError("Model changed during upload")
                connection.send(chunk)
                sent += len(chunk)
                percent = sent * 100 // size
                if percent != reported:
                    progress(percent)
                    reported = percent
            connection.send(end)
        response = connection.getresponse()
        if not (200 <= response.status < 300 or response.status in {302, 303}):
            raise OSError(f"Printer upload returned HTTP {response.status}")
        # The form can redirect back to the printer UI. Verify through a fresh file list.
    finally:
        connection.close()


def retrieve_onboard_profiles(transport, *, supports=False):
    profiles, errors = {}, {}
    for name in NATIVE_PROFILES:
        try:
            profiles[name] = transport.read_onboard_config(name)
        except (OSError, ValueError, HTTPException) as error:
            errors[name] = str(error)
    if supports:
        for name, (base, everywhere) in SUPPORT_VARIANTS.items():
            stock = profiles.get(base)
            if stock is None:
                continue
            try:
                candidate = transport.read_onboard_config(name)
                if config_digest(candidate) != config_digest(support_config(stock, everywhere=everywhere)):
                    raise ValueError("Preset differs from the stock configuration plus supports")
                profiles[name] = candidate
            except (OSError, ValueError, HTTPException) as error:
                errors[name] = str(error)
    return profiles, errors


class NativeTransport:
    def __init__(self, address, port=80):
        self.address = address
        self.port = port
        self.client = None
        self.http = None

    def read_onboard_config(self, name):
        connection = HTTPConnection(self.address, port=self.port, timeout=TimeoutSeconds)
        try:
            connection.request("GET", "/files/config/" + ONBOARD_PROFILES[name])
            response = connection.getresponse()
            if response.status != 200:
                raise OSError(f"Printer returned HTTP {response.status}")
            chunks = bytearray()
            deadline = monotonic() + TimeoutSeconds
            while len(chunks) <= MaxOnboardConfig:
                if monotonic() >= deadline:
                    raise TimeoutError("Profile download timed out")
                chunk = response.read1(min(8192, MaxOnboardConfig + 1 - len(chunks)))
                if not chunk:
                    break
                chunks.extend(chunk)
        finally:
            connection.close()
        if not chunks or len(chunks) > MaxOnboardConfig:
            raise ValueError("Profile is empty or exceeds the download limit")
        try:
            text = chunks.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError("Expected a text slicing profile") from error
        if ("\x00" in text or text.lstrip().startswith("<")
                or not re.search(r"(?m)^\s*[\w.-]+\s*=", text)):
            raise ValueError("Response is not a slicing configuration")
        return text

    def connect(self, sink):
        import requests
        import socketio

        self.http = requests.Session()
        self.http.trust_env = False
        self.http.max_redirects = 0
        self.client = socketio.Client(reconnection=False, request_timeout=TimeoutSeconds,
                                      http_session=self.http)
        self.client.on("connect", lambda *args: sink("connected", None))
        self.client.on("disconnect", lambda *args: sink("disconnected", None))
        for event in INCOMING:
            self.client.on(event, self._handler(event, sink))
        self.client.connect(f"http://{self.address}:{self.port}", transports=["polling"])

    @staticmethod
    def _handler(event, sink):
        def receive(*args):
            sink(event, args[0] if len(args) == 1 else list(args) if args else None)
        return receive

    def send(self, event, payload=None):
        if self.client is None or not self.client.connected:
            raise ConnectionError("Printer session is disconnected")
        self.client.emit(event, payload)

    def upload(self, path, progress, stop):
        upload_stl(self.address, path, progress, stop, self.port)

    def tick(self):
        pass

    def close(self):
        try:
            if self.client is not None and self.client.connected:
                self.client.disconnect()
        finally:
            if self.http is not None:
                self.http.close()
            self.client = self.http = None
