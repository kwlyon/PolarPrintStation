"""Discover the configured upstream and hand an approved update to Debian."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import sys

from .station_lock import marker_path

GUI_PROMPT = "POLARPRINTSTATION_CONFIRM "


@dataclass(frozen=True)
class UpdateCandidate:
    commit: str
    version: str


@dataclass(frozen=True)
class UpdateContext:
    project: Path
    python: Path
    data: Path
    network: str
    demo: bool = False

    @classmethod
    def installed(cls, data, network, demo, *, prefix=None):
        if sys.platform != "linux":
            return None
        runtime = Path(prefix or sys.prefix).resolve()
        releases = runtime.parent.parent
        if runtime.name != "venv" or releases.name != ".station-releases":
            return None
        project = releases.parent
        python = runtime / "bin/python"
        if not python.is_file() or not (project / "scripts/update-debian.sh").is_file():
            return None
        return cls(project, python, data, str(network), demo)

    def install_command(self, target):
        return ["sh", str(self.project / "scripts/update-debian.sh"),
                "--data-dir", str(self.data), "--printer-network", self.network,
                "--expected-commit", target, "--gui-prompts"]

    def restart_command(self):
        if marker_path(self.data).exists():
            raise RuntimeError("Interrupted cutover needs recovery before the station can restart. "
                               "Run scripts/update-debian.sh --recover.")
        executable = self.project / ".venv/bin/polarprintstation"
        command = [str(executable), "--data-dir", str(self.data), "--printer-network", self.network]
        return [*command, "--demo"] if self.demo else command

    def handoff(self, candidate):
        return subprocess.Popen(
            [str(self.python), "-m", "polarprintstation.update_helper",
             "--project", str(self.project), "--data-dir", str(self.data), "--printer-network", self.network,
             "--commit", candidate.commit, "--parent-pid", str(os.getpid()), *(["--demo"] if self.demo else [])],
            cwd=self.project, env={key: value for key, value in os.environ.items() if key != "PYTHONPATH"},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def check_update(project, installed_commit):
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", installed_commit):
        raise RuntimeError("The installed build does not have a recorded Git commit.")

    def git(*args):
        result = subprocess.run(
            ["git", "-C", str(project), *args], timeout=60, capture_output=True, text=True,
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
        )
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "Git could not verify update history.")
        return result.stdout.strip()

    if git("status", "--porcelain", "--untracked-files=no"):
        raise RuntimeError("The checkout has tracked changes. Commit or stash them before updating.")
    branch = git("symbolic-ref", "--short", "HEAD")
    try:
        git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
        remote = git("config", "--get", f"branch.{branch}.remote")
    except RuntimeError as error:
        raise RuntimeError("This checkout has no configured Git upstream.") from error
    git("fetch", "--", remote)
    target = git("rev-parse", "--verify", "@{upstream}^{commit}")
    try:
        git("merge-base", "--is-ancestor", "HEAD", target)
        git("merge-base", "--is-ancestor", installed_commit, target)
    except RuntimeError as error:
        raise RuntimeError("The upstream is behind or has diverged from the station. Resolve Git history before updating.") from error
    if target == installed_commit:
        return None
    project_table = git("show", f"{target}:pyproject.toml").partition("[project]")[2].split("\n[", 1)[0]
    version = re.search(r'^\s*version\s*=\s*"([^"]+)"', project_table, flags=re.MULTILINE)
    return UpdateCandidate(target, version[1] if version else "version unavailable")
