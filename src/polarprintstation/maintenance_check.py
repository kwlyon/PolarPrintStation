"""Read-only printer check and legacy Qt lock bridge for Debian maintenance."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from ipaddress import IPv4Network
from pathlib import Path
from queue import Empty, Full, Queue
import sqlite3
import sys
from time import monotonic

from .commissioning import read_commissioning
from .firmware import adapter_for
from .protocol import ACTIVE, Telemetry, parse_identity
from .storage import printer_address
from .transport import NativeTransport

BUSY_JOBS = ("Uploading", "Starting", "Printing", "Stop requested")
ACTIVE_CODES = {3, 4, 9, 10}


def inspect_state(status, identity, serial, commissioning, *, print_enabled=False):
    if status is None:
        return "unknown"
    text = status.progress.casefold()
    if (status.code in ACTIVE_CODES or status.state() in ACTIVE
            or any(word in text for word in ("printing", "heating", "slicing", "paused", "filament change"))
            and not any(word in text for word in ("complete", "finished", "canceled", "cancelled", "failed"))):
        return "active"
    if (status.file is not None and identity and adapter_for(identity[1]).supported
            and (not serial or identity[0].casefold() == serial.casefold())):
        rules = commissioning.get((identity[0].casefold(), identity[1]))
        if rules and status.state(rules.ready, rules.complete, print_enabled=print_enabled) in {"Ready", "Completed"}:
            return "idle"
    return "unknown"


def probe(address, serial, commissioning):
    events = Queue(maxsize=64)
    native = NativeTransport(address)

    def receive(event, data):
        if event in {"statusUpdate", "getVersion", "disconnected", "enablePrintFileUI", "disablePrintFileUI"}:
            try:
                events.put_nowait((event, data))
            except Full:
                pass

    try:
        native.connect(receive)
        native.send("getVersion")
        deadline = monotonic() + 5
        identity = status = None
        state = "unknown"
        disconnected = False
        print_enabled = None
        while monotonic() < deadline:
            try:
                event, data = events.get(timeout=max(0.01, deadline - monotonic()))
            except Empty:
                break
            if event == "disconnected":
                disconnected = True
                break
            if event == "getVersion":
                identity = parse_identity(data)
            elif event == "statusUpdate":
                status = adapter_for(identity[1]).status(data) if identity else Telemetry.parse(data)
            else:
                print_enabled = event == "enablePrintFileUI"
            state = inspect_state(status, identity, serial, commissioning, print_enabled=print_enabled is True)
            if state == "active":
                print("ACTIVE PRINT DETECTED", flush=True)
                return state
        return "unknown" if disconnected or print_enabled is False else state
    except Exception:
        return "unknown"
    finally:
        try:
            native.close()
        except Exception:
            pass


def check(data, network):
    db = data / "live" / "station.sqlite3"
    if not db.exists():
        return 0
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)) as connection:
        jobs = connection.execute("SELECT id, state FROM jobs WHERE state IN (?,?,?,?,?)",
                                  (*BUSY_JOBS, "Needs review")).fetchall()
        printers = connection.execute("SELECT name, address, serial FROM printers").fetchall()
    for ident, state in jobs:
        print(f"Queue job {ident}: {state}", flush=True)
    if any(state in BUSY_JOBS for _, state in jobs):
        return 3

    try:
        commissioning = read_commissioning(db.with_name("commissioned.json"))
    except (ValueError, KeyError, OSError, TypeError):
        commissioning = {}
    unknown = bool(jobs)
    with ThreadPoolExecutor(max_workers=8) as workers:
        probes = []
        for name, address, serial in printers:
            try:
                address = printer_address(address, network)
            except ValueError:
                print(f"{name}: address outside the selected printer network", flush=True)
                unknown = True
                continue
            probes.append((name, workers.submit(probe, address, serial, commissioning)))
        active = False
        for name, result in probes:
            state = result.result()
            print(f"{name}: {state}", flush=True)
            active |= state == "active"
            unknown |= state == "unknown"
    return 3 if active else 4 if unknown else 0


def hold_legacy_locks(data):
    from PyQt5.QtCore import QLockFile

    locks = []
    try:
        for profile in ("live", "demo"):
            folder = data / profile
            folder.mkdir(mode=0o700, exist_ok=True)
            lock = QLockFile(str(folder / "station.lock"))
            lock.setStaleLockTime(0)
            if not lock.tryLock(0):
                print(f"BUSY {profile}", flush=True)
                return 3
            locks.append(lock)
        print("LOCKED", flush=True)
        sys.stdin.read()
        return 0
    finally:
        for lock in locks:
            lock.unlock()


if __name__ == "__main__":
    command, directory, *extra = sys.argv[1:]
    data = Path(directory)
    raise SystemExit(hold_legacy_locks(data) if command == "lock" else check(data, IPv4Network(extra[0])))
