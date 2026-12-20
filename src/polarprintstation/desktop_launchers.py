"""Migrate desktop entries from the temporary Pi wrapper to the managed runtime."""

import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
from tempfile import NamedTemporaryFile


def desktop_arg(value):
    value = str(value).replace("\\", "\\\\\\\\").replace("%", "%%")
    for char in ('"', "`", "$"):
        value = value.replace(char, "\\\\" + char)
    return '"' + value + '"'


def desktop_directory():
    lookup = shutil.which("xdg-user-dir")
    if lookup:
        result = subprocess.run([lookup, "DESKTOP"], capture_output=True, text=True, timeout=5)
        desktop = Path(result.stdout.strip())
        if result.returncode == 0 and desktop.is_absolute() and desktop != Path.home():
            return desktop
    return Path.home() / "Desktop"


def _rewrite(content, temporary, executable, data, network):
    lines = content.splitlines(keepends=True)
    if "[Desktop Entry]" not in content.splitlines():
        return content
    start = next(i for i, line in enumerate(lines) if line.rstrip() == "[Desktop Entry]")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("[")), len(lines))
    for i in range(start + 1, end):
        if not lines[i].startswith("Exec="):
            continue
        try:
            words = shlex.split(lines[i][5:])
        except ValueError:
            return content
        if words and words[0] == str(temporary):
            forwarded = words[1:]
        elif (len(words) >= 2 and words[1] == str(temporary)
              and re.fullmatch(r"python(?:3(?:\.\d+)?)?", Path(words[0]).name)):
            forwarded = words[2:]
        else:
            return content
        # The wrapper may accept its own flags. Preserve explicit station settings.
        remaining = iter(forwarded)
        options = {}
        for option in remaining:
            if option == "--demo":
                options[option] = None
                continue
            key, equals, value = option.partition("=")
            if key not in {"--data-dir", "--printer-network", "--import-printers"}:
                return content
            if not equals:
                value = next(remaining, "")
            if not value or value.startswith("--"):
                return content
            options[key] = value
        options.setdefault("--data-dir", str(data))
        options.setdefault("--printer-network", str(network))
        argv = [executable]
        for option, value in options.items():
            argv.append(option)
            if value is not None:
                argv.append(value)
        newline = "\r\n" if lines[i].endswith("\r\n") else "\n" if lines[i].endswith("\n") else ""
        lines[i] = "Exec=" + " ".join(map(desktop_arg, argv)) + newline
        for j in range(start + 1, end):
            if lines[j].startswith("TryExec=") and lines[j][8:].strip().strip('"') == str(temporary):
                ending = lines[j][len(lines[j].rstrip("\r\n")):]
                lines[j] = f"TryExec={executable}{ending}"
        return "".join(lines)
    return content


def migrate_temporary_launchers(project, runtime, data, network):
    link = project / ".venv"
    executable = link / "bin/polarprintstation"
    if not link.is_symlink() or link.resolve() != runtime.resolve() or not executable.is_file():
        return ()
    home = Path.home()
    temporary = home / ".local/share/PolarPrintStation/launch.py"
    applications = Path(os.environ.get("XDG_DATA_HOME", home / ".local/share")) / "applications"
    autostart = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config")) / "autostart"
    changed = []
    for folder in dict.fromkeys((applications, autostart, desktop_directory())):
        for entry in folder.glob("*.desktop"):
            if entry.is_symlink() or not entry.is_file():
                continue
            with entry.open(encoding="utf-8", errors="surrogateescape", newline="") as stream:
                original = stream.read()
            revised = _rewrite(original, temporary, executable, data, network)
            if revised == original:
                continue
            staged = None
            try:
                with NamedTemporaryFile(mode="w", encoding="utf-8", errors="surrogateescape", newline="",
                                        dir=folder, prefix="." + entry.name, delete=False) as stream:
                    staged = Path(stream.name)
                    stream.write(revised)
                    stream.flush()
                    os.fsync(stream.fileno())
                staged.chmod(stat.S_IMODE(entry.stat().st_mode))
                staged.replace(entry)
                changed.append(entry)
            finally:
                if staged is not None:
                    staged.unlink(missing_ok=True)
    return tuple(changed)
