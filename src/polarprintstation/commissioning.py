"""Operator-measured capabilities bound to a specific serial and firmware."""

from dataclasses import dataclass
import json
from pathlib import Path

from .protocol import BLANK_READY, NATIVE_PROFILES, number

DEMO_PROFILES = tuple(NATIVE_PROFILES)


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
        limits = [number(record.get(key)) for key in ("diameter_mm", "height_mm", "max_temperature_c")]
        if any(record.get(key) is not None and (value is None or value <= 0)
               for key, value in zip(("diameter_mm", "height_mm", "max_temperature_c"), limits)):
            raise ValueError("Invalid commissioning limits")
        return cls(serial, firmware, ready, complete, profiles, *limits, frozenset(record.get("controls", [])))


def read_commissioning(path: Path):
    if not path.is_file():
        return {}
    records = json.loads(path.read_text(encoding="utf-8"))
    result = {}
    for record in records:
        entry = Commissioning.from_record(record)
        key = (entry.serial.casefold(), entry.firmware)
        if key in result:
            raise ValueError(f"Duplicate commissioning record for {entry.serial}")
        result[key] = entry
    return result


def demo_commissioning(serial, firmware):
    return Commissioning(serial, firmware, (0, "demo ready"), (6, "demo complete"),
                         DEMO_PROFILES, 200, 150, 230,
                         frozenset({"heat", "motion", "calibration", "filament", "console", "raw_motion",
                                    "delete", "camera", "pause", "resume", "cold_pause", "stop"}))
