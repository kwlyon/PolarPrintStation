"""Local printer registry and crash-aware job history."""

from contextlib import contextmanager
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

from .migrations import migrate
from .model_profiles import PreparedModel
from .mail_transport import validate_address
from .notifications import Outbox
from .printers import Printer
from .protocol import NATIVE_PROFILES, ONBOARD_PROFILES, stl_name

OCCUPIED = ("Uploading", "Starting", "Printing", "Stop requested", "Needs review")
TERMINAL = ("Completed", "Canceled", "Failed")
FINISHED = (*TERMINAL, "Ended")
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
        try:
            if os.name == "posix":
                path.chmod(0o600)
            migrate(self.connection)
            self.connection.execute("PRAGMA foreign_keys=ON")
            self.connection.execute("PRAGMA secure_delete=ON")
            self.connection.execute("PRAGMA journal_mode=WAL")
            self.outbox = Outbox(self)
        except BaseException:
            self.connection.close()
            raise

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

    def prepared_model(self, job_id):
        row = self.connection.execute("SELECT manifest FROM prepared_models WHERE job_id=?", (job_id,)).fetchone()
        return PreparedModel.decode(row[0]) if row else None

    def add_job(self, filename, path, target, profile, job_id=None, estimate=None, filament=None, *,
                email=None, prepared=None):
        name = stl_name(filename)
        if profile not in ONBOARD_PROFILES:
            raise ValueError("Choose an onboard print profile")
        if not target and not path:
            raise ValueError("A printer-stored model requires a specific printer")
        if prepared is not None and (not path or not prepared.profiles or any(
                choice.name != profile or (target and choice.printer != target) for choice in prepared.profiles)):
            raise ValueError("Prepared model does not match the requested printer and profile")
        job_id = job_id or uuid4().hex
        recipient = validate_address(email) if email is not None else None
        with self.write():
            if target and self.connection.execute("SELECT 1 FROM printers WHERE id=?", (target,)).fetchone() is None:
                raise ValueError("The selected printer has been removed")
            position = self.connection.execute("SELECT COALESCE(MAX(position),0)+1 FROM jobs").fetchone()[0]
            self.connection.execute("""
                INSERT INTO jobs (id,filename,local_path,target,profile,position,estimate,filament)
                VALUES (?,?,?,?,?,?,?,?)
                """, (job_id, name, str(path or ""), target, profile, position, estimate, filament))
            if prepared is not None:
                self.connection.execute("INSERT INTO prepared_models VALUES (?,?)", (job_id, prepared.encode()))
            if recipient:
                self.outbox.subscribe(job_id, recipient)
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

    def transition(self, job_id, before, after, detail="", *, completion_printer=None):
        with self.write():
            result = self.connection.execute(
                "UPDATE jobs SET state=?,detail=? WHERE id=? AND state=?",
                (after, detail, job_id, before))
            if result.rowcount and after in (*FINISHED, "Needs review") and before != after:
                confirmed = after == "Completed" and before in ("Starting", "Printing")
                self.outbox.job_finished(job_id, completion_printer if confirmed else None)
        return result.rowcount == 1

    def delete_jobs(self, job_ids, *, maintenance=False, finished_only=False):
        """Remove exactly the confirmed set of eligible database rows, or roll back."""
        if maintenance is not True:
            raise PermissionError("Enter maintenance mode to delete print history.")
        ids = tuple(dict.fromkeys(job_ids))
        placeholders = ",".join("?" for _ in FINISHED)
        with self.write():
            for job_id in ids:
                if finished_only:
                    result = self.connection.execute(
                        f"DELETE FROM jobs WHERE id=? AND state IN ({placeholders})", (job_id, *FINISHED))
                else:
                    result = self.connection.execute("DELETE FROM jobs WHERE id=?", (job_id,))
                if result.rowcount != 1:
                    raise ValueError("A job no longer matches the confirmed selection. No jobs were deleted.")
        return len(ids)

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
            self.outbox.recover()

    def close(self):
        self.connection.close()
