"""Exercise backups, migrations and cutover recovery without printer access."""

from contextlib import closing
import importlib.util
from io import StringIO
from pathlib import Path
import shutil
import sqlite3
from subprocess import CalledProcessError
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from polarprintstation import migrations
from polarprintstation.commissioning import Commissioning
from polarprintstation.maintenance_check import inspect_state
from polarprintstation.protocol import Telemetry
from polarprintstation.station_lock import marker_path, station_lock
from polarprintstation.storage import Store
from polarprintstation.updates import check_update

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/debian_maintenance.py"
spec = importlib.util.spec_from_file_location("debian_maintenance", SCRIPT)
maintenance = importlib.util.module_from_spec(spec)
spec.loader.exec_module(maintenance)
checker_spec = importlib.util.spec_from_file_location("check_dependencies", SCRIPT.with_name("check_dependencies.py"))
checker = importlib.util.module_from_spec(checker_spec)
checker_spec.loader.exec_module(checker)


class DependencyTests(unittest.TestCase):
    def test_checks_reachable_metadata_only_including_inherited_qt_and_extras(self):
        with TemporaryDirectory() as candidate, TemporaryDirectory() as system:
            def write_distribution(root, name, version, *requirements):
                directory = Path(root) / f"{name.replace('-', '_')}-{version}.dist-info"
                directory.mkdir(exist_ok=True)
                (directory / "METADATA").write_text(
                    f"Name: {name}\nVersion: {version}\n"
                    + "".join(f"Requires-Dist: {requirement}\n" for requirement in requirements),
                    encoding="utf-8",
                )

            write_distribution(candidate, "PolarPrintStation", "0.4.4", "PyQt5==5.15.11",
                               'transport-fixture[http]; python_version >= "3.10"',
                               'windows-fixture; python_version < "3.10"')
            write_distribution(system, "PyQt5", "5.15.11", "PyQt5-sip>=12.15")
            write_distribution(system, "PyQt5-sip", "12.17")
            write_distribution(candidate, "transport-fixture", "1.0",
                               'requests-fixture>=2; extra == "http"',
                               'dev-fixture; extra == "dev"')
            write_distribution(candidate, "requests-fixture", "2.0", "ssl-fixture>=1")
            write_distribution(system, "ssl-fixture", "1.0", "transport-fixture")
            write_distribution(system, "apt-listchanges", "4.0", "missing-apt-fixture")
            write_distribution(system, "types-legacy-fixture", "1.0", "missing-types-fixture")
            with patch.object(sys, "path", [candidate, system, *sys.path]):
                self.assertEqual(checker.dependency_errors("PolarPrintStation"), [])
                # An invalid venv copy shadows a valid system dependency.
                write_distribution(candidate, "PyQt5-sip", "12.14")
                shutil.rmtree(Path(system) / "ssl_fixture-1.0.dist-info")
                self.assertEqual(checker.dependency_errors("PolarPrintStation"), [
                    "pyqt5 requires PyQt5-sip>=12.15, but pyqt5-sip==12.14 is installed",
                    "requests-fixture requires ssl-fixture>=1, which is missing",
                ])


class MigrationTests(unittest.TestCase):
    def test_migration_and_version_commit_together(self):
        with closing(sqlite3.connect(":memory:")) as db:
            with patch.object(migrations, "SCHEMA_VERSION", 1):
                migrations.migrate(db)
            db.execute("INSERT INTO flags VALUES ('existing', 'preserved')")
            db.commit()
            changes = {**migrations.MIGRATIONS, 2: ("ALTER TABLE flags ADD COLUMN note TEXT", "bad SQL")}
            with patch.object(migrations, "SCHEMA_VERSION", 2), patch.object(migrations, "MIGRATIONS", changes):
                with self.assertRaises(sqlite3.OperationalError):
                    migrations.migrate(db)
                self.assertEqual(migrations.schema_version(db), 1)
                self.assertEqual([row[1] for row in db.execute("PRAGMA table_info(flags)")], ["name", "value"])
                changes[2] = changes[2][:1]
                self.assertEqual(migrations.migrate(db), 2)
                self.assertEqual(migrations.migrate(db), 2)
                self.assertEqual(db.execute("SELECT value FROM flags").fetchone(), ("preserved",))
            with patch.object(migrations, "SCHEMA_VERSION", 1):
                with self.assertRaisesRegex(RuntimeError, "exceeds"):
                    migrations.migrate(db)
            self.assertEqual(migrations.schema_version(db), 2)


class MaintenanceTests(unittest.TestCase):
    def test_gui_handoff_refuses_a_changed_upstream_before_backup(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "data"
            releases = root / "releases"
            args = SimpleNamespace(action="update", rollback=False, local=False, wheelhouse=None,
                                   expected_commit="approved")
            with (patch.object(maintenance, "choose_revision", return_value=("old", "different")),
                  patch.object(maintenance, "backup_data") as backup):
                with self.assertRaisesRegex(RuntimeError, "available release changed"):
                    maintenance.update(args, data, releases, root / ".venv",
                                       releases / "rollback.json", root / "journal.json", root / "python")
                backup.assert_not_called()

    def test_gui_confirmation_still_requires_the_operator_token(self):
        prompt = "Verify all printers are idle."
        with (patch.object(maintenance, "gui_prompts", True), patch("sys.stdout", new_callable=StringIO) as log,
              patch("builtins.input", side_effect=["", "PRINTERS IDLE"])):
            with self.assertRaisesRegex(RuntimeError, "Canceled by operator"):
                maintenance.confirm(prompt, "PRINTERS IDLE")
            maintenance.confirm(prompt, "PRINTERS IDLE")
        self.assertEqual(log.getvalue().count(maintenance.GUI_PROMPT), 2)

    def test_failed_candidate_keeps_active_release_and_can_be_retried(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "data"
            database = data / maintenance.DATABASES[0]
            with closing(Store(database)) as store:
                store.set_flag("preference", "keep")
            releases = root / "releases"
            releases.mkdir()
            active = root / ".venv"
            old_python = active / "bin/python"
            old_python.parent.mkdir(parents=True)
            old_python.write_text("installed runtime", encoding="utf-8")
            journal = root / "cutover.json"
            rollback = releases / "rollback.json"
            candidate = releases / "successful" / "venv"
            args = SimpleNamespace(action="update", rollback=False, local=False, wheelhouse=None,
                                   printer_network="192.168.10.0/24")
            failure = CalledProcessError(1, ["python", "-m", "unittest", "discover"])
            with (
                patch.object(maintenance, "choose_revision", return_value=("old", "corrected")),
                patch.object(maintenance, "confirm"),
                patch.object(maintenance, "build_release", side_effect=[failure, candidate]) as build,
                patch.object(maintenance, "check_printers"),
                patch.object(maintenance, "require_clean"),
                patch.object(maintenance, "git", return_value="old"),
                patch.object(maintenance, "command") as command,
                patch.object(maintenance, "activate") as activate,
                patch.object(maintenance, "launchers"),
            ):
                with self.assertRaises(CalledProcessError):
                    maintenance.update(args, data, releases, active, rollback, journal, old_python)
                self.assertEqual(old_python.read_text(encoding="utf-8"), "installed runtime")
                self.assertFalse(journal.exists())
                self.assertFalse(rollback.exists())
                command.assert_not_called()
                activate.assert_not_called()
                failed_backup = build.call_args.args[3]
                self.assertTrue((failed_backup / "data" / maintenance.DATABASES[0]).is_file())

                maintenance.update(args, data, releases, active, rollback, journal, old_python)
                activate.assert_called_once()
                self.assertEqual(activate.call_args.args[1], {"kind": "managed", "path": str(candidate)})
                self.assertNotEqual(build.call_args.args[3], failed_backup)
                self.assertEqual(maintenance.read_json(rollback)["runtime"]["kind"], "legacy")
                self.assertFalse(journal.exists())
            with closing(Store(database)) as store:
                self.assertEqual(store.get_flag("preference"), "keep")

    @unittest.skipUnless(shutil.which("git"), "Git is required for upstream verification")
    def test_fetches_commit_without_moving_installed_checkout(self):
        with TemporaryDirectory(dir=SCRIPT.parents[1]) as directory:
            root = Path(directory)
            upstream, checkout = root / "upstream", root / "checkout"
            def git(*args):
                try:
                    return maintenance.command("git", *args, capture_output=True, text=True).stdout.strip()
                except maintenance.subprocess.CalledProcessError as error:
                    if sys.platform == "win32" and "NtCreateDirectoryObject" in error.stderr:
                        self.skipTest("The Windows sandbox blocks Git's shell subprocess")
                    self.fail(error.stderr)
            git("init", "-b", "main", upstream)
            git("-C", upstream, "config", "user.name", "Updater Test")
            git("-C", upstream, "config", "user.email", "updater@example.invalid")
            (upstream / "pyproject.toml").write_text('[project]\nversion = "0.4.4"\n', encoding="utf-8")
            git("-C", upstream, "add", "pyproject.toml")
            git("-C", upstream, "commit", "-m", "Initial release")
            production = root / "production"
            git("clone", "--no-hardlinks", upstream, production)
            git("-C", upstream, "switch", "-c", maintenance.CHANNEL)
            (upstream / "scripts").mkdir()
            (upstream / "scripts/install-raspberry-pi.sh").touch()
            git("-C", upstream, "add", "scripts")
            git("-C", upstream, "commit", "-m", "Pi release")
            git("clone", "--no-hardlinks", "--branch", maintenance.CHANNEL, upstream, checkout)
            old = git("-C", checkout, "rev-parse", "HEAD")
            production_head = git("-C", production, "rev-parse", "HEAD")
            git("-C", upstream, "commit", "--allow-empty", "-m", "Next release")
            new = git("-C", upstream, "rev-parse", "HEAD")
            git("-C", upstream, "tag", "pi-arm64-test", new)
            self.assertIsNone(check_update(production, production_head))
            self.assertEqual(check_update(checkout, old).commit, new)
            with patch.object(maintenance, "PROJECT", checkout):
                self.assertEqual(maintenance.choose_revision(False), (old, new))
                self.assertEqual(maintenance.choose_revision(True), (old, old))
                git("-C", checkout, "branch", "--set-upstream-to=origin/main", maintenance.CHANNEL)
                with self.assertRaisesRegex(RuntimeError, "must track origin/pi-arm64"):
                    maintenance.choose_revision(False)
            self.assertEqual(git("-C", checkout, "rev-parse", "HEAD"), old)

    def test_launcher_install_keeps_existing_live_entry(self):
        with TemporaryDirectory() as directory, patch.dict("os.environ", XDG_DATA_HOME=directory,
                                                           XDG_CONFIG_HOME=directory), patch.object(
                maintenance, "desktop_directory", return_value=Path(directory) / "Shop Desktop"):
            applications = Path(directory) / "applications"
            applications.mkdir()
            live = applications / "org.polarprintstation.desktop"
            live.write_text("Existing custom launcher", encoding="utf-8")
            data = Path("/data/Printing/PolarPrintStation")
            maintenance.launchers(data, maintenance.PROJECT / ".venv")
            maintenance.launchers(data, maintenance.PROJECT / ".venv")
            self.assertEqual(live.read_text(encoding="utf-8"), "Existing custom launcher")
            update = (applications / "org.polarprintstation.update.desktop").read_text(encoding="utf-8")
            self.assertIn('Name=Update PolarPrintStation', update)
            self.assertIn('Terminal=true', update)
            self.assertIn(f'"--data-dir" "{maintenance.desktop_arg(data)[1:-1]}"', update)
            autostart = Path(directory) / "autostart" / live.name
            self.assertIn(f'"--data-dir" "{maintenance.desktop_arg(data)[1:-1]}"',
                          autostart.read_text(encoding="utf-8"))
            shortcut = Path(directory) / "Shop Desktop" / live.name
            self.assertEqual(shortcut.read_text(encoding="utf-8"), autostart.read_text(encoding="utf-8"))
            if sys.platform == "linux":
                self.assertEqual(shortcut.stat().st_mode & 0o777, 0o755)

    def test_rollback_selects_only_databases_with_newer_schemas(self):
        live, demo = map(str, maintenance.DATABASES)
        record = {"schema": 1, "schemas": {live: 1}}
        self.assertEqual(maintenance.rollback_databases(record, {live: 1, demo: 1}), [])
        self.assertEqual(maintenance.rollback_databases(record, {live: 2, demo: 1}), [live])
        with self.assertRaisesRegex(RuntimeError, "No compatible snapshot"):
            maintenance.rollback_databases(record, {live: 1, demo: 2})

    def test_backup_includes_committed_wal_and_restores_only_selected_database(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "station"
            live = data / "live"
            database = live / "station.sqlite3"
            backup = root / "backup"
            store = Store(database)
            try:
                store.set_flag("preference", "before")
                (live / "commissioned.json").write_text("[]", encoding="utf-8")
                (live / "station.lock").write_text("transient", encoding="utf-8")
                (data / "custom-preferences").write_text("keep", encoding="utf-8")
                self.assertTrue(database.with_suffix(".sqlite3-wal").exists())
                self.assertEqual(maintenance.backup_data(data, backup),
                                 {str(maintenance.DATABASES[0]): migrations.SCHEMA_VERSION})
                self.assertFalse((backup / "data/live/station.lock").exists())
                self.assertEqual((backup / "data/custom-preferences").read_text(), "keep")
                store.set_flag("preference", "after")
            finally:
                store.close()
            (live / "commissioned.json").write_text("still current", encoding="utf-8")
            maintenance.restore_databases(backup, data, [str(maintenance.DATABASES[0])])
            restored = Store(database)
            try:
                self.assertEqual(restored.get_flag("preference"), "before")
                self.assertEqual((live / "commissioned.json").read_text(), "still current")
            finally:
                restored.close()

    def test_active_queue_refuses_even_if_printer_client_would_fail(self):
        with TemporaryDirectory() as directory:
            data = Path(directory)
            store = Store(data / maintenance.DATABASES[0])
            try:
                job = store.add_job("part.stl", data / "part.stl", "", "200 Center")
                store.reserve(job.id, "printer")
            finally:
                store.close()
            with patch.object(maintenance.subprocess, "run") as network:
                with self.assertRaisesRegex(RuntimeError, "active work"):
                    maintenance.check_printers(Path("missing-python"), data, "192.168.10.0/24")
                network.assert_not_called()

    def test_network_timeout_cannot_override_known_print(self):
        with TemporaryDirectory() as directory:
            with patch.object(maintenance.subprocess, "run",
                              side_effect=maintenance.subprocess.TimeoutExpired(
                                  "probe", 45, output=b"ACTIVE PRINT DETECTED\n")):
                with self.assertRaisesRegex(RuntimeError, "active work"):
                    maintenance.check_printers(Path("fixture"), Path(directory), "192.168.10.0/24")

    def test_idle_requires_measured_status_and_matching_identity(self):
        record = Commissioning("SERIAL", "17.10.11", (0, "ready"), (6, "complete"),
                               (), None, None, None, frozenset())
        rules = {("serial", "17.10.11"): record}
        ready = Telemetry.parse({"status": 0, "progress": "Ready", "file": None})
        self.assertEqual(inspect_state(ready, ("SERIAL", "17.10.11"), "SERIAL", rules), "idle")
        self.assertEqual(inspect_state(ready, ("OTHER", "17.10.11"), "SERIAL", rules), "unknown")
        blank = Telemetry.parse({"status": 0, "progress": "", "file": None})
        blank_rules = {("serial", "17.10.11"): Commissioning.from_record(
            {"serial": "SERIAL", "firmware": "17.10.11", "ready": [0, ""]})}
        self.assertEqual(inspect_state(blank, ("SERIAL", "17.10.11"), "SERIAL", blank_rules), "unknown")
        self.assertEqual(inspect_state(blank, ("SERIAL", "17.10.11"), "SERIAL", blank_rules,
                                       print_enabled=True), "idle")
        active = Telemetry.parse({"status": 4, "progress": "Paused"})
        self.assertEqual(inspect_state(active, None, "SERIAL", {}), "active")

    def test_legacy_cutover_recovers_environment_and_journal(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            link = root / ".venv"
            link.mkdir()
            (link / "legacy").touch()
            parked = root / "legacy"
            runtime = root / "candidate"
            (runtime / "bin").mkdir(parents=True)
            (runtime / "bin/python").touch()
            previous = {"kind": "legacy", "path": str(parked)}
            try:
                maintenance.activate(link, {"kind": "managed", "path": str(runtime)}, parked)
            except OSError as error:
                if sys.platform != "win32" or getattr(error, "winerror", None) != 1314:
                    raise
                self.skipTest("Creating directory symlinks requires Windows Developer Mode")
            self.assertEqual(link.resolve(), runtime.resolve())
            journal = root / "journal.json"
            rollback = root / "rollback.json"
            tx = {"previous": previous, "backup": str(root / "backup"), "legacy": str(parked),
                  "db_restore": [], "previous_rollback": {"previous": "checkpoint"}}
            maintenance.save_json(journal, tx)
            maintenance.restore_transaction(journal, root, link, rollback, tx)
            self.assertFalse(journal.exists())
            self.assertFalse(link.is_symlink())
            self.assertTrue((link / "legacy").exists())
            self.assertFalse(parked.exists())
            self.assertEqual(maintenance.read_json(rollback), {"previous": "checkpoint"})

    @unittest.skipUnless(sys.platform == "linux", "Debian uses flock")
    def test_station_lock_and_interruption_marker_block_startup(self):
        with TemporaryDirectory() as directory:
            data = Path(directory) / "data"
            with station_lock(data):
                with self.assertRaisesRegex(RuntimeError, "Close PolarPrintStation"):
                    with station_lock(data, exclusive=True):
                        self.fail("An update acquired an exclusive lock while the GUI held a shared lock")
            marker_path(data).touch()
            with self.assertRaisesRegex(RuntimeError, "interrupted update"):
                with station_lock(data):
                    self.fail("The GUI opened with an incomplete update")
