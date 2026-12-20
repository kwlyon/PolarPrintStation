from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from polarprintstation.desktop_launchers import migrate_temporary_launchers


class DesktopLauncherTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        home = Path(stack.enter_context(TemporaryDirectory()))
        self.project = home / "station"
        self.link = self.project / ".venv"
        self.runtime = self.project / ".station-releases/new/venv"
        self.previous = self.project / ".station-releases/old/venv"
        self.active = self.runtime
        self.data = home / "persistent data"
        self.data.mkdir()
        self.sentinel = self.data / "station.sqlite3"
        self.sentinel.write_bytes(b"station data")
        self.wrapper = home / ".local/share/PolarPrintStation/launch.py"
        self.wrapper.parent.mkdir(parents=True)
        self.wrapper.touch()
        desktop, config, data_home = home / "Desktop", home / "config", home / "xdg"
        self.entries = [desktop / "PolarPrintStation.desktop", config / "autostart/org.polarprintstation.desktop",
                        data_home / "applications/org.polarprintstation.desktop"]
        self.content = f'[Desktop Entry]\nName=My print station\nIcon=my-icon\nExec=/usr/bin/python3 "{self.wrapper}"\n'
        for entry in self.entries:
            entry.parent.mkdir(parents=True)
            entry.write_text(self.content, encoding="utf-8")
        self.unrelated = desktop / "other.desktop"
        self.unrelated.write_text(self.content.replace(str(self.wrapper), str(home / "other.py")), encoding="utf-8")
        self.standard = self.link / "bin/polarprintstation"
        self.standard.parent.mkdir(parents=True)
        self.standard.touch()
        # The Windows test environment need not grant permission to create symlinks.
        resolve, is_symlink = Path.resolve, Path.is_symlink
        stack.enter_context(patch.object(Path, "is_symlink", lambda path: path == self.link or is_symlink(path)))
        stack.enter_context(patch.object(Path, "resolve", lambda path: self.active if path == self.link else resolve(path)))
        stack.enter_context(patch.object(Path, "home", return_value=home))
        stack.enter_context(patch.dict(os.environ, XDG_DATA_HOME=str(data_home), XDG_CONFIG_HOME=str(config)))
        stack.enter_context(patch("polarprintstation.desktop_launchers.desktop_directory", return_value=desktop))

    def migrate(self):
        return migrate_temporary_launchers(self.project, self.runtime, self.data, "192.168.10.0/24")

    def test_preserves_customizations_and_is_repeatable(self):
        self.entries[0].write_text(self.content.rstrip() + ' --demo\n', encoding="utf-8")
        self.assertEqual(set(self.migrate()), set(self.entries))
        for entry in self.entries:
            content = entry.read_text(encoding="utf-8")
            self.assertIn(str(self.standard).replace("\\", "\\\\\\\\"), content)
            self.assertIn("Icon=my-icon", content)
            self.assertNotIn("launch.py", content)
        self.assertIn("--demo", self.entries[0].read_text(encoding="utf-8"))
        self.assertEqual(self.migrate(), ())
        self.assertTrue(self.wrapper.is_file())
        self.assertIn("other.py", self.unrelated.read_text(encoding="utf-8"))
        self.assertEqual(self.sentinel.read_bytes(), b"station data")

    def test_failed_activation_and_rollback_leave_working_launch_paths(self):
        self.active = self.previous
        self.assertEqual(self.migrate(), ())
        self.assertTrue(all(entry.read_text(encoding="utf-8") == self.content for entry in self.entries))
        self.active = self.runtime
        replace = Path.replace

        def refuse_desktop(source, target):
            if target == self.entries[0]:
                raise PermissionError("fixture")
            return replace(source, target)

        with patch.object(Path, "replace", refuse_desktop):
            with self.assertRaises(PermissionError):
                self.migrate()
        self.active = self.previous
        self.assertEqual(self.migrate(), ())
        self.assertTrue(self.wrapper.is_file())
        self.assertTrue(self.standard.is_file())
        self.assertEqual(self.entries[0].read_text(encoding="utf-8"), self.content)
        self.active = self.runtime
        self.assertEqual(self.migrate(), (self.entries[0],))
