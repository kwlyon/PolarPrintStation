"""Serializes I/O and command gating independently for each configured printer."""

from concurrent.futures import Future
from dataclasses import dataclass, replace
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from time import monotonic

from .commissioning import demo_commissioning, idle_signatures
from .firmware import adapter_for
from .native_supports import config_digest
from .protocol import (ACTIVE, BLANK_READY, PAUSED, QUERIES, SUPPORT_FIRMWARE, SUPPORT_PROFILES, Telemetry, filename, number,
                       parse_identity, parse_mac, stl_name)
from .simulator import SCENARIOS, Simulator
from .transport import NativeTransport

Freshness = 12.0
TemperatureFreshness = 15.0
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
    temperature_at: float = -1e9
    last_requested_target: float | None = None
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
    print_reenabled: bool = False

    @property
    def adapter(self):
        return adapter_for(self.firmware, simulated=self.simulated)

    def fresh(self, now=None):
        return (self.online and self.telemetry is not None
                and (monotonic() if now is None else now) - self.status_at <= Freshness)

    def actual_temperature(self, now=None):
        if self.online and (monotonic() if now is None else now) - self.temperature_at <= TemperatureFreshness:
            return self.latest_temperature
        return None

    @property
    def controller_target(self):
        return self.telemetry.target if self.fresh() else None

    def approves_control(self, control):
        profile = self.commissioning
        return (profile is not None and control in self.adapter.controls and profile.allows(control)
                and (control not in self.adapter.new_approvals or profile.control_protocol == self.firmware))

    def status_refresh_blocker(self):
        if not self.online or not self.serial or self.identity_conflict:
            return "Connect and verify this printer's identity first."
        if not self.adapter.reconnect_status:
            return "This firmware does not use a manual status reconnect."
        if self.fresh():
            return "This printer already has fresh job status."
        if (self.print_disabled is True or self.telemetry and (
                not self.telemetry.active_file_clear
                or (self.telemetry.ready_signature not in idle_signatures(self, self.commissioning)
                    and not self.post_print_clear))):
            return "The last controller status does not establish an idle printer. Use its native interface."
        return ""

    @property
    def state(self):
        if not self.printer.enabled:
            return "Disabled"
        if not self.online:
            return "Disconnected"
        if not self.fresh():
            return "Waiting for status" if self.telemetry is None else "Stale telemetry"
        profile = self.commissioning if self.adapter.supported else None
        if self.firmware and not self.adapter.supported:
            return "Diagnostics only"
        ready = profile.ready if profile and self.print_disabled is not True else None
        state = self.telemetry.state(ready, profile.complete if profile else None,
                                     print_enabled=self.print_disabled is False)
        if state == "Unknown" and self.adapter.supported and self.telemetry.post_print:
            return "Print ended"
        return state

    @property
    def post_print_clear(self):
        return bool(
            self.commissioning and self.adapter.supported and self.telemetry
            and self.telemetry.post_print and self.telemetry.active_file_clear
            and self.print_disabled is False and self.print_reenabled)

    @property
    def start_ready(self):
        state = self.state
        return state == "Ready" or state in {"Print ended", "Completed"} and self.post_print_clear

    @property
    def start_override(self):
        """Bind a Maintenance exception to this connection and observed progress."""
        if (self.session is not None and self.printer.enabled and self.fresh() and self.serial
                and not self.identity_conflict and self.commissioning and self.adapter.supported
                and self.print_disabled is False and self.print_reenabled
                and self.telemetry.active_file_clear and self.telemetry.unrecognized_idle
                and not self.start_ready):
            return self.session, self.telemetry.ready_signature
        return None

    def start_blockers(self, name, config, *, uploading=False, override=None):
        reasons = []
        if not self.printer.enabled:
            reasons.append("Printer is disabled in the registry")
        if not self.online:
            reasons.append("Printer is disconnected")
        elif self.telemetry is None:
            reasons.append("Waiting for status telemetry")
        elif not self.fresh():
            reasons.append("Status telemetry is stale")
        if self.online and self.adapter.reconnect_status and not self.fresh():
            reasons.append("Verify the printer is physically idle and use Refresh printer status in maintenance")

        if self.identity_conflict:
            reasons.append("Printer identity conflicts with the registry")
        elif not self.serial:
            reasons.append("Waiting for printer identity")
        profile = self.commissioning
        if self.firmware and not self.adapter.supported:
            reasons.append(f"Firmware {self.firmware} supports diagnostics only")
        if profile is None:
            reasons.append("Commissioning is required for this printer's serial and firmware")
        elif (config not in profile.approved_profiles
              or config in SUPPORT_PROFILES and self.firmware != SUPPORT_FIRMWARE):
            reasons.append(f"Onboard profile {config!r} is not approved for this printer")

        ready = profile.ready if profile else None
        post_print = self.telemetry and self.telemetry.post_print and self.adapter.supported
        override_allowed = override is not None and override == self.start_override
        if override is not None and not override_allowed:
            reasons.append("The confirmed idle status or connection changed. Check the printer before trying again")
        if self.telemetry:
            if not self.telemetry.active_file_clear:
                if self.telemetry.file:
                    reasons.append(f"Printer reports active file {self.telemetry.file!r}")
                else:
                    reasons.append("Waiting for the printer to report an empty active file")
            if ready and not self.telemetry.matches_ready(ready) and not post_print and not override_allowed:
                actual_code, actual_progress = self.telemetry.ready_signature
                reasons.append(f"Reported status {actual_code}, progress {actual_progress!r} "
                               f"differs from commissioned ready status {ready[0]}, progress {ready[1]!r}")
            state = self.telemetry.state()
            if state in ACTIVE or state in {"Fault", "Controller not ready"}:
                reasons.append(f"Controller reports {state}")

        if self.print_disabled:
            reasons.append("Native firmware has disabled print start")
        elif post_print and not self.print_reenabled:
            reasons.append("Waiting for the printer to re-enable printing after the last job")
        elif (self.telemetry and ready and self.telemetry.matches_ready(ready)
              and self.telemetry.ready_signature == BLANK_READY and self.print_disabled is None):
            reasons.append("Waiting for native firmware to enable print start")

        if self.files_at < 0:
            reasons.append("Waiting for the printer file list")
        elif monotonic() - self.files_at > FileListFreshness:
            reasons.append("Printer file list is stale")
        if uploading and name in self.files:
            reasons.append(f"File {name!r} is already stored on the printer")
        elif not uploading and self.files_at >= 0 and name not in self.files:
            reasons.append(f"File {name!r} is missing from the printer file list")
        if not reasons and not (self.start_ready or override_allowed):
            reasons.append("The controller has not reached its commissioned ready state")
        return reasons


def validate_action(snapshot, action, payload=None, maintenance=False, *, override=None):
    """Return the ordered wire commands after applying the station's authorization gates."""
    adapter = snapshot.adapter
    if action == "start":
        if override is not None and not maintenance:
            raise RuntimeError("Print Anyway requires Maintenance mode")
        name, config = payload
        reasons = snapshot.start_blockers(name, config, override=override)
        if reasons:
            raise RuntimeError(". ".join(reasons))
        return adapter.start(snapshot.printer.address, name, config)
    if not adapter.supported:
        raise RuntimeError("This firmware supports read-only diagnostics only")
    if not snapshot.fresh() or snapshot.identity_conflict or not snapshot.serial:
        raise RuntimeError("Use a connected printer with fresh status and a matching identity")
    state = snapshot.state
    profile = snapshot.commissioning
    if action in {"stop", "pause", "resume", "cold_pause"}:
        states = {"stop": ACTIVE, "pause": {"Printing"}, "resume": PAUSED, "cold_pause": {"Printing"}}
        approval, event = adapter.job(action, state)
        if state not in states[action] or not snapshot.approves_control(approval):
            raise RuntimeError("This print control is unavailable for the reported state or printer")
        return ((event, None),)
    if not maintenance or not profile:
        raise RuntimeError("This operation requires maintenance mode and a commissioned printer")
    if action in {"heat", "heater_off"}:
        target = number(payload) if action == "heat" else 0.0
        control = "set_temperature" if action == "heat" else "heater_off"
        if (not snapshot.approves_control(control) or profile.max_temperature is None or target is None
                or not 0 <= target <= profile.max_temperature
                or (target > 0 and state != "Ready")):
            raise ValueError("Temperature is outside approved limits or the controller is busy")
        return adapter.heater(target, off=action == "heater_off")
    if action == "filament":
        if state != "Printing" or not snapshot.approves_control(action):
            raise RuntimeError("This print control is unavailable for the reported state or printer")
        _, event = adapter.job(action, state)
        return ((event, None),)
    if action == "camera" and snapshot.approves_control(action):
        return adapter.service(action, None)
    if state != "Ready":
        raise RuntimeError("Maintenance operation requires a ready, idle printer")
    if action not in adapter.service_controls or not snapshot.approves_control(action):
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
    return adapter.service(action, payload)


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
            self.events.put_nowait((generation, event, data, monotonic()))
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
                self._process_events(generation)
                self._sync_commissioning()
                try:
                    future, action, payload, maintenance = self.commands.get(timeout=0.08)
                except Empty:
                    continue
                if future.set_running_or_notify_cancel():
                    try:
                        future.set_result(self._command(action, payload, maintenance, generation=generation))
                    except Exception as error:
                        future.set_exception(error)
        finally:
            self._close()
            while not self.commands.empty():
                future, *_ = self.commands.get_nowait()
                future.cancel()

    def _process_events(self, generation):
        for _ in range(96):
            try:
                token, event, data, received_at = self.events.get_nowait()
            except Empty:
                break
            if token == generation:
                try:
                    self._event(event, data, received_at)
                except Exception as error:
                    self._note(f"{event}: {error}")

    def _temperature_fields(self, value, at, target):
        if value is None:
            return {}
        return {"latest_temperature": value, "temperature_at": at,
                "history": (*self.snapshot.history[-299:], (at, value, target))}

    def _event(self, event, data, received_at=None):
        current = self.snapshot
        now = monotonic() if received_at is None else received_at
        if event == "connected":
            self._update(online=True, status_at=-1e9, telemetry=None, files=(), files_at=-1e9,
                         serial="", firmware="", commissioning=None, print_disabled=None,
                         print_reenabled=False,
                         camera_on=None, latest_temperature=None, temperature_at=-1e9,
                         last_requested_target=None, mac="", session=object())
            for query in QUERIES:
                self.transport.send(query)
            self.refresh_at = monotonic() + 25
        elif event == "disconnected":
            self.reconnect_at = monotonic() + ConnectionRetry
            self._update(online=False, status_at=-1e9, temperature_at=-1e9, print_disabled=None,
                         print_reenabled=False, session=None)
            if data:
                self._note(data)
        elif not current.online:
            return
        elif event == "getVersion":
            identity = parse_identity(data)
            if identity is None:
                self._note("Malformed version response")
                self._update(serial="", firmware="", commissioning=None, telemetry=None, status_at=-1e9,
                             print_disabled=None, print_reenabled=False,
                             latest_temperature=None, temperature_at=-1e9)
                return
            serial, firmware = identity
            adapter = adapter_for(firmware, simulated=current.simulated)
            conflict = ((current.printer.serial and current.printer.serial.casefold() != serial.casefold())
                        or self.conflict(current.printer.id, serial))
            profile = self._commissioning_for(serial, firmware) if not conflict else None
            changes = {}
            if current.serial and (current.serial.casefold(), current.firmware) != (serial.casefold(), firmware):
                changes = dict(telemetry=None, status_at=-1e9, files=(), files_at=-1e9, print_disabled=None,
                               print_reenabled=False,
                               latest_temperature=None, temperature_at=-1e9, last_requested_target=None)
            elif not current.firmware and current.telemetry:
                status = adapter.status(current.telemetry.raw)
                changes["telemetry"] = status
                if status and current.status_at > current.temperature_at:
                    changes.update(self._temperature_fields(status.current, current.status_at, status.target))
            self._update(serial=serial, firmware=firmware, identity_conflict=bool(conflict),
                         commissioning=profile, **changes)
            if adapter.camera_toggle and not current.firmware and self.transport is not None:
                self.transport.send("checkCamera")
        elif event == "getMAC":
            self._update(mac=parse_mac(data))
        elif event == "getStlFiles":
            files = current.adapter.files(data)
            if files is not None:
                self._update(files=files, files_revision=current.files_revision + 1, files_at=now)
        elif event == "statusUpdate":
            telemetry = current.adapter.status(data)
            if telemetry is None:
                self._update(status_at=-1e9)
                if not current.messages or current.messages[-1] != "Malformed statusUpdate":
                    self._note("Malformed statusUpdate")
                return
            measured = self._temperature_fields(telemetry.current, now, telemetry.target) if current.firmware else {}
            if telemetry.state() in ACTIVE:
                measured["print_reenabled"] = False
            self._update(telemetry=telemetry, status_at=now, **measured)
        elif event == "temperature":
            measured = self._temperature_fields(number(data), now, current.controller_target)
            if measured:
                self._update(**measured)
        elif event in {"camOn", "camOff"}:
            if current.adapter.camera_toggle:
                self._update(camera_on=event == "camOn")
        elif event in {"disablePrintFileUI", "enablePrintFileUI"}:
            disabled = event == "disablePrintFileUI"
            self._update(print_disabled=disabled, print_reenabled=not disabled)
        else:
            self._note(f"{event}: {data}")

    def _commissioning_for(self, serial, firmware):
        if not adapter_for(firmware, simulated=self.snapshot.simulated).supported:
            return None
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

    def _command(self, action, payload, maintenance, *, generation=None):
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
        if action == "refresh_status":
            if not maintenance or payload is not self.snapshot.session:
                raise RuntimeError("Confirm an idle printer in maintenance before reconnecting.")
            reason = self.snapshot.status_refresh_blocker()
            if reason:
                raise RuntimeError(reason)
            self._event("disconnected", None)
            self.reconnect_at = 0
            return
        self._sync_commissioning()
        override = None
        if action in {"force_start", "force_upload"}:
            if not maintenance:
                raise RuntimeError("Print Anyway requires Maintenance mode")
            payload, override = payload
            if override is None or override != self.snapshot.start_override:
                raise RuntimeError("The confirmed idle status or connection changed. Check the printer before trying again.")
            action = action.removeprefix("force_")
        if action == "upload":
            if not self.snapshot.serial or self.snapshot.identity_conflict or self.conflict(
                    self.snapshot.printer.id, self.snapshot.serial):
                raise RuntimeError("Printer identity must be established before modifying stored files")
            if override is None and not self.snapshot.start_ready:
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
        commands = validate_action(self.snapshot, action, payload, maintenance, override=override)
        if action == "start":
            name = payload[1]
            if name in SUPPORT_PROFILES:
                expected = dict(self.snapshot.commissioning.support_profiles)[name]
                identity = self.snapshot.session, self.snapshot.serial, self.snapshot.firmware
                if config_digest(self.transport.read_onboard_config(name)) != expected:
                    raise RuntimeError("The support preset has changed. Retrieve and approve it again.")
                if generation is not None:
                    self._process_events(generation)
                self._sync_commissioning()
                approved = self.snapshot.commissioning
                current = self.snapshot.session, self.snapshot.serial, self.snapshot.firmware
                if (self.stop.is_set() or current != identity or not approved
                        or dict(approved.support_profiles).get(name) != expected):
                    raise RuntimeError("Printer connection or support approval changed before start")
                commands = validate_action(self.snapshot, action, payload, maintenance, override=override)
            self._update(print_reenabled=False)
        for index, (event, wire_payload) in enumerate(commands):
            try:
                self.transport.send(event, wire_payload)
            except Exception as error:
                if index:
                    raise RuntimeError("Service sequence interrupted. Inspect the physical printer before retrying.") from error
                raise
            if index == 0 and action in {"heat", "heater_off"}:
                self._update(last_requested_target=number(payload) if action == "heat" else 0.0)
        if action == "delete":
            self.transport.send("getStlFiles")
