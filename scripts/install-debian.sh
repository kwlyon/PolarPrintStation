#!/bin/sh
set -eu

project_dir=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
cd "$project_dir"
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install .

# The desktop menu points at this checkout. The launcher resolves its virtual environment.
application_dir="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$application_dir"
.venv/bin/python - "$project_dir" "$application_dir" <<'PY'
from pathlib import Path
import sys

project, applications = map(Path, sys.argv[1:])
launcher = applications / "org.polarprintstation.desktop"
executable = str(project / ".venv/bin/polarprintstation")
executable = executable.replace("\\", "\\\\\\\\").replace('"', '\\\\"').replace('\x60', '\\\\\x60').replace('$', '\\\\$').replace('%', '%%')
desktop = (project / "scripts/org.polarprintstation.desktop").read_text(encoding="utf-8")
launcher.write_text(desktop.replace("@LAUNCHER@", executable), encoding="utf-8")
print(f"Desktop launcher installed at {launcher}")
PY
printf '%s\n' 'Start the demo with .venv/bin/polarprintstation --demo'
