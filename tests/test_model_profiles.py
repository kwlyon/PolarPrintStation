"""Verified native profiles and prepared STL integrity."""

from contextlib import closing
from dataclasses import replace
from ipaddress import IPv4Network
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest

from polarprintstation.commissioning import demo_commissioning
from polarprintstation.jobs import Dispatch
from polarprintstation.mesh import Mesh, write_stl
from polarprintstation.model_profiles import PreparedModel, checked_upload, model_digest, native_profiles
from polarprintstation.printers import Printer, Snapshot
from polarprintstation.protocol import NATIVE_PROFILES, Telemetry
from polarprintstation.simulator import CAPTURED, FIRMWARE
from polarprintstation.storage import Store


INPUTS = ((1, 1, 1), (0, 0, 0), (0, 0, 0), True, True)


def snapshot(firmware, printer=None):
    printer = printer or Printer("fixture", "Fixture", "192.168.10.101", "P3DFIXTURE")
    verified = demo_commissioning(printer.serial, firmware)
    return Snapshot(printer, online=True, serial=printer.serial, firmware=firmware,
                    commissioning=verified, simulated=firmware == FIRMWARE,
                    telemetry=Telemetry.parse(dict(CAPTURED, status=0, progress="Demo ready")),
                    status_at=monotonic(), files_at=monotonic())


class ModelProfileTests(unittest.TestCase):
    def test_resource_mapping_and_verified_identity(self):
        for firmware in ("17.10.11", "1.4.01"):
            with self.subTest(firmware=firmware):
                view = snapshot(firmware)
                approved = native_profiles(view)
                self.assertEqual({profile.name: profile.resource for profile in approved}, NATIVE_PROFILES)
                self.assertTrue(all(profile.firmware == firmware for profile in approved))
                self.assertEqual(native_profiles(replace(view, firmware="unsupported")), ())
                self.assertEqual(native_profiles(snapshot("unsupported")), ())
                self.assertEqual(native_profiles(replace(view, serial="P3DOTHER")), ())
                self.assertEqual(native_profiles(replace(view, identity_conflict=True)), ())
                self.assertEqual(native_profiles(replace(view, commissioning=None)), ())

    def test_manifest_persists_and_protects_upload(self):
        view = snapshot(FIRMWARE)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "part.stl"
            write_stl(path, Mesh((((0, 0, 0), (1, 0, 0), (0, 1, 1)),)))
            manifest = PreparedModel(model_digest(path), native_profiles(view)[:1], INPUTS)
            with closing(Store(root / "station.sqlite3")) as store:
                store.save_printer(view.printer, IPv4Network("192.168.10.0/24"))
                job = store.add_job(path.name, path, "", manifest.profiles[0].name, prepared=manifest)
            with closing(Store(root / "station.sqlite3")) as store:
                calls = []
                views = {view.printer.id: view}
                dispatch = Dispatch(store, views, lambda *args: calls.append(args), print, lambda: None)
                self.assertEqual(store.prepared_model(job.id), manifest)
                self.assertTrue(manifest.allows(view))
                self.assertFalse(manifest.allows(replace(view, commissioning=replace(view.commissioning, height=90))))
                self.assertFalse(manifest.allows(snapshot("1.4.01", view.printer)))
                self.assertFalse(manifest.allows(replace(view, printer=replace(view.printer, id="other"))))
                other = replace(view, commissioning=replace(view.commissioning, diameter=90))
                views[view.printer.id] = other
                self.assertIn("Printer configuration differs from the approved prepared model",
                              dispatch.start_blockers(job, view.printer.id))
                views[view.printer.id] = view
                with self.assertRaisesRegex(ValueError, "integrity check"):
                    dispatch.begin(job, view.printer.id)
                saved = path.read_bytes()
                upload = checked_upload(path, manifest, root)
                path.write_bytes(b"replacement")
                with self.assertRaisesRegex(ValueError, "queued model has changed"):
                    checked_upload(path, manifest, root)
                dispatch.begin(job, view.printer.id, snapshot_dir=upload)
                _, action, (sent, _), _, done = calls.pop()
                self.assertEqual(action, "upload")
                self.assertEqual(sent.name, path.name)
                self.assertEqual(sent.read_bytes(), saved)
                done(None)
                self.assertFalse(sent.exists())
                dispatch.observe(replace(other, files=(job.filename,), files_revision=1))
                self.assertEqual(store.job(job.id).state, "Failed")
                self.assertEqual(calls, [])
                store.delete_jobs([job.id], maintenance=True)
                self.assertIsNone(store.prepared_model(job.id))
