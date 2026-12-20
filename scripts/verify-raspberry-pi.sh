#!/bin/sh
# Run only in the disposable ARM64 Debian Trixie CI container.
set -eu
test -f /.dockerenv
test "$(dpkg --print-architecture)" = arm64

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends ca-certificates fonts-dejavu-core git sudo python3 tzdata
useradd -m station
printf 'station ALL=(ALL) NOPASSWD: ALL\n' > /etc/sudoers.d/station-ci
chmod 0440 /etc/sudoers.d/station-ci
git config --global --add safe.directory /checkout
git init --bare -b main /tmp/station-origin.git
git -C /checkout push /tmp/station-origin.git \
    pi-arm64-v0.4.4-r1:refs/heads/pi-arm64 v0.4.4:refs/heads/main
git --git-dir=/tmp/station-origin.git tag pi-arm64-test refs/heads/pi-arm64
chown -R station:station /tmp/station-origin.git
git config --global --add safe.directory /tmp/station-origin.git
git config --system url.file:///tmp/station-origin.git.insteadOf https://github.com/kwlyon/PolarPrintStation.git

# Replicate the Raspberry Pi OS report with bad inherited metadata before installing r1.
python3 - <<'PY'
from pathlib import Path
import site

root = next(Path(path) for path in site.getsitepackages() if path.startswith("/usr/local/"))
for name in ("pi-ci-apt-listchanges", "types-pi-ci"):
    dist_info = root / f"{name.replace('-', '_')}-1.0.dist-info"
    dist_info.mkdir(parents=True)
    (dist_info / "METADATA").write_text(
        f"Name: {name}\nVersion: 1.0\nRequires-Dist: pi-ci-missing\n", encoding="utf-8")
PY
project=/data/Applications/PolarPrintStation
if sudo -u station -H sh /checkout/scripts/install-raspberry-pi.sh >/tmp/pi-r1.log 2>&1; then
    echo "Expected r1 to stop on unrelated system metadata" >&2
    exit 1
fi
if ! grep -Ei 'pi.ci.apt.listchanges.*pi.ci.missing|types.pi.ci.*pi.ci.missing' /tmp/pi-r1.log; then
    cat /tmp/pi-r1.log >&2
    exit 1
fi
test ! -e "$project/.venv"
test ! -L "$project/.venv"
test -n "$(find "$project/.station-releases" -name venv -print -quit)"

git -C /checkout push /tmp/station-origin.git HEAD:refs/heads/pi-arm64
sudo -u station -H git -C "$project" fetch origin pi-arm64
sudo -u station -H git -C "$project" merge --ff-only origin/pi-arm64
sudo -u station -H sh -c 'mkdir -p "$HOME/.config" "$HOME/Shop Desktop"
    printf "XDG_DESKTOP_DIR=\"\$HOME/Shop Desktop\"\n" > "$HOME/.config/user-dirs.dirs"'
sudo -u station -H sh /checkout/scripts/install-raspberry-pi.sh

sudo -u station -H env QT_QPA_PLATFORM=offscreen sh -eu <<'STATION'
cd /data/Applications/PolarPrintStation
data=/data/Printing/PolarPrintStation
initial=$(git rev-parse HEAD)
python=.venv/bin/python
test -L .venv
test -f "$HOME/.config/autostart/org.polarprintstation.desktop"
test -f "$HOME/.local/share/applications/org.polarprintstation.desktop"
test -x "$HOME/Shop Desktop/org.polarprintstation.desktop"
command -v CuraEngine

"$python" - <<'PY'
from platform import machine
from PyQt5.QtCore import PYQT_VERSION_STR, qVersion
from PyQt5.QtWidgets import QApplication

app = QApplication(["qt-runtime-probe", "-style", "Fusion"])
print(f"Qt regression runtime: {machine()}, PyQt {PYQT_VERSION_STR}, Qt {qVersion()}, {app.platformName()}")
PY

# Run the reported GUI case alone, in discovery order, and in a fresh full process.
# The installer above and the transactional update below also run full discovery.
PYTHONPATH=tests "$python" -X faulthandler -m unittest -v test_gui.GuiTest.test_dashboard_detail_and_queue_in_demo
PYTHONPATH=tests "$python" -X faulthandler -m unittest -v test_email_notifications test_gui
"$python" -X faulthandler -m unittest discover -s tests -v

# Exercise the installed raster GUI in demo mode.
code=0
timeout 6s .venv/bin/polarprintstation --demo --data-dir "$data" || code=$?
test "$code" -eq 124
test -f "$data/demo/station.sqlite3"

"$python" - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from polarprintstation.cura_profiles import automatic_cura_profile
from polarprintstation.mesh import Mesh, write_stl
from polarprintstation.model_profiles import NativeSlicingProfile
from polarprintstation.slicing import SliceSettings, cura_diagnostics, run_cura

# A closed 10 mm cube and a distro-provided profile for an export-only smoke test.
vertices = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0),
            (0, 0, 10), (10, 0, 10), (10, 10, 10), (0, 10, 10)]
faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
         (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
mesh = Mesh(tuple(tuple(vertices[i] for i in triangle) for a, b, c, d in faces
                  for triangle in ((a, b, c), (a, c, d))))
resources = Path("/usr/share/cura/resources")
print(cura_diagnostics("CuraEngine"))
with TemporaryDirectory() as tmp:
    model = Path(tmp) / "box.stl"
    output = Path(tmp) / "box.gcode"
    write_stl(model, mesh)
    preview = run_cura("CuraEngine", resources / "definitions/ultimaker2.def.json",
                       model, output, SliceSettings(),
                       resources / "extruders/ultimaker2_extruder_0.def.json")
    assert output.stat().st_size > 0 and preview.layers and preview.travel
    for firmware, config in (
        ("17.10.11", None),
        ("1.4.01", "layerThickness=200\ninitialLayerThickness=300\n"
                  "filamentDiameter=1750\nextrusionWidth=400\nautoCenter=0\nposx=0\nposy=0\n"),
    ):
        native = NativeSlicingProfile("fixture", "fixture", firmware, "200 Center", "200center.cfg", 190, 140)
        definition, extruder = automatic_cura_profile(native, config).write_definitions(Path(tmp))
        result = run_cura("CuraEngine", definition, model, output, SliceSettings(), extruder)
        assert result.layers and "EXPERIMENTAL PREVIEW ONLY" in output.read_text(encoding="utf-8")
PY

git clone --single-branch --branch main /tmp/station-origin.git /tmp/production
git clone --single-branch --branch pi-arm64 /tmp/station-origin.git /tmp/candidate
git -C /tmp/candidate -c user.name=CI -c user.email=ci@example.invalid commit --allow-empty -m 'Test Pi update'
git -C /tmp/candidate push origin pi-arm64
target=$(git -C /tmp/candidate rev-parse HEAD)
production=$(git -C /tmp/production rev-parse HEAD)

"$python" - "$production" "$initial" "$target" <<'PY'
from pathlib import Path
import sys
from polarprintstation.updates import check_update, UpdateContext

production, installed, target = sys.argv[1:]
assert check_update(Path("/tmp/production"), production) is None
context = UpdateContext.installed(Path("/data/Printing/PolarPrintStation"), "192.168.10.0/24", True)
assert context is not None
assert check_update(context.project, installed).commit == target
assert context.restart_command()[-1] == "--demo"
PY

wrapper="$HOME/.local/share/PolarPrintStation/launch.py"
mkdir -p "$(dirname "$wrapper")"
touch "$wrapper"
for entry in "$HOME/.local/share/applications" "$HOME/.config/autostart" "$HOME/Shop Desktop"; do
    printf '[Desktop Entry]\nType=Application\nName=Shop station\nIcon=custom-icon\nExec=python3 "%s"\n' \
        "$wrapper" > "$entry/org.polarprintstation.desktop"
done
printf 'UPDATE\n' | sh scripts/update-debian.sh --expected-commit "$target" --gui-prompts
test "$(git rev-parse HEAD)" = "$target"
test "$("$python" -c 'from polarprintstation.build_info import build_info; print(build_info()[1])')" = "$target"
code=0
timeout 6s .venv/bin/polarprintstation --data-dir "$data" || code=$?
test "$code" -eq 124
for entry in "$HOME/.local/share/applications" "$HOME/.config/autostart" "$HOME/Shop Desktop"; do
    grep -F "/data/Applications/PolarPrintStation/.venv/bin/polarprintstation" "$entry/org.polarprintstation.desktop"
    grep -Fx "Icon=custom-icon" "$entry/org.polarprintstation.desktop"
done
test -x "$HOME/Shop Desktop/org.polarprintstation.desktop"
test -f "$wrapper"
printf 'ROLLBACK\n' | sh scripts/update-debian.sh --rollback
test "$("$python" -c 'from polarprintstation.build_info import build_info; print(build_info()[1])')" = "$initial"
test -f "$data/demo/station.sqlite3"
test -n "$(find "$data-backups" -name station.sqlite3 -print -quit)"
STATION
