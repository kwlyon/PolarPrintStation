#!/bin/sh
# Run as the desktop user. Sudo is used only for APT and new directories.
set -eu

project=/data/Applications/PolarPrintStation
backups=/data/Printing/PolarPrintStation-backups
repository=https://github.com/kwlyon/PolarPrintStation.git
channel=pi-arm64

fail() { printf '%s\n' "$*" >&2; exit 1; }
[ "$(id -u)" -ne 0 ] || fail "Run as the station's desktop user, without sudo."
. /etc/os-release
case "${ID:-}:${VERSION_CODENAME:-}:$(uname -m):$(dpkg --print-architecture)" in
    debian:trixie:aarch64:arm64|raspbian:trixie:aarch64:arm64) ;;
    *) fail "Use Raspberry Pi OS or Debian 13 Trixie with an ARM64 kernel and userland." ;;
esac

for path in /data /data/Applications "$project" /data/Printing /data/Printing/PolarPrintStation "$backups" /data/StudentProjects; do
    [ ! -L "$path" ] || fail "Refusing to use a symbolic link at $path."
done
if ! mountpoint -q /data; then
    # A declared but unavailable mount must never fall back to the root disk.
    if findmnt --fstab --mountpoint /data --noheadings >/dev/null; then
        fail "Mount the configured /data filesystem before installing."
    fi
fi

check_checkout() {
    [ "$(git -C "$project" rev-parse --show-toplevel)" = "$project" ] &&
    [ "$(git -C "$project" symbolic-ref --short HEAD)" = "$channel" ] &&
    [ "$(git -C "$project" rev-parse --abbrev-ref --symbolic-full-name '@{upstream}')" = "origin/$channel" ] &&
    [ "$(git -C "$project" config --get remote.origin.url)" = "$repository" ] ||
        fail "Existing checkout does not track the PolarPrintStation Pi channel. It was left alone."
}
if [ -e "$project/.git" ]; then
    check_checkout
fi

sudo apt-get update
sudo apt-get install -y --no-install-recommends ca-certificates git python3-venv python3-pyqt5 \
    qtwayland5 xwayland cura-engine cura xdg-user-dirs tzdata python3-numpy
command -v CuraEngine >/dev/null || fail "The cura-engine package did not provide CuraEngine."
resources=/usr/share/cura/resources
[ -r "$resources/definitions/fdmprinter.def.json" ] &&
    [ -r "$resources/definitions/fdmextruder.def.json" ] && [ -d "$resources/extruders" ] ||
    fail "The cura package did not provide its machine and extruder definition resources."

for path in /data /data/Applications; do
    if [ ! -d "$path" ]; then
        sudo mkdir -m 0755 -- "$path"
    fi
done
for path in /data/Printing "$project" /data/Printing/PolarPrintStation "$backups" /data/StudentProjects; do
    if [ ! -d "$path" ]; then
        sudo install -d -m 0700 -o "$(id -u)" -g "$(id -g)" -- "$path"
    fi
    [ -w "$path" ] || fail "The desktop user needs write access to $path."
done
printf 'Storage backing /data:\n'
findmnt --target /data --output TARGET,SOURCE,FSTYPE,OPTIONS
if [ ! -e "$project/.git" ]; then
    git clone --single-branch --branch "$channel" -- "$repository" "$project"
fi
check_checkout
exec sh "$project/scripts/install-debian.sh" "$@"
