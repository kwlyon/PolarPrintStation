"""Wire behavior of the two captured original Polar3D browser clients."""

from dataclasses import replace

from .protocol import SUPPORT_PROFILES, Telemetry, native_job, parse_files


JOB_EVENTS = {
    "stop": "killJob", "pause": "pauseJob", "resume": "resumeJob",
    "cold_pause": "coldPause", "filament": "changeFilament",
}
COMMON_SERVICE = {"delete": "deleteFile", "console": "gCode"}
MODERN_SERVICE = {
    **COMMON_SERVICE, "home": "homeAndCenter", "z_up": "zAxisUp",
    "wizard": "calibrationWizzard", "zcal": "zcal", "xcal": "xcal", "ycal": "ycal",
    "offsets": "calAdjust", "camera": "toggleCamera",
}
LEGACY_SERVICE = {
    "home": ("G28", "G28", "G0 X0 Z0 F300"),
    "z_up": ("G91", "G0 Z10 F300", "G90"),
    "reload_offsets": ("M501",),
}
LEGACY_RESUME = {
    "Cold paused": ("resume_cold_pause", "resumeColdPause"),
    "Filament change": ("resume_filament", "resumeChangeFilament"),
}


class DiagnosticAdapter:
    supported = False
    camera = False
    camera_toggle = False
    camera_snapshot = False
    reconnect_status = False
    controls = frozenset()
    new_approvals = frozenset()
    service_controls = frozenset()

    def status(self, data):
        return Telemetry.parse(data)

    def files(self, data):
        return parse_files(data, relative_names=True)


class ModernAdapter(DiagnosticAdapter):
    supported = True
    camera = True
    camera_toggle = True
    service_controls = frozenset(MODERN_SERVICE)
    controls = frozenset((*JOB_EVENTS, *service_controls, "set_temperature", "heater_off", "estimate_seconds"))

    def files(self, data):
        return parse_files(data)

    def start(self, address, name, profile):
        return (("printFile", native_job("http://" + address, name, profile)),)

    def job(self, action, state):
        """Return the individual approval required and its event."""
        return action, JOB_EVENTS[action]

    def heater(self, target, *, off):
        return (("setTemperature", f"{target:g}"),)

    def service(self, action, payload):
        return ((MODERN_SERVICE[action], payload),)


class LegacyAdapter(ModernAdapter):
    camera_toggle = False
    camera_snapshot = True
    reconnect_status = True
    new_approvals = frozenset((*LEGACY_SERVICE, "set_temperature", "heater_off",
                               "resume_cold_pause", "resume_filament"))
    service_controls = frozenset((*COMMON_SERVICE, *LEGACY_SERVICE))
    controls = frozenset((*JOB_EVENTS, *service_controls, *new_approvals, "estimate_seconds"))

    def status(self, data):
        status = super().status(data)
        if status and status.current == 0 and status.code == 0:
            return replace(status, current=None)
        return status

    def files(self, data):
        return parse_files(data, relative_names=True)

    def start(self, address, name, profile):
        if profile in SUPPORT_PROFILES:
            raise ValueError("Support presets are unverified on this firmware")
        return super().start(address, name, profile)

    def job(self, action, state):
        if action == "resume" and state in LEGACY_RESUME:
            return LEGACY_RESUME[state]
        return super().job(action, state)

    def heater(self, target, *, off):
        if off:
            return (("gCode", "M104 S0\nM107"),)
        fan = "M106 S255" if target >= 50 else "M107"
        return (("gCode", f"M104 S{target:g}"), ("gCode", fan))

    def service(self, action, payload):
        if action in COMMON_SERVICE:
            return ((COMMON_SERVICE[action], payload),)
        return tuple(("gCode", line) for line in LEGACY_SERVICE[action])


DIAGNOSTIC = DiagnosticAdapter()
MODERN = ModernAdapter()
LEGACY = LegacyAdapter()


def adapter_for(version, *, simulated=False):
    version = version.strip()
    if version == "1.4.01":
        return LEGACY
    if version == "17.10.11" or (simulated and version == "demo-1"):
        return MODERN
    return DIAGNOSTIC
