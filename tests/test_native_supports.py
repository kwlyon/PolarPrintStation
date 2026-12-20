from dataclasses import replace
import json
import unittest
from unittest.mock import Mock

from polarprintstation.commissioning import Commissioning, commissioning_identity, verified_commissioning
from polarprintstation.model_profiles import PreparedModel, native_profiles
from polarprintstation.native_supports import config_digest, support_config
from polarprintstation.printers import PrinterWorker
from polarprintstation.protocol import NATIVE_PROFILES, SUPPORT_FIRMWARE, SUPPORT_PROFILES
from polarprintstation.transport import retrieve_onboard_profiles
from test_model_profiles import snapshot


STOCK = "layerThickness = 200\nsupportAngle = -1\nsupportEverywhere = 0\n"
BASE = "200 Center"
VARIANT = "200 Center + supports"


class NativeSupportTests(unittest.TestCase):
    def test_only_changes_support_angle(self):
        self.assertEqual(support_config(STOCK), STOCK.replace("-1", "60"))
        self.assertEqual(config_digest(support_config(STOCK.replace("\n", "\r\n"))),
                         config_digest(support_config(STOCK)))
        for changed in (STOCK + "supportAngle=30\n", STOCK.replace("Everywhere = 0", "Everywhere = 1"),
                        STOCK.replace("-1", "45")):
            with self.assertRaises(ValueError):
                support_config(changed)

    def test_discovery_and_approval_require_an_exact_variant(self):
        def config_for(name):
            if name == VARIANT:
                return support_config(STOCK)
            if name in NATIVE_PROFILES:
                return STOCK
            raise OSError("not installed")

        transport = Mock()
        transport.read_onboard_config.side_effect = config_for
        self.assertEqual(set(retrieve_onboard_profiles(transport)[0]), set(NATIVE_PROFILES))
        available, errors = retrieve_onboard_profiles(transport, supports=True)
        self.assertEqual(set(available), {*NATIVE_PROFILES, VARIANT})
        self.assertEqual(set(errors), set(SUPPORT_PROFILES) - {VARIANT})
        view = replace(snapshot(SUPPORT_FIRMWARE), session=object())
        draft = dict(ready=(0, "demo ready"), profiles=[BASE], diameter_mm=190, height_mm=140,
                     requested_support_profiles=[VARIANT])
        checked = {"idle", "native_print", "support_print", "dimensions"}
        draft["ready"] = (view.telemetry.code, view.telemetry.progress)
        record = verified_commissioning(view, commissioning_identity(view), available, view.commissioning,
                                        draft, checked)
        self.assertEqual(record["profiles"], [BASE])
        profile = Commissioning.from_record(record)
        self.assertIn(VARIANT, profile.approved_profiles)
        variant = next(p for p in native_profiles(replace(view, commissioning=profile)) if p.name == VARIANT)
        manifest = PreparedModel("fixture", (variant,), ((1, 1, 1), (0, 0, 0), (0, 0, 0), True, True))
        encoded = manifest.encode()
        self.assertEqual(PreparedModel.decode(encoded), manifest)
        self.assertEqual(set(json.loads(encoded)["profiles"][0]),
                         {"printer", "serial", "firmware", "name", "resource", "diameter", "height"})
        with self.assertRaises(ValueError):
            verified_commissioning(view, commissioning_identity(view), {**available, VARIANT: STOCK},
                                   view.commissioning, draft, checked)
        with self.assertRaises(ValueError):
            Commissioning.from_record({**record, "firmware": "1.4.01"})

    def test_worker_rechecks_variant_before_emitting_start(self):
        config = support_config(STOCK)
        view = snapshot(SUPPORT_FIRMWARE)
        view = replace(view, files=("test.stl",), session=object(),
                       commissioning=replace(view.commissioning,
                                             support_profiles=((VARIANT, config_digest(config)),)))
        worker = PrinterWorker(view.printer, Mock(), Mock(),
                               profiles={(view.serial.casefold(), view.firmware): view.commissioning})
        worker.snapshot = view
        worker.transport = Mock()
        worker.transport.read_onboard_config.return_value = STOCK
        with self.assertRaisesRegex(RuntimeError, "preset has changed"):
            worker._command("start", ("test.stl", VARIANT), False)
        worker.transport.send.assert_not_called()
        worker.transport.read_onboard_config.return_value = config
        worker._command("start", ("test.stl", VARIANT), False)
        event, payload = worker.transport.send.call_args.args
        self.assertEqual(event, "printFile")
        self.assertEqual(payload["config_file"], "http://127.0.0.1/files/config/200center-pps-support.cfg")
        self.assertEqual(payload["isLocal"], 1)
