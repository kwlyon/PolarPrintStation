"""Commission real protocol shapes through a network-free simulated station."""

from contextlib import closing
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import IPv4Network
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from polarprintstation.commissioning import (
    DEFAULT_DIAMETER, DEFAULT_HEIGHT, commissioning_identity, observed_idle, read_commissioning,
    verified_commissioning, write_commissioning,
)
from polarprintstation.inspect_printer import capture_configs
from polarprintstation.jobs import Dispatch
from polarprintstation.printers import Printer, PrinterWorker, validate_action
from polarprintstation.simulator import FIRMWARE, Simulator
from polarprintstation.storage import Store
from polarprintstation.transport import NativeTransport, retrieve_onboard_profiles

NETWORK = IPv4Network("192.168.10.0/24")
CHECKED = {"idle", "dimensions", "native_print", "controls"}


def wait_for(predicate, timeout=3):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        result = predicate()
        if result:
            return result
        sleep(0.02)
    raise AssertionError("Expected simulator update")


class CommissioningWorkflowTests(unittest.TestCase):
    def test_add_verify_save_edit_and_reconnect_both_idle_signatures(self):
        with TemporaryDirectory() as directory, patch("polarprintstation.printers.ConnectionRetry", 0.1):
            root = Path(directory)
            path = root / "commissioned.json"
            legacy = {
                "serial": "Old-Printer", "firmware": "old", "ready": [0, "Idle"],
                "profiles": ["200 Radius"], "site_note": "Preserve this",
            }
            path.write_text(json.dumps([legacy]), encoding="utf-8")
            profiles = read_commissioning(path)
            with closing(Store(root / "station.sqlite3")) as store:
                snapshots = {}
                dispatch = Dispatch(store, snapshots, lambda *_: self.fail("Unexpected actuation"),
                                    lambda _: None, lambda: None)
                for index, progress in enumerate(("Idle", ""), 1):
                    with self.subTest(progress=progress):
                        self._exercise_unit(store, path, profiles, snapshots, dispatch, index, progress)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))[0], legacy)
                self.assertEqual(len(store.printers()), 2)
                self.assertTrue(all(job.state == "Queued" for job in store.jobs()))

    def _exercise_unit(self, store, path, profiles, views, dispatch, index, progress):
        serial = f"SIM{index}"
        printer = Printer(serial, f"Test printer {index}", f"192.168.10.{index + 100}")
        store.save_printer(printer, NETWORK)
        simulation = Simulator(serial, idle_progress=progress)
        worker = PrinterWorker(printer, lambda: simulation, lambda state: views.update({serial: state}),
                               profiles, demo=True, demo_default=False)
        worker.start()
        try:
            view = wait_for(lambda: worker.snapshot if observed_idle(worker.snapshot) and worker.snapshot.mac
                            and worker.snapshot.files else None)
            self.assertIsNone(view.commissioning)
            self.assertEqual((view.serial, view.firmware), (serial, FIRMWARE))
            self.assertTrue(view.mac.startswith("02:"))
            self.assertEqual(observed_idle(view), (0, progress))
            job = store.add_job(view.files[0], None, printer.id, "200 Center")
            self.assertEqual(dispatch.candidates(job), [])
            options, errors = retrieve_onboard_profiles(simulation)
            self.assertFalse(errors)
            self.assertEqual(set(options), {"200 Center", "320 Center", "200 Radius", "320 Radius"})
            identity = commissioning_identity(view)
            draft = {
                "ready": (0, progress), "complete": None,
                "profiles": ["200 Center"], "diameter_mm": DEFAULT_DIAMETER,
                "height_mm": DEFAULT_HEIGHT, "max_temperature_c": None,
                "controls": ["z_up"],
            }
            with self.assertRaisesRegex(ValueError, "checklist"):
                verified_commissioning(view, identity, options, None, draft, {"idle"})
            with self.assertRaisesRegex(ValueError, "Retrieve and review"):
                verified_commissioning(view, identity, {}, None, draft, CHECKED)
            with self.assertRaisesRegex(ValueError, "identity"):
                verified_commissioning(replace(view, identity_conflict=True), identity, options, None, draft, CHECKED)
            blocked = replace(view, print_disabled=True)
            with self.assertRaisesRegex(ValueError, "idle signature"):
                verified_commissioning(blocked, identity, options, None, draft, CHECKED)
            record = verified_commissioning(view, identity, options, None, draft, CHECKED)
            entry = write_commissioning(path, record)
            profiles[(serial.casefold(), FIRMWARE)] = entry
            wait_for(lambda: worker.snapshot.commissioning == entry)
            self.assertEqual(dispatch.candidates(job), [printer.id])
            self.assertEqual(validate_action(worker.snapshot, "z_up", maintenance=True), (("zAxisUp", None),))
            with self.assertRaisesRegex(RuntimeError, "not been enabled"):
                validate_action(worker.snapshot, "home", maintenance=True)

            edited = dict(draft, diameter_mm=188, controls=["home"], profiles=["200 Center", "320 Radius"])
            record = verified_commissioning(worker.snapshot, identity, options, entry, edited, CHECKED)
            update = write_commissioning(path, record)
            profiles[(serial.casefold(), FIRMWARE)] = update
            wait_for(lambda: worker.snapshot.commissioning == update)
            self.assertEqual(worker.snapshot.session, identity[0])
            with self.assertRaisesRegex(RuntimeError, "not been enabled"):
                worker.submit("z_up", maintenance=True).result(1)
            self.assertEqual(validate_action(worker.snapshot, "home", maintenance=True), (("homeAndCenter", None),))
            self.assertEqual(read_commissioning(path)[(serial.casefold(), FIRMWARE)], update)

            worker.submit("scenario", "Disconnect").result(1)
            wait_for(lambda: not worker.snapshot.online)
            worker.submit("scenario", "Normal").result(1)
            wait_for(lambda: worker.snapshot.state == "Ready" and worker.snapshot.session is not identity[0])
            self.assertEqual(worker.snapshot.commissioning, update)
            self.assertEqual(dispatch.candidates(job), [printer.id])
            with self.assertRaisesRegex(ValueError, "identity or connection changed"):
                verified_commissioning(worker.snapshot, identity, options, update, edited, CHECKED)
            self.assertEqual(store.job(job.id).state, "Queued")
        finally:
            worker.stop.set()
            worker.thread.join(2)

    def test_editing_existing_record_preserves_unknown_fields_and_legacy_controls(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "commissioned.json"
            legacy = {"serial": "Known", "firmware": "old", "ready": [0, "Idle"], "controls": ["motion"],
                      "site_note": "Keep", "profiles": ["200 Center"]}
            path.write_text(json.dumps([legacy]), encoding="utf-8")
            entry = read_commissioning(path)[("known", "old")]
            self.assertTrue(entry.allows("z_up"))
            self.assertTrue(entry.allows("home"))
            write_commissioning(path, {key: value for key, value in legacy.items() if key != "site_note"} | {
                "controls": ["z_up"],
            })
            updated = json.loads(path.read_text(encoding="utf-8"))[0]
            self.assertEqual(updated["site_note"], "Keep")
            self.assertEqual(updated["controls"], ["z_up"])


class ProfileDiscoveryTests(unittest.TestCase):
    def test_downloads_only_known_files_and_rejects_redirect_and_html(self):
        requested = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requested.append(self.path)
                body = b"[profile]\nlayer_height = 0.2\n"
                if self.path.endswith("320radius.cfg"):
                    self.send_response(302)
                    self.send_header("Location", "/unexpected")
                    body = b""
                elif self.path.endswith("200radius.cfg"):
                    self.send_response(200)
                    body = b"<html>web login</html>"
                else:
                    self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                found, errors = retrieve_onboard_profiles(NativeTransport("127.0.0.1", server.server_port))
            finally:
                server.shutdown()
                thread.join(2)
        self.assertEqual(set(found), {"200 Center", "320 Center"})
        self.assertIn("HTTP 302", errors["320 Radius"])
        self.assertIn("not a slicing configuration", errors["200 Radius"])
        self.assertNotIn("/unexpected", requested)
        self.assertEqual(len(requested), 4)

    def test_read_only_capture_saves_validated_profiles_and_reports_unavailable_files(self):
        with TemporaryDirectory() as directory:
            destination = Path(directory) / "profiles"
            transport = Simulator("CAPTURE")
            profile = transport.read_onboard_config("320 Radius")
            with (patch.object(transport, "read_onboard_config", side_effect=[
                       profile, OSError("Printer returned HTTP 404"), ValueError("Invalid content"), OSError("Timeout"),
                   ]), patch("builtins.print") as report):
                capture_configs(transport, destination)
            self.assertEqual(list(destination.iterdir()), [destination / "320radius.cfg"])
            self.assertEqual((destination / "320radius.cfg").read_text(encoding="utf-8"), profile)
            report.assert_any_call("200radius.cfg: Printer returned HTTP 404")
