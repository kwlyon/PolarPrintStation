"""Release checking and safe handoff without contacting GitHub or printers."""

from pathlib import Path
from subprocess import CompletedProcess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from polarprintstation.station_lock import marker_path
from polarprintstation.updates import UpdateCandidate, UpdateContext, check_update


INSTALLED = "a" * 40
AVAILABLE = "b" * 40


class UpdateTests(unittest.TestCase):
    def test_checks_configured_remote_and_resolves_exact_available_commit(self):
        replies = {
            ("status", "--porcelain", "--untracked-files=no"): "",
            ("symbolic-ref", "--short", "HEAD"): "main",
            ("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"): "github/main",
            ("config", "--get", "branch.main.remote"): "github",
            ("fetch", "--", "github"): "",
            ("rev-parse", "--verify", "@{upstream}^{commit}"): AVAILABLE,
            ("merge-base", "--is-ancestor", "HEAD", AVAILABLE): "",
            ("merge-base", "--is-ancestor", INSTALLED, AVAILABLE): "",
            ("merge-base", "--is-ancestor", AVAILABLE, AVAILABLE): "",
            ("show", f"{AVAILABLE}:pyproject.toml"): '[project]\nversion = "0.3.0"\n[tool.pytest]',
        }
        commands = []

        def run(args, **kwargs):
            command = tuple(args[3:])
            commands.append(command)
            self.assertEqual(kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
            return CompletedProcess(args, 0, replies[command], "")

        with patch("polarprintstation.updates.subprocess.run", side_effect=run):
            self.assertEqual(check_update(Path("checkout"), INSTALLED), UpdateCandidate(AVAILABLE, "0.3.0"))
            self.assertIsNone(check_update(Path("checkout"), AVAILABLE))
        self.assertEqual(commands.count(("fetch", "--", "github")), 2)

    def test_handoff_passes_pinned_revision_and_session_arguments(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            station = UpdateContext(root / "project", Path(sys.executable), root / "station",
                                    "192.168.12.0/24", demo=True)
            args = ["--data-dir", str(station.data), "--printer-network", "192.168.12.0/24"]
            with patch("polarprintstation.updates.subprocess.Popen") as spawn:
                station.handoff(UpdateCandidate(AVAILABLE, "0.3.0"))
            command = spawn.call_args.args[0]
            self.assertIn("polarprintstation.update_helper", command)
            self.assertEqual(command[command.index("--commit") + 1], AVAILABLE)
            self.assertEqual(command[command.index("--data-dir"):command.index("--commit")], args)
            self.assertTrue(spawn.call_args.kwargs["start_new_session"])
            self.assertEqual(station.install_command(AVAILABLE)[2:], [*args, "--expected-commit", AVAILABLE, "--gui-prompts"])
            self.assertEqual(station.restart_command()[1:], [*args, "--demo"])
            marker_path(station.data).touch()
            with self.assertRaisesRegex(RuntimeError, "needs recovery"):
                station.restart_command()
