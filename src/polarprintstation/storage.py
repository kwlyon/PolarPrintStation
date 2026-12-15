"""Local printer registry and crash-aware job history."""

from contextlib import contextmanager
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
import sqlite3
from uuid import uuid4

from .printers import Printer
from .protocol import NATIVE_PROFILES, stl_name

OCCUPIED = ("Uploading", "Starting", "Printing", "Stop requested", "Needs review")
TERMINAL = ("Completed", "Canceled", "Failed")
PRIVATE_PRINTER_NETWORKS = tuple(IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def printer_address(value, network):
    if not isinstance(network, IPv4Network) or not any(network.subnet_of(private) for private in PRIVATE_PRINTER_NETWORKS):
        raise ValueError("Configure a private IPv4 printer subnet")
    address = IPv4Address(value.strip())
    if address not in network or address in (network.network_address, network.broadcast_address):
        raise ValueError(f"Address must be a host in {network}")
    return str(address)


def make_printers(records, network):
    result = []
    addresses, serials = set(), set()
    for record in records:
        address = printer_address(record["address"], network)
        name = record["name"].strip()
        serial = record.get("serial", "").strip()
        if not name or len(name) > 60 or len(serial) > 64:
            raise ValueError("Invalid sample printer name or serial")
        if address in addresses or serial and serial.casefold() in serials:
            raise ValueError("Duplicate sample printer address or identity")
        addresses.add(address)
        if serial:
            serials.add(serial.casefold())
        result.append(Printer(uuid4().hex, name, address, serial, enabled=False))
    return result


@dataclass(frozen=True)
class Job:
    id: str
    filename: str
    local_path: str
    target: str
    assigned: str
    profile: str
    state: str
    detail: str
    position: int
    estimate: float | None
    filament: float | None
    created: str


class Store:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, timeout=2)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS printers (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, address TEXT NOT NULL UNIQUE,
                serial TEXT NOT NULL COLLATE NOCASE, profile TEXT NOT NULL,
                enabled INTEGER NOT NULL, camera INTEGER NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS printer_identity ON printers(serial) WHERE serial != '';
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, filename TEXT NOT NULL, local_path TEXT NOT NULL,
                target TEXT NOT NULL, assigned TEXT NOT NULL DEFAULT '', profile TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'Queued', detail TEXT NOT NULL DEFAULT '',
                position INTEGER NOT NULL, estimate REAL, filament REAL,
                created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE UNIQUE INDEX IF NOT EXISTS single_assigned_job ON jobs(assigned)
                WHERE assigned != '' AND state IN
                ('Uploading', 'Starting', 'Printing', 'Stop requested', 'Needs review');
            CREATE TABLE IF NOT EXISTS flags (name TEXT PRIMARY KEY, value TEXT NOT NULL);
            PRAGMA user_version=1;
        """)

    @contextmanager
    def write(self):
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            yield

    def printers(self):
        rows = self.connection.execute("SELECT * FROM printers ORDER BY name COLLATE NOCASE")
        return [Printer(r["id"], r["name"], r["address"], r["serial"], r["profile"],
                        bool(r["enabled"]), bool(r["camera"])) for r in rows]

    def save_printer(self, printer, network):
        name = printer.name.strip()
        serial = printer.serial.strip()
        if not name or len(name) > 60 or len(serial) > 64:
            raise ValueError("Use a printer name of 1–60 characters and a serial of at most 64")
        if printer.profile and printer.profile not in NATIVE_PROFILES:
            raise ValueError("Choose a recognized onboard profile")
        address = printer_address(printer.address, network)
        with self.write():
            existing = self.connection.execute("SELECT * FROM printers WHERE id=?", (printer.id,)).fetchone()
            if existing and self.occupied(printer.id) and (
                    existing["address"] != address or existing["serial"] != serial or not printer.enabled):
                raise ValueError("Resolve the assigned print before changing the connection or identity")
            try:
                self.connection.execute("""
                    INSERT INTO printers VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name, address=excluded.address, serial=excluded.serial,
                    profile=excluded.profile, enabled=excluded.enabled, camera=excluded.camera
                    """, (printer.id, name, address, serial, printer.profile, printer.enabled, printer.camera))
            except sqlite3.IntegrityError as error:
                raise ValueError("That address or serial number is already registered") from error

    def remove_printer(self, printer_id):
        with self.write():
            if self.occupied(printer_id):
                raise ValueError("Resolve the assigned job before removing the printer")
            row = self.connection.execute(
                "SELECT 1 FROM jobs WHERE target=? AND state='Queued'", (printer_id,)).fetchone()
            if row:
                raise ValueError("Cancel the pending jobs for this printer before removing it")
            self.connection.execute("DELETE FROM printers WHERE id=?", (printer_id,))

    def import_printers(self, records):
        with self.write():
            self.connection.executemany(
                "INSERT OR IGNORE INTO printers VALUES (?,?,?,?,'',0,1)",
                [(record.id, record.name, record.address, record.serial) for record in records])

    def get_flag(self, key):
        row = self.connection.execute("SELECT value FROM flags WHERE name=?", (key,)).fetchone()
        return row[0] if row else None

    def set_flag(self, key, value):
        with self.write():
            self.connection.execute("INSERT OR REPLACE INTO flags VALUES (?,?)", (key, value))

    def jobs(self):
        return [Job(**dict(row)) for row in self.connection.execute(
            "SELECT * FROM jobs ORDER BY CASE WHEN state='Queued' THEN 0 ELSE 1 END, position, created")]

    def job(self, job_id):
        row = self.connection.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return Job(**dict(row)) if row else None

    def occupied(self, printer_id):
        row = self.connection.execute("""
            SELECT * FROM jobs WHERE assigned=? AND
            state IN ('Uploading','Starting','Printing','Stop requested','Needs review')
            """, (printer_id,)).fetchone()
        return Job(**dict(row)) if row else None

    def add_job(self, filename, path, target, profile, job_id=None, estimate=None, filament=None):
        name = stl_name(filename)
        if profile not in NATIVE_PROFILES:
            raise ValueError("Choose an onboard print profile")
        if not target and not path:
            raise ValueError("A printer-stored model requires a specific printer")
        job_id = job_id or uuid4().hex
        with self.write():
            if target and self.connection.execute("SELECT 1 FROM printers WHERE id=?", (target,)).fetchone() is None:
                raise ValueError("The selected printer has been removed")
            position = self.connection.execute("SELECT COALESCE(MAX(position),0)+1 FROM jobs").fetchone()[0]
            self.connection.execute("""
                INSERT INTO jobs (id,filename,local_path,target,profile,position,estimate,filament)
                VALUES (?,?,?,?,?,?,?,?)
                """, (job_id, name, str(path or ""), target, profile, position, estimate, filament))
        return self.job(job_id)

    def reserve(self, job_id, printer_id):
        with self.write():
            job = self.job(job_id)
            if not job or job.state != "Queued" or (job.target and job.target != printer_id):
                raise RuntimeError("This job is no longer queued for this printer")
            if self.occupied(printer_id):
                raise RuntimeError("Resolve the printer's existing job first")
            state = "Uploading" if job.local_path else "Starting"
            self.connection.execute("UPDATE jobs SET assigned=?,state=?,detail='' WHERE id=?",
                                    (printer_id, state, job_id))
        return self.job(job_id)

    def transition(self, job_id, before, after, detail=""):
        with self.write():
            result = self.connection.execute(
                "UPDATE jobs SET state=?,detail=? WHERE id=? AND state=?",
                (after, detail, job_id, before))
        return result.rowcount == 1

    def estimates(self, job_id, seconds, filament):
        with self.write():
            self.connection.execute("""
                UPDATE jobs SET estimate=COALESCE(?,estimate), filament=COALESCE(?,filament) WHERE id=?
                """, (seconds, filament, job_id))

    def move(self, job_id, delta):
        with self.write():
            pending = [job for job in self.jobs() if job.state == "Queued"]
            index = next((i for i, job in enumerate(pending) if job.id == job_id), -1)
            destination = index + delta
            if index < 0 or not 0 <= destination < len(pending):
                return
            pending[index], pending[destination] = pending[destination], pending[index]
            self.connection.executemany("UPDATE jobs SET position=? WHERE id=?",
                                        [(i, job.id) for i, job in enumerate(pending, 1)])

    def recover(self):
        with self.write():
            self.connection.execute("""
                UPDATE jobs SET state='Failed',detail='Upload interrupted by application exit. Inspect stored files.'
                WHERE state='Uploading'
            """)
            self.connection.execute("""
                UPDATE jobs SET state='Needs review',detail='Application exited while a print could be active.'
                WHERE state IN ('Starting','Printing','Stop requested')
            """)

    def close(self):
        self.connection.close()
