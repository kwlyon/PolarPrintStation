from dataclasses import replace
from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from polarprintstation.commissioning import Commissioning, commissioning_identity, verified_commissioning
from polarprintstation.model_profiles import PreparedModel, native_profiles
from polarprintstation.native_supports import config_digest, main, support_config
from polarprintstation.printers import PrinterWorker
from polarprintstation.protocol import NATIVE_PROFILES, ONBOARD_PROFILES, SUPPORT_FIRMWARE, SUPPORT_PROFILES, SUPPORT_VARIANTS
from polarprintstation.transport import retrieve_onboard_profiles
from test_model_profiles import snapshot
from qt_test_support import dispose_widget, styled_application


STOCK = "layerThickness = 200\nsupportAngle = -1\nsupportEverywhere = 0\n"
BASE = "200 Center"
VARIANT = "200 Center + supports"
EVERYWHERE = "200 Center + supports everywhere"


class NativeSupportTests(unittest.TestCase):
    def test_only_changes_support_angle(self):
        self.assertEqual(support_config(STOCK), STOCK.replace("-1", "60"))
        self.assertEqual(config_digest(support_config(STOCK.replace("\n", "\r\n"))),
                         config_digest(support_config(STOCK)))
        for changed in (STOCK + "supportAngle=30\n", STOCK.replace("Everywhere = 0", "Everywhere = 1"),
                        STOCK.replace("-1", "45")):
            with self.assertRaises(ValueError):
                support_config(changed)

    def test_generates_eight_siblings_and_discovers_twelve_exact_presets(self):
        with TemporaryDirectory() as directory:
            stock = Path(directory)
            for filename in NATIVE_PROFILES.values():
                (stock / filename).write_bytes(STOCK.encode())
            out = stock / "generated"
            with patch("sys.argv", ["native_supports", str(stock), str(out)]):
                main()
            self.assertEqual({path.name for path in out.iterdir()}, set(SUPPORT_PROFILES.values()))
            for filename in NATIVE_PROFILES.values():
                self.assertEqual((stock / filename).read_bytes(), STOCK.encode())
            files = {name: STOCK for name in NATIVE_PROFILES}
            for name, (_, everywhere) in SUPPORT_VARIANTS.items():
                files[name] = (out / SUPPORT_PROFILES[name]).read_text()
                self.assertIn(f"supportEverywhere = {int(everywhere)}", files[name])
            transport = Mock()
            transport.read_onboard_config.side_effect = files.__getitem__
            self.assertEqual(retrieve_onboard_profiles(transport, supports=True), (files, {}))
            files[EVERYWHERE] = files[VARIANT]
            files[VARIANT] = files[VARIANT].replace("layerThickness = 200", "layerThickness = 900")
            retrieved, errors = retrieve_onboard_profiles(transport, supports=True)
            self.assertEqual(set(errors), {VARIANT, EVERYWHERE})
            self.assertFalse({VARIANT, EVERYWHERE} & retrieved.keys())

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
        with self.assertRaises(ValueError):
            verified_commissioning(view, commissioning_identity(view), available, profile,
                                   {**draft, "requested_support_profiles": [EVERYWHERE]}, checked)
        both = verified_commissioning(
            view, commissioning_identity(view), {**available, EVERYWHERE: support_config(STOCK, everywhere=True)},
            profile, {**draft, "requested_support_profiles": [VARIANT, EVERYWHERE]}, checked)
        self.assertEqual(both["support_profiles"], record["support_profiles"])
        self.assertEqual(set(both["everywhere_support_profiles"]), {EVERYWHERE})
        self.assertEqual(Commissioning.from_record(both).approved_profiles, (BASE, VARIANT, EVERYWHERE))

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

    def test_worker_uses_each_exact_configuration(self):
        view = snapshot(SUPPORT_FIRMWARE)
        configs = {name: support_config(STOCK, everywhere=everywhere)
                   for name, (_, everywhere) in SUPPORT_VARIANTS.items()}
        profile = replace(view.commissioning, support_profiles=tuple(
            (name, config_digest(config)) for name, config in configs.items()))
        worker = PrinterWorker(view.printer, Mock(), Mock(),
                               profiles={(view.serial.casefold(), view.firmware): profile})
        worker.transport = Mock()
        worker.transport.read_onboard_config.side_effect = configs.__getitem__
        for name, filename in ONBOARD_PROFILES.items():
            with self.subTest(name=name):
                worker.snapshot = replace(view, commissioning=profile, files=("test.stl",))
                worker._command("start", ("test.stl", name), False)
                self.assertTrue(worker.transport.send.call_args.args[1]["config_file"].endswith("/" + filename))

    @unittest.skipUnless(find_spec("PyQt5"), "PyQt5 UI not installed")
    def test_model_preparation_filters_modes_and_queues_exact_snapshot(self):
        from polarprintstation.mesh import Mesh
        from polarprintstation.preparation import Preparation

        styled_application(self)
        modern = snapshot(SUPPORT_FIRMWARE)
        modern = replace(modern, commissioning=replace(modern.commissioning, support_profiles=tuple(
            (name, config_digest(support_config(STOCK, everywhere=everywhere)))
            for name, (_, everywhere) in SUPPORT_VARIANTS.items())))
        legacy = snapshot("1.4.01", replace(modern.printer, id="legacy"))
        calls = []
        with TemporaryDirectory() as directory:
            widget = Preparation(Path(directory), lambda work, ready, _: ready(work()),
                                 lambda *args, **kwargs: calls.append((args, kwargs)), print, lambda _: None)
            try:
                widget.set_printers([
                    ("Modern", ("fixture", 190, 140, BASE, native_profiles(modern))),
                    ("Legacy", ("legacy", 190, 140, BASE, native_profiles(legacy))),
                ])
                self.assertEqual({widget.profile.itemText(i) for i in range(widget.profile.count())},
                                 set(NATIVE_PROFILES))
                for base in NATIVE_PROFILES:
                    widget.profile.setCurrentText(base)
                    for mode, suffix in (("None", ""), ("Build Plate Only", " + supports"),
                                         ("Everywhere", " + supports everywhere")):
                        widget.supports.setCurrentText(mode)
                        self.assertEqual(widget.supports.currentData(), base + suffix)
                widget.profile.setCurrentText(BASE)
                widget.supports.setCurrentText("Everywhere")
                widget.model = Mesh((((0, 0, 0), (1, 0, 0), (0, 1, 0)),))
                widget.stem = "fixture"
                widget.stage_model()
                args, kwargs = calls.pop()
                self.assertEqual(args[1:3], ("", EVERYWHERE))
                self.assertTrue(kwargs["prepared"].allows(modern))
                self.assertFalse(kwargs["prepared"].allows(legacy))
                widget.printer.setCurrentIndex(2)
                self.assertEqual(widget.supports.currentIndex(), -1)
                self.assertEqual(widget.supports.itemText(0), "None")
                widget.stage_model()
                self.assertEqual(calls, [])
            finally:
                dispose_widget(widget)
