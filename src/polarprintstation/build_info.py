"""Version and source identity for the code actually being run."""

from importlib import metadata, resources
import json
from pathlib import Path
import subprocess


def build_info():
    try:
        version = metadata.version("polarprintstation")
    except metadata.PackageNotFoundError:
        version = "development"
    resource = resources.files("polarprintstation").joinpath("_build.json")
    if resource.is_file():
        return version, json.loads(resource.read_text(encoding="utf-8"))["commit"]
    root = Path(__file__).resolve().parents[2]
    if (root / ".git").exists() and (root / "pyproject.toml").is_file():
        try:
            head = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"],
                                           text=True, timeout=2, stderr=subprocess.DEVNULL).strip()
            return version, f"{head} (working tree)"
        except (OSError, subprocess.SubprocessError):
            pass
    return version, "Unavailable for this build"
