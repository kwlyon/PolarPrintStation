"""Operator-measured capabilities bound to a specific serial and firmware."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from .native_supports import config_digest, support_config
from .protocol import BLANK_READY, NATIVE_PROFILES, SUPPORT_FIRMWARE, SUPPORT_VARIANTS, label, number

DEMO_PROFILES = tuple(NATIVE_PROFILES)
PROFILE_ORDER = ("200 Center", "320 Center", "200 Radius", "320 Radius")
# Older releases validate support_profiles and ignore the second field.
SUPPORT_RECORDS = {False: "support_profiles", True: "everywhere_support_profiles"}
DEFAULT_DIAMETER = 190
DEFAULT_HEIGHT = 140
CONTROL_LABELS = {
    "pause": "Pause", "resume": "Resume", "cold_pause": "Cold pause", "stop": "Stop print",
    "resume_cold_pause": "Resume from cold pause", "resume_filament": "Resume after filament change",
    "filament": "Change filament", "set_temperature": "Set extruder temperature",
    "heater_off": "Turn off heater", "home": "Home and center", "z_up": "Raise Z",
    "wizard": "Calibration wizard", "zcal": "Calibrate Z", "xcal": "Calibrate X",
    "ycal": "Calibrate Y", "offsets": "Read offsets", "reload_offsets": "Reload saved settings (M501)",
    "camera": "Toggle printer camera",
    "console": "Send allowlisted diagnostic G-code", "delete": "Delete a stored STL",
    "estimate_seconds": "Display verified time estimates in seconds",
}
STATION_CONTROL_LABELS = {key: CONTROL_LABELS[key] for key in (
    "pause", "resume", "cold_pause", "stop", "resume_cold_pause", "filament", "resume_filament",
    "estimate_seconds",
)}
LEGACY_GROUPS = {
    "heat": {"set_temperature", "heater_off"},
    "motion": {"home", "z_up"},
    "calibration": {"wizard", "zcal", "xcal", "ycal", "offsets"},
}
VERIFICATION = {
    "idle": "I verified this unit's identity and observed it idle with a clear plate.",
    "dimensions": "I measured the printable diameter and height and confirmed the limits above.",
    "native_print": "I reviewed the selected profiles and verified their native printing under supervision.",
    "support_print": "I reviewed each selected support preset and will supervise its first print.",
    "controls": "I supervised a check of each selected control and confirmed its behavior.",
    "completion": "I observed this completion status after a supervised native print.",
}


@dataclass(frozen=True)
class Commissioning:
    serial: str
    firmware: str
    ready: tuple
    complete: tuple | None
    profiles: tuple
    diameter: float | None
    height: float | None
    max_temperature: float | None
    settings: frozenset
    control_protocol: str = ""
    support_profiles: tuple = ()

    @property
    def approved_profiles(self):
        return self.profiles + tuple(name for name, _ in self.support_profiles)

    def allows(self, control):
        return control in self.settings or any(
            group in self.settings and control in members for group, members in LEGACY_GROUPS.items())

    @classmethod
    def from_record(cls, record):
        def signature(key):
            code, text = record[key]
            if type(code) is not int or not isinstance(text, str):
                raise ValueError(f"Invalid {key} signature")
            normalized = text.strip().casefold()
            if (not normalized and not (key == "ready" and (code, text) == BLANK_READY)
                    or "serial connection" in normalized):
                raise ValueError(f"Invalid {key} signature")
            return code, normalized

        serial, firmware = record["serial"], record["firmware"]
        if not all(isinstance(value, str) and value.strip() for value in (serial, firmware)):
            raise ValueError("Commissioning requires serial and firmware")
        ready = signature("ready")
        complete = signature("complete") if record.get("complete") else None
        if ready[0] in {3, 4, 8, 9, 10}:
            raise ValueError("Ready signature must be an idle controller state")
        if ready == complete and complete:
            raise ValueError("Ready and complete signatures must be distinct")
        profiles = tuple(record.get("profiles", []))
        if any(profile not in NATIVE_PROFILES for profile in profiles):
            raise ValueError("Unknown onboard profile")
        support_profiles = {}
        for everywhere, field in SUPPORT_RECORDS.items():
            presets = record.get(field, {})
            if (not isinstance(presets, dict)
                    or presets and firmware.strip() != SUPPORT_FIRMWARE
                    or any(name not in SUPPORT_VARIANTS or SUPPORT_VARIANTS[name][0] not in profiles
                           or SUPPORT_VARIANTS[name][1] != everywhere
                           or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)
                           for name, digest in presets.items())):
                raise ValueError("Invalid onboard support profile approval")
            support_profiles.update(presets)
        limits = [number(record.get(key)) for key in ("diameter_mm", "height_mm", "max_temperature_c")]
        if any(record.get(key) is not None and (value is None or value <= 0)
               for key, value in zip(("diameter_mm", "height_mm", "max_temperature_c"), limits)):
            raise ValueError("Invalid commissioning limits")
        return cls(serial, firmware.strip(), ready, complete, profiles, *limits,
                   frozenset(record.get("controls", [])), label(record.get("control_protocol")),
                   tuple(sorted(support_profiles.items())))


def read_commissioning(path: Path):
    return _parse_records(_read_records(path))


def _read_records(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def _parse_records(records):
    result = {}
    for record in records:
        entry = Commissioning.from_record(record)
        key = (entry.serial.casefold(), entry.firmware)
        if key in result:
            raise ValueError(f"Duplicate commissioning record for {entry.serial}")
        result[key] = entry
    return result


def write_commissioning(path: Path, record):
    """Merge one serial/firmware record, retaining other units and extra fields."""
    entry = Commissioning.from_record(record)
    records = _read_records(path)
    key = (entry.serial.casefold(), entry.firmware)
    for index, old in enumerate(records):
        if (old["serial"].casefold(), old["firmware"].strip()) == key:
            records[index] = {**old, **record}
            break
    else:
        records.append(record)
    _parse_records(records)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(records, stream, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return entry


def commissioning_identity(view):
    if (view and view.online and view.session is not None and view.serial and view.adapter.supported
            and not view.identity_conflict and view.printer.enabled
            and (not view.printer.serial or view.serial.casefold() == view.printer.serial.casefold())):
        return view.session, view.serial.casefold(), view.firmware
    return None


def idle_signatures(view, saved=None):
    known = {BLANK_READY, (0, "idle"), (0, "ready")}
    if view.simulated:
        known.add((0, "demo ready"))
    if saved:
        known.add(saved.ready)
    return known


def observed_idle(view, saved=None):
    if not commissioning_identity(view) or not view.fresh() or view.print_disabled is True:
        return None
    telemetry = view.telemetry
    signature = telemetry.ready_signature
    known = idle_signatures(view, saved)
    if signature in known and telemetry.state(signature, print_enabled=view.print_disabled is False) == "Ready":
        return telemetry.code, telemetry.progress
    return None


def verified_commissioning(view, identity, available, saved, draft, checked):
    """Validate the wizard's attestations and evidence before anything is written."""
    if identity is None or commissioning_identity(view) != identity:
        raise ValueError("Printer identity or connection changed. Refresh and verify this printer again.")
    ready = observed_idle(view, saved)
    if ready is None or tuple(draft["ready"] or ()) != ready:
        raise ValueError("Wait for the verified idle signature with fresh telemetry, then confirm it again.")
    record = {**draft, "serial": view.serial, "firmware": view.firmware, "ready": list(ready)}
    if view.mac:
        record["mac"] = view.mac
    record["control_protocol"] = view.firmware
    for field in SUPPORT_RECORDS.values():
        record[field] = {}
    for name in record.pop("requested_support_profiles", ()):
        base, everywhere = SUPPORT_VARIANTS.get(name, (None, False))
        stock = available.get(base)
        if (view.firmware != SUPPORT_FIRMWARE or stock is None or name not in available
                or config_digest(available[name]) != config_digest(support_config(stock, everywhere=everywhere))):
            raise ValueError("Retrieve and verify the installed support preset before approving it.")
        record[SUPPORT_RECORDS[everywhere]][name] = config_digest(available[name])
    entry = Commissioning.from_record(record)
    unsupported = {control for control in CONTROL_LABELS if entry.allows(control)} - view.adapter.controls
    if unsupported:
        raise ValueError("Unsupported controls for this firmware: " + ", ".join(sorted(unsupported)))
    if entry.diameter is None or entry.height is None:
        raise ValueError("Confirm a measured printable diameter and height.")
    previously_approved = set(saved.profiles) if saved else set()
    missing = set(entry.profiles) - set(available) - previously_approved
    if missing:
        raise ValueError("Retrieve and review the onboard profiles before approving " + ", ".join(sorted(missing)))
    if not entry.profiles and saved is None:
        raise ValueError("Approve at least one retrieved onboard profile.")
    required = {"idle", "dimensions", "native_print"}
    if entry.support_profiles:
        required.add("support_print")
    if any(entry.allows(control) for control in CONTROL_LABELS):
        required.add("controls")
    if entry.allows("set_temperature") or entry.allows("heater_off"):
        if entry.max_temperature is None:
            raise ValueError("Set the verified temperature ceiling before approving heater controls.")
        required.add("heater_limit")
    if entry.complete and entry.complete != (saved.complete if saved else None):
        if entry.complete[0] < 0 or entry.complete[0] in {0, 1, 3, 4, 8, 9, 10}:
            raise ValueError("Use an observed terminal signature for completion.")
        required.add("completion")
    if required - checked:
        raise ValueError("Complete the supervised verification checklist before saving.")
    record["verification"] = sorted(required)
    return record


def demo_commissioning(serial, firmware):
    return Commissioning(serial, firmware, (0, "demo ready"), (6, "demo complete"),
                         DEMO_PROFILES, 200, 150, 230,
                         frozenset({"heat", "motion", "calibration", "filament", "console", "raw_motion",
                                    "delete", "camera", "pause", "resume", "cold_pause", "stop"}))
