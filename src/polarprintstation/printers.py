"""Serializes I/O and command gating independently for each configured printer."""

from concurrent.futures import Future
from dataclasses import dataclass, replace
from pathlib import Path
from queue import Empty, Queue
import re
from threading import Event, Thread
from time import monotonic

from .commissioning import demo_commissioning
from .protocol import (ACTIVE, BLANK_READY, PAUSED, QUERIES, Telemetry, filename, native_job, number,
                       parse_files, parse_identity, stl_name)
from .simulator import SCENARIOS, Simulator
from .transport import NativeTransport

Freshness = 12.0
FileListFreshness = 35.0
ConnectionRetry = 3.0


@dataclass(frozen=True)
class Printer:
    id: str
    name: str
    address: str
    serial: str = ""
    profile: str = ""
    enabled: bool = True
    camera: bool = True


@dataclass(frozen=True)
class Snapshot:
    printer: Printer
    online: bool = False
    serial: str = ""
    firmware: str = ""
    telemetry: Telemetry | None = None
    status_at: float = -1e9
    camera_on: bool | None = None
    latest_temperature: float | None = None
    files: tuple = ()
    files_revision: int = 0
    files_at: float = -1e9
    messages: tuple = ()
    history: tuple = ()
    commissioning: object = None
    identity_conflict: bool = False
    print_disabled: bool | None = None
    simulated: bool = False
    scenario: str = "Normal"
    mac: str = ""
    session: object = None

    def fresh(self, now=None):
        return (self.online and self.telemetry is not None
                and (monotonic() if now is None else now) - self.status_at <= Freshness)

    @property
    def state(self):
        if not self.printer.enabled:
            return "Disabled"
        if not self.online:
            return "Disconnected"
        if not self.fresh():
            return "Waiting for status" if self.telemetry is None else "Stale telemetry"
        profile = self.commissioning
        return self.telemetry.state(profile.ready if profile else None,
                                    profile.complete if profile else None,
                                    print_enabled=self.print_disabled is False)

    def start_blockers(self, name, config, *, uploading=False):
        reasons = []
        if not self.printer.enabled:
            reasons.append("Printer is disabled in the registry")
        if not self.online:
            reasons.append("Printer is disconnected")
        elif self.telemetry is None:
            reasons.append("Waiting for status telemetry")
        elif not self.fresh():
            reasons.append("Status telemetry is stale")

        if self.identity_conflict:
            reasons.append("Printer identity conflicts with the registry")
        elif not self.serial:
            reasons.append("Waiting for printer identity")
        profile = self.commissioning
        if profile is None:
            reasons.append("Commissioning is required for this printer's serial and firmware")
        elif config not in profile.profiles:
            reasons.append(f"Onboard profile {config!r} is not approved for this printer")

        ready = profile.ready if profile else None
        if self.telemetry:
            if not self.telemetry.idle_file_clear(ready):
                if self.telemetry.file:
                    reasons.append(f"Printer reports active file {self.telemetry.file!r}")
                else:
                    reasons.append("Waiting for the printer to report an empty active file")
            if ready and self.telemetry.ready_signature != ready:
                actual_code, actual_progress = self.telemetry.ready_signature
                reasons.append(f"Reported status {actual_code}, progress {actual_progress!r} "
                               f"differs from commissioned ready status {ready[0]}, progress {ready[1]!r}")
            state = self.telemetry.state()
            if state in ACTIVE or state in {"Fault", "Controller not ready"}:
                reasons.append(f"Controller reports {state}")

        if self.print_disabled:
            reasons.append("Native firmware has disabled print start")
        elif ready == BLANK_READY and self.print_disabled is None:
            reasons.append("Waiting for native firmware to enable print start")

        if self.files_at < 0:
            reasons.append("Waiting for the printer file list")
        elif monotonic() - self.files_at > FileListFreshness:
            reasons.append("Printer file list is stale")
        if uploading and name in self.files:
            reasons.append(f"File {name!r} is already stored on the printer")
        elif not uploading and self.files_at >= 0 and name not in self.files:
            reasons.append(f"File {name!r} is missing from the printer file list")
        if not reasons and self.state != "Ready":
            reasons.append("The controller has not reached its commissioned ready state")
        return reasons


def validate_action(snapshot, action, payload=None, maintenance=False):
    """Return the source-derived event/payload pair or reject the request."""
    if action == "start":
        name, config = payload
        reasons = snapshot.start_blockers(name, config)
        if reasons:
            raise RuntimeError(". ".join(reasons))
        return "printFile", native_job("http://" + snapshot.printer.address, name, config)
    if not snapshot.fresh() or snapshot.identity_conflict or not snapshot.serial:
        raise RuntimeError("Use a connected printer with fresh status and a matching identity")
    state = snapshot.state
    profile = snapshot.commissioning
    if action in {"stop", "pause", "resume", "cold_pause"}:
        states = {"stop": ACTIVE, "pause": {"Printing"}, "resume": PAUSED, "cold_pause": {"Printing"}}
        events = {"stop": "killJob", "pause": "pauseJob", "resume": "resumeJob", "cold_pause": "coldPause"}
        if state not in states[action] or not profile or action not in profile.settings:
            raise RuntimeError("This print control is unavailable for the reported state or printer")
        return events[action], None
    if not maintenance or not profile:
        raise RuntimeError("This operation requires maintenance mode and a commissioned printer")
    if action in {"heat", "heater_off"}:
        target = number(payload) if action == "heat" else 0.0
        control = "set_temperature" if action == "heat" else "heater_off"
        if (not profile.allows(control) or profile.max_temperature is None or target is None
                or not 0 <= target <= profile.max_temperature
                or (target > 0 and state != "Ready")):
            raise ValueError("Temperature is outside approved limits or the controller is busy")
        return "setTemperature", f"{target:g}"
    if action == "filament" and state == "Printing" and action in profile.settings:
        return "changeFilament", None
    if action == "camera" and action in profile.settings:
        return "toggleCamera", None
    if state != "Ready":
        raise RuntimeError("Maintenance operation requires a ready, idle printer")
    events = {
        "home": "homeAndCenter", "z_up": "zAxisUp", "wizard": "calibrationWizzard",
        "zcal": "zcal", "xcal": "xcal", "ycal": "ycal", "offsets": "calAdjust",
        "delete": "deleteFile", "console": "gCode",
    }
    if action not in events or not profile.allows(action):
        raise RuntimeError("This operation has not been enabled for this printer")
    if action == "delete":
        payload = filename(payload)
        if payload not in snapshot.files:
            raise ValueError("File must appear in the current printer file list")
    if action == "console":
        if not isinstance(payload, str) or not 1 <= len(payload) <= 80:
            raise ValueError("Enter one G-code command")
        payload = payload.strip().upper()
        if payload not in {"M105", "M114", "M115", "M119", "M503"}:
            raise ValueError("The console accepts diagnostic commands. Use the commissioned maintenance controls for movement or heat.")
    return events[action], payload


class PrinterWorker:
    def __init__(self, printer, transport_factory, publish, profiles=None, conflict=None, demo=False,
                 demo_default=True):
        self.transport_factory = transport_factory
        self.publish = publish
        self.profiles = profiles if profiles is not None else {}
        self.demo_default = demo_default
        self.conflict = conflict or (lambda printer_id, serial: False)
        self.stop = Event()
        self.commands = Queue(maxsize=32)
        self.events = Queue(maxsize=512)
        self.snapshot = Snapshot(printer, simulated=demo)
        self.thread = Thread(target=self._run, name="Printer-" + printer.name, daemon=True)
        self.transport = None
        self.reconnect_at = 0.0
        self.refresh_at = 0.0

    def start(self):
        self.thread.start()

    def submit(self, action, payload=None, maintenance=False):
        future = Future()
        if self.stop.is_set():
            future.set_exception(RuntimeError("Printer worker is stopping"))
            return future
        try:
            self.commands.put_nowait((future, action, payload, maintenance))
        except Exception as error:
            future.set_exception(error)
        return future

    def _update(self, **changes):
        self.snapshot = replace(self.snapshot, **changes)
        self.publish(self.snapshot)

    def _note(self, message):
        self._update(messages=(*self.snapshot.messages[-59:], str(message)[:500]))

    def _receive(self, generation, event, data):
        try:
            self.events.put_nowait((generation, event, data))
        except Exception:
            # Socket callbacks cannot block. Staleness prevents use after a sustained loss.
            pass

    def _close(self):
        if self.transport is not None:
            try:
                self.transport.close()
            except Exception as error:
                self._note(error)

    def _run(self):
        generation = 0
        self.publish(self.snapshot)
        try:
            while not self.stop.is_set():
                now = monotonic()
                if self.snapshot.printer.enabled and not self.snapshot.online and now >= self.reconnect_at:
                    self.reconnect_at = now + ConnectionRetry
                    self._close()
                    if self.transport is None or not self.snapshot.simulated:
                        self.transport = self.transport_factory()
                    generation += 1
                    try:
                        self.transport.connect(lambda event, data, token=generation: self._receive(token, event, data))
                    except Exception as error:
                        self._note(f"Connection failed: {error}")
                if self.snapshot.online and self.transport:
                    try:
                        self.transport.tick()
                        if now >= self.refresh_at:
                            self.transport.send("getStlFiles")
                            self.refresh_at = now + 25
                    except Exception as error:
                        self._receive(generation, "disconnected", str(error))
                for _ in range(96):
                    try:
                        token, event, data = self.events.get_nowait()
                    except Empty:
                        break
                    if token == generation:
                        try:
                            self._event(event, data)
                        except Exception as error:
                            self._note(f"{event}: {error}")
                self._sync_commissioning()
                try:
                    future, action, payload, maintenance = self.commands.get(timeout=0.08)
                except Empty:
                    continue
                if future.set_running_or_notify_cancel():
                    try:
                        future.set_result(self._command(action, payload, maintenance))
                    except Exception as error:
                        future.set_exception(error)
        finally:
            self._close()
            while not self.commands.empty():
                future, *_ = self.commands.get_nowait()
                future.cancel()

    def _event(self, event, data):
        current = self.snapshot
        if event == "connected":
            self._update(online=True, status_at=-1e9, telemetry=None, files=(), files_at=-1e9,
                         serial="", firmware="", commissioning=None, print_disabled=None,
                         camera_on=None, latest_temperature=None, mac="", session=object())
            for query in QUERIES:
                self.transport.send(query)
            self.refresh_at = monotonic() + 25
        elif event == "disconnected":
            self.reconnect_at = monotonic() + ConnectionRetry
            self._update(online=False, status_at=-1e9, print_disabled=None, session=None)
            if data:
                self._note(data)
        elif not current.online:
            return
        elif event == "getVersion":
            identity = parse_identity(data)
            if identity is None:
                self._note("Malformed version response")
                self._update(serial="", firmware="", commissioning=None)
                return
            serial, firmware = identity
            conflict = ((current.printer.serial and current.printer.serial.casefold() != serial.casefold())
                        or self.conflict(current.printer.id, serial))
            profile = self._commissioning_for(serial, firmware) if not conflict else None
            self._update(serial=serial, firmware=firmware, identity_conflict=bool(conflict),
                         commissioning=profile)
        elif event == "getMAC":
            address = data.strip().replace("-", ":").lower() if isinstance(data, str) else ""
            self._update(mac=address if re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", address) else "")
        elif event == "getStlFiles":
            files = parse_files(data)
            if files is not None:
                self._update(files=files, files_revision=current.files_revision + 1, files_at=monotonic())
        elif event == "statusUpdate":
            telemetry = Telemetry.parse(data)
            if telemetry is None:
                self._update(status_at=-1e9)
                if not current.messages or current.messages[-1] != "Malformed statusUpdate":
                    self._note("Malformed statusUpdate")
                return
            now = monotonic()
            history = current.history
            if telemetry.current is not None:
                history = (*history[-299:], (now, telemetry.current, telemetry.target))
            self._update(telemetry=telemetry, status_at=now, history=history)
        elif event == "temperature":
            self._update(latest_temperature=number(data))
        elif event in {"camOn", "camOff"}:
            self._update(camera_on=event == "camOn")
        elif event in {"disablePrintFileUI", "enablePrintFileUI"}:
            self._update(print_disabled=event == "disablePrintFileUI")
        else:
            self._note(f"{event}: {data}")

    def _commissioning_for(self, serial, firmware):
        entry = self.profiles.get((serial.casefold(), firmware))
        if entry is None and self.snapshot.simulated and self.demo_default:
            return demo_commissioning(serial, firmware)
        return entry

    def _sync_commissioning(self):
        view = self.snapshot
        if view.online and view.serial and view.firmware and not view.identity_conflict:
            profile = self._commissioning_for(view.serial, view.firmware)
            if profile != view.commissioning:
                self._update(commissioning=profile)

    def _command(self, action, payload, maintenance):
        if self.stop.is_set():
            raise RuntimeError("Printer worker is stopping")
        if self.snapshot.simulated and action == "scenario" and payload in SCENARIOS:
            self.transport.set_scenario(payload)
            self._update(scenario=payload)
            return
        if self.snapshot.simulated and action == "demo_clear":
            if self.snapshot.state == "Completed":
                self.transport.clear_plate()
            return
        if not self.snapshot.online:
            raise ConnectionError("Printer session is disconnected")
        if action == "refresh":
            self.transport.send("getStlFiles")
            return
        if action == "identify":
            self.transport.send("getVersion")
            self.transport.send("getMAC")
            return
        self._sync_commissioning()
        if action == "upload":
            if not self.snapshot.serial or self.snapshot.identity_conflict or self.conflict(
                    self.snapshot.printer.id, self.snapshot.serial):
                raise RuntimeError("Printer identity must be established before modifying stored files")
            if self.snapshot.state != "Ready" or self.snapshot.print_disabled:
                raise RuntimeError("Printer must be ready before uploading an STL")
            path, progress = payload
            name = stl_name(Path(path).name)
            if monotonic() - self.snapshot.files_at > FileListFreshness:
                self.transport.send("getStlFiles")
                raise RuntimeError("Wait for a fresh file list before uploading")
            if name in self.snapshot.files:
                raise ValueError("A file with that name is already stored on this printer")
            self.transport.upload(path, progress, self.stop)
            self.transport.send("getStlFiles")
            return
        if self.snapshot.serial and self.conflict(self.snapshot.printer.id, self.snapshot.serial):
            raise RuntimeError("Printer identity is already registered to another address")
        event, wire_payload = validate_action(self.snapshot, action, payload, maintenance)
        self.transport.send(event, wire_payload)
        if action == "delete":
            self.transport.send("getStlFiles")
