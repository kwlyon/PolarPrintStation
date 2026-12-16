"""Independent deterministic printers. The simulator never opens a socket."""

from hashlib import blake2s
from time import monotonic

from .protocol import NATIVE_PROFILES, stl_name

FIRMWARE = "demo-1"
CAPTURED = {
    "status": 1, "progress": "Serial Connection", "progressDetail": "",
    "estimatedTime": 0, "filamentUsed": 0, "startTime": 0, "printSeconds": 0,
    "bytesRead": 0, "fileSize": 0, "temperature": "21.4", "temperature_2": 0,
    "temperature_bed": "0.0", "targetTemperature": "0", "jobID": 0,
    "file": None, "config": None, "sliceDetails": "", "securityCode": "",
}
SCENARIOS = ("Normal", "Controller not ready", "Malformed telemetry", "Stale telemetry",
             "Disconnect", "Slow response", "Interrupted upload", "Camera unavailable", "Fault")


class Simulator:
    def __init__(self, serial, files=None, clock=monotonic, idle_progress="Demo ready"):
        self.serial = serial
        self.idle_progress = idle_progress
        self.clock = clock
        self.sink = None
        self.scenario = "Normal"
        self.files = files if files is not None else {"3DBenchy-Thing763622.stl"}
        self.status = dict(CAPTURED)
        self.status.update(status=0, progress=idle_progress)
        self.last = self.clock()
        self.job_started = None
        self.last_telemetry = -1
        self.camera = True

    def connect(self, sink):
        self.sink = sink
        if self.scenario == "Disconnect":
            raise ConnectionError("Simulated network loss")
        sink("connected", None)
        sink("disablePrintFileUI" if self.status["status"] in {2, 3, 4, 9, 10}
             else "enablePrintFileUI", None)

    def close(self):
        self.sink = None

    def read_onboard_config(self, name):
        return f"# Simulated configuration\n[profile]\nprofile = {NATIVE_PROFILES[name]}\n"

    def upload(self, path, progress, stop):
        name = stl_name(path.name)
        with path.open("rb") as model:
            if not model.read(1):
                raise ValueError("Empty STL")
        for value in (15, 45, 75, 100):
            if stop.wait(0.05) or (value == 45 and self.scenario == "Interrupted upload"):
                raise OSError("Simulated interrupted upload")
            progress(value)
        self.files.add(name)

    def tick(self):
        now = self.clock()
        if self.sink is None or self.scenario in {"Stale telemetry", "Disconnect"}:
            return
        if self.scenario == "Slow response" and now - self.last_telemetry < 10:
            return
        if now - self.last_telemetry < 0.4:
            return
        self.last_telemetry = now
        if self.scenario == "Malformed telemetry":
            self.sink("statusUpdate", {"status": ["invalid"], "temperature": "NaN"})
            return
        if self.scenario == "Controller not ready":
            self.sink("statusUpdate", dict(CAPTURED))
            return
        if self.scenario == "Fault":
            self.sink("statusUpdate", {**self.status, "progress": "Demo fault"})
            return
        code = self.status["status"]
        if self.job_started is not None and code in {2, 3}:
            elapsed = now - self.job_started
            if elapsed < 2:
                self.status.update(status=2, progress="Slicing", temperature="21.4")
            elif elapsed < 4:
                self.status.update(status=2, progress="Heating", temperature=str(21 + elapsed * 35))
            elif elapsed < 18:
                self.status.update(status=3, progress="Printing", temperature="195",
                                   printSeconds=int(elapsed - 4), bytesRead=int((elapsed - 4) * 1000))
            else:
                self.status.update(status=6, progress="Demo complete", bytesRead=14000,
                                   printSeconds=14, targetTemperature="0")
        elif code == 0 and float(self.status["targetTemperature"]) > 0:
            self.status["temperature"] = str(min(float(self.status["targetTemperature"]),
                                                 float(self.status["temperature"]) + 8))
        self.sink("statusUpdate", dict(self.status))
        self.sink("temperature", self.status["temperature"])

    def send(self, event, payload=None):
        if event == "getVersion":
            self.sink(event, [{"currentVersion": FIRMWARE, "serialNumber": self.serial}])
        elif event == "getStlFiles":
            self.sink(event, [{"name": name} for name in sorted(self.files)])
        elif event == "getNetworkStatus":
            self.sink(event, "1")
        elif event == "checkCamera":
            self.sink("camOn" if self.camera else "camOff", None)
        elif event == "getMAC":
            address = b"\x02" + blake2s(self.serial.encode(), digest_size=5).digest()
            self.sink(event, address.hex(":"))
        elif event == "printFile":
            if payload["file_name"] not in self.files:
                raise ValueError("Model missing from the simulated printer")
            self.job_started = self.clock()
            self.status.update(status=2, progress="Slicing", file=payload["file_name"], jobID="123",
                               estimatedTime=14, printSeconds=0, bytesRead=0,
                               filamentUsed=440, fileSize=14000, targetTemperature="195")
        elif event in {"pauseJob", "coldPause", "changeFilament"}:
            code, progress = {"pauseJob": (4, "Paused"), "coldPause": (9, "Cold pause"),
                              "changeFilament": (10, "Filament change")}[event]
            if event != "pauseJob":
                self.status["targetTemperature"] = "0"
            self.status.update(status=code, progress=progress)
        elif event == "resumeJob":
            self.job_started = self.clock() - 4 - self.status["printSeconds"]
            self.status.update(status=3, progress="Printing", targetTemperature="195")
        elif event == "killJob":
            self.clear_plate()
        elif event == "setTemperature":
            self.status["targetTemperature"] = payload
        elif event == "deleteFile":
            self.files.discard(payload)
        elif event == "toggleCamera":
            self.camera = not self.camera
            self.sink("camOn" if self.camera else "camOff", None)
        elif event in {"calibrationWizzard", "zcal", "xcal", "ycal"}:
            self.sink("calibration", None)
            self.sink("calDone", event)
        elif event == "calAdjust":
            self.sink("calAdjust", "Home offset X0.00 Z0.00")
        else:
            self.sink("cmdResponse", f"Demo accepted {event}")

    def clear_plate(self):
        if self.status["status"] in {0, 6} or self.job_started is not None:
            self.status = dict(CAPTURED, status=0, progress=self.idle_progress)
            self.job_started = None

    def set_scenario(self, scenario):
        self.scenario = scenario
        if scenario == "Disconnect" and self.sink:
            self.sink("disconnected", None)
