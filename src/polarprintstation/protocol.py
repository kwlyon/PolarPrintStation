"""Native event shapes and defensive decoding of legacy telemetry."""

from dataclasses import dataclass
from math import isfinite
from pathlib import PurePosixPath
import re
from urllib.parse import quote

NATIVE_PROFILES = {
    "320 Radius": "320radius.cfg", "200 Radius": "200radius.cfg",
    "320 Center": "320center.cfg", "200 Center": "200center.cfg",
}
SUPPORT_FIRMWARE = "17.10.11"
SUPPORT_MODES = {"None": "", "Build Plate Only": " + supports", "Everywhere": " + supports everywhere"}
SUPPORT_VARIANTS = {name + suffix: (name, mode == "Everywhere")
                    for name in NATIVE_PROFILES for mode, suffix in SUPPORT_MODES.items() if suffix}
SUPPORT_PROFILES = {variant: NATIVE_PROFILES[base].removesuffix(".cfg")
                    + ("-pps-everywhere.cfg" if everywhere else "-pps-support.cfg")
                    for variant, (base, everywhere) in SUPPORT_VARIANTS.items()}
ONBOARD_PROFILES = {**NATIVE_PROFILES, **SUPPORT_PROFILES}
QUERIES = ("getVersion", "getStlFiles", "getNetworkStatus", "getMAC")
INCOMING = (
    *QUERIES, "checkCamera", "statusUpdate", "temperature", "cmdResponse", "genericMessage",
    "camOn", "camOff", "calibration", "calDone", "calAdjust",
    "disablePrintFileUI", "enablePrintFileUI",
)
ACTIVE = frozenset({"Heating", "Slicing", "Printing", "Paused", "Cold paused", "Filament change"})
PAUSED = frozenset({"Paused", "Cold paused", "Filament change"})
BLANK_READY = (0, "")
IDLE_VARIANTS = frozenset({BLANK_READY, (0, "idle")})


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        result = float(value)
    except (ValueError, OverflowError):
        return None
    return result if isfinite(result) else None


def label(value):
    return value.strip()[:500] if isinstance(value, str) else ""


def filename(value):
    """Validate a basename; never trust paths provided by a printer."""
    if (not isinstance(value, str) or not 1 <= len(value) <= 180
            or not value.strip() or value in {".", ".."}
            or any(char in value for char in '/\\:"<>|?*')
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError("Invalid printer filename")
    return value


def stl_name(value):
    name = filename(value)
    if PurePosixPath(name).suffix.lower() != ".stl":
        raise ValueError("Native printing accepts STL files only")
    return name


def parse_files(data, *, relative_names=False):
    if not isinstance(data, list):
        return None
    names = []
    for item in data[:5000]:
        if isinstance(item, dict):
            try:
                name = item.get("name")
                if relative_names:
                    if name is None or name == "":
                        name = item.get("path")
                    if isinstance(name, str):
                        for prefix in ("public/files/stl/", "files/stl/"):
                            if name.startswith(prefix):
                                name = name[len(prefix):]
                                break
                names.append(filename(name))
            except ValueError:
                continue
    return tuple(dict.fromkeys(names))


def parse_identity(data):
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return None
    serial = label(data[0].get("serialNumber"))
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", serial):
        return None
    firmware = label(data[0].get("currentVersion"))
    return serial, firmware


def parse_mac(data):
    if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
        return _mac_address(data[0].get("wlan0MAC")) or _mac_address(data[0].get("eth0MAC"))
    return _mac_address(data)


def _mac_address(data):
    address = data.strip().replace("-", ":").lower() if isinstance(data, str) else ""
    return address if re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", address) else ""


def _model_name(value):
    if value is None or value == "":
        return ""
    if (not isinstance(value, str) or not value.strip() or value.endswith("/")
            or any(part in {".", ".."} for part in value.split("/"))
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        return None
    try:
        return filename(value.rsplit("/", 1)[-1])
    except ValueError:
        return None


def _active_model(data):
    # None means unknown. An empty string means this frame explicitly cleared the model.
    names = {_model_name(data[key]) for key in ("file", "stl") if key in data}
    return names.pop() if len(names) == 1 else None


@dataclass(frozen=True)
class Telemetry:
    code: int | None
    progress: str
    detail: str
    file: str | None
    current: float | None
    target: float | None
    elapsed: float | None
    estimate: float | None
    filament: float | None
    fraction: float | None
    raw: dict
    bed: float | None = None

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict):
            return None
        code = number(data.get("status"))
        code = int(code) if code is not None and code.is_integer() else None
        if code is None:
            return None
        read = number(data.get("bytesRead"))
        size = number(data.get("fileSize"))
        fraction = min(read / size, 1.0) if read is not None and read >= 0 and size and size > 0 else None
        return cls(code, label(data.get("progress")), label(data.get("progressDetail")),
                   _active_model(data), number(data.get("temperature")),
                   number(data.get("targetTemperature")), number(data.get("printSeconds")),
                   number(data.get("estimatedTime")), number(data.get("filamentUsed")), fraction,
                   {key: value for key, value in data.items() if key != "securityCode"},
                   number(data.get("temperature_bed")))

    @property
    def ready_signature(self):
        # The parser also normalizes missing and malformed progress to an empty label.
        progress = self.progress.casefold()
        if not progress and self.raw.get("progress") != "":
            progress = None
        return self.code, progress

    @property
    def active_file_clear(self):
        return self.file == ""

    def matches_ready(self, commissioned):
        actual = self.ready_signature
        return actual == commissioned or (actual in IDLE_VARIANTS and commissioned in IDLE_VARIANTS)

    @property
    def unrecognized_idle(self):
        return (self.code == 0 and bool(self.ready_signature[1]) and self.state() == "Unknown"
                and not re.search(r"\b(printing|heating|slicing|paus\w*|filament change|stepping|busy|"
                                  r"updat\w*|start\w*|prepar\w*|hom\w*|calibrat\w*|stopp\w*|"
                                  r"error\w*|fault\w*|fail\w*|emergency|serial connection)\b",
                                  f"{self.progress} {self.detail}", re.IGNORECASE))

    @property
    def post_print(self):
        if self.code != 6 or self.ready_signature[1] is None:
            return False
        text = self.progress.casefold()
        if self.state() in ACTIVE | {"Fault", "Controller not ready"}:
            return False
        in_progress = re.search(r"\b(printing|heating|slicing|paus(?:ed|ing)|busy|updating)\b", text)
        ended = re.search(r"\b(completed?|finished|cancell?ed|stopped)\b", text)
        return not in_progress or bool(ended)

    def state(self, ready=None, complete=None, *, print_enabled=False):
        text = self.progress.casefold()
        if "serial connection" in text:
            return "Controller not ready"
        if re.search(r"\b(error|failed|fault|faulted)\b", text):
            return "Fault"
        associated = {3: "Printing", 4: "Paused", 9: "Cold paused", 10: "Filament change"}
        if complete and self.code not in associated and self.ready_signature == complete:
            return "Completed"
        if "heating" in text and self.file:
            return "Heating"
        if "slicing" in text and self.file:
            return "Slicing"
        if self.code in associated:
            return associated[self.code]
        if (ready and self.matches_ready(ready) and self.active_file_clear
                and (self.ready_signature != BLANK_READY or print_enabled)):
            return "Ready"
        return "Unknown"


def native_job(origin, name, profile):
    if profile not in ONBOARD_PROFILES:
        raise ValueError("Select a recognized onboard profile")
    name = stl_name(name)
    return {
        "job_id": "123",
        "config_file": "http://127.0.0.1/files/config/" + ONBOARD_PROFILES[profile],
        "stl_file": origin + "/files/stl/" + quote(name, safe=""),
        "file_name": name,
        "isLocal": 1,
    }
