"""Manage versioned Debian releases and recover an interrupted cutover."""

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
import platform
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from uuid import uuid4

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))
from polarprintstation.station_lock import marker_path, station_lock
from polarprintstation.updates import GUI_PROMPT

MOUNT = Path("/data")
CHANNEL = "pi-arm64"
DATABASES = tuple(Path(profile) / "station.sqlite3" for profile in ("live", "demo"))
gui_prompts = False


def command(*args, **options):
    return subprocess.run(args, check=True, **options)


def sync_directory(path):
    if sys.platform == "linux":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def save_json(path, value):
    if value is None:
        path.unlink(missing_ok=True)
    else:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         delete=False) as stream:
            json.dump(value, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        Path(stream.name).replace(path)
    sync_directory(path.parent)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def snapshot_sqlite(source, target):
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=5)) as original:
        with closing(sqlite3.connect(target)) as copy:
            original.backup(copy)
            if copy.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise RuntimeError(f"SQLite integrity check failed for {source}")
            return copy.execute("PRAGMA user_version").fetchone()[0]


def database_versions(data):
    versions = {}
    for relative in DATABASES:
        source = data / relative
        if source.is_file():
            with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
                versions[str(relative)] = db.execute("PRAGMA user_version").fetchone()[0]
    return versions


def backup_data(data, destination):
    databases = {data / relative for relative in DATABASES}

    def ignore(directory, entries):
        omitted = set()
        for source in databases:
            if source.parent == Path(directory):
                omitted.update((source.name, source.name + "-wal", source.name + "-shm", "station.lock"))
        return omitted.intersection(entries)

    destination.mkdir(mode=0o700)
    print(f"Backing up {data} ...", flush=True)
    files = destination / "data"
    shutil.copytree(data, files, symlinks=True, ignore=ignore)
    versions = {}
    for source in databases:
        if source.is_file():
            relative = source.relative_to(data)
            target = files / relative
            versions[str(relative)] = snapshot_sqlite(source, target)
            shutil.copymode(source, target)
    if sys.platform == "linux":
        for directory, _, entries in os.walk(files, topdown=False):
            folder = Path(directory)
            for name in entries:
                file = folder / name
                if not file.is_symlink() and file.is_file():
                    with file.open("rb") as stream:
                        os.fsync(stream.fileno())
            sync_directory(folder)
    save_json(destination / "schemas.json", versions)
    sync_directory(destination.parent)
    print(f"Application data backed up at {destination}", flush=True)
    return versions


def restore_databases(backup, data, selected):
    """Replace only affected databases, while holding both maintenance locks."""
    for relative in DATABASES:
        if str(relative) not in selected:
            continue
        original = backup / "data" / relative
        target = data / relative
        if not original.is_file():
            raise RuntimeError(f"Database backup missing: {original}")
        with tempfile.TemporaryDirectory(prefix=".restore-", dir=target.parent) as temp:
            restored = Path(temp) / target.name
            snapshot_sqlite(original, restored)
            with restored.open("r+b") as file:
                os.fsync(file.fileno())
            shutil.copymode(original, restored)
            for suffix in ("-wal", "-shm", "-journal"):
                target.with_name(target.name + suffix).unlink(missing_ok=True)
            restored.replace(target)
            sync_directory(target.parent)


def confirm(prompt, token):
    if gui_prompts:
        print(GUI_PROMPT + json.dumps({"prompt": prompt, "token": token}), flush=True)
    else:
        print(f"{prompt}\nType {token} to continue: ", end="", flush=True)
    try:
        response = input()
    except EOFError as error:
        raise RuntimeError("An interactive operator terminal is required.") from error
    if response != token:
        raise RuntimeError("Canceled by operator.")


def check_gui_processes():
    """Catch direct launches outside the deployed data directory as well."""
    uid = os.getuid()
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            if proc.stat().st_uid != uid:
                continue
            args = (proc / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if any(Path(os.fsdecode(arg)).name == "polarprintstation" for arg in args[:2]) or (
                b"-m" in args and b"polarprintstation.app" in args):
            raise RuntimeError(f"PolarPrintStation is running (PID {proc.name}). Close it before maintenance.")


def maintenance_env():
    return dict(os.environ, PYTHONPATH=str(PROJECT / "src"), PYTHONNOUSERSITE="1")


@contextmanager
def legacy_locks(python, data):
    if not python.is_file():
        if any((data / name / "station.lock").exists() for name in ("live", "demo")):
            raise RuntimeError("Cannot check the existing Qt lock without a station Python. Verify the GUI is closed.")
        yield
        return
    process = subprocess.Popen(
        [python, "-m", "polarprintstation.maintenance_check", "lock", data],
        env=maintenance_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        import select
        if not select.select([process.stdout], [], [], 15)[0]:
            raise RuntimeError("The station lock helper did not respond.")
        response = process.stdout.readline().strip()
        if response != "LOCKED":
            raise RuntimeError(f"Could not lock both station profiles ({response or 'Qt lock helper failed'}).")
        yield
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        process.stdout.close()


def check_printers(python, data, network):
    # Known queue activity is checked independently of network dependencies and timeouts.
    if (data / DATABASES[0]).is_file():
        from polarprintstation.maintenance_check import BUSY_JOBS
        path = data / DATABASES[0]
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
                busy = db.execute("SELECT id, state FROM jobs WHERE state IN (?,?,?,?)", BUSY_JOBS).fetchall()
        except sqlite3.Error as error:
            busy = []
            print(f"Cannot inspect the queue: {error}", flush=True)
        if busy:
            summary = ", ".join(f"{job} ({state})" for job, state in busy)
            raise RuntimeError(f"The queue records active work: {summary}")
    try:
        result = subprocess.run([python, "-u", "-m", "polarprintstation.maintenance_check",
                                 "check", data, network],
                                env=maintenance_env(), timeout=45, text=True, capture_output=True)
        output, code = result.stdout, result.returncode
    except subprocess.TimeoutExpired as error:
        output, code = (error.stdout or b"").decode(errors="replace"), 4
    if output:
        print(output.rstrip(), flush=True)
    if code == 3 or "ACTIVE PRINT DETECTED" in output.splitlines():
        raise RuntimeError("A printer or queue reports active work. Wait for it to finish.")
    if code != 0:
        confirm("Printer status is unresolved. Check all printers in person, including any paused jobs.",
                "PRINTERS IDLE")


def git(*args):
    return command("git", "-C", PROJECT, *args, capture_output=True, text=True, timeout=120).stdout.strip()


def require_clean():
    if git("status", "--porcelain", "--untracked-files=no"):
        raise RuntimeError("The checkout has tracked changes. Commit or stash them first.")


def require_pi_platform():
    os_release = platform.freedesktop_os_release()
    if (platform.machine() != "aarch64" or os_release.get("VERSION_CODENAME") != "trixie"
            or os_release.get("ID") not in {"debian", "raspbian"}
            or command("dpkg", "--print-architecture", capture_output=True, text=True).stdout.strip() != "arm64"):
        raise RuntimeError("This channel requires 64-bit Raspberry Pi OS or Debian 13 (Trixie) on ARM64.")


def require_pi_channel():
    if (git("symbolic-ref", "--short", "HEAD") != CHANNEL
            or git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}") != f"origin/{CHANNEL}"
            or git("config", "--get", f"branch.{CHANNEL}.remote") != "origin"
            or git("config", "--get", f"branch.{CHANNEL}.merge") != f"refs/heads/{CHANNEL}"):
        raise RuntimeError(f"The Pi installation must track origin/{CHANNEL}.")


def require_pi_storage():
    if MOUNT.resolve() != MOUNT or not MOUNT.is_dir():
        raise RuntimeError("Set up /data with the Pi installer first.")
    if subprocess.run(["mountpoint", "-q", "--", MOUNT], timeout=5).returncode == 0:
        return
    result = subprocess.run(["findmnt", "--fstab", "--mountpoint", MOUNT, "--noheadings"],
                            capture_output=True, text=True, timeout=5)
    if result.returncode != 1 or result.stderr:
        raise RuntimeError("The /data mount is configured or could not be checked. Mount it before continuing.")
    backing = command("findmnt", "--target", MOUNT, "--noheadings", "--raw", "--output", "TARGET",
                      capture_output=True, text=True, timeout=5)
    if backing.stdout.strip() != "/":
        raise RuntimeError("/data must be on the root filesystem or mounted directly.")


def choose_revision(local):
    require_clean()
    require_pi_channel()
    head = git("rev-parse", "HEAD")
    if local:
        print("Using the committed local checkout.", flush=True)
        target = head
    else:
        command("git", "-C", PROJECT, "fetch", "--", "origin", timeout=120)
        target = git("rev-parse", "--verify", f"refs/remotes/origin/{CHANNEL}^{{commit}}")
    if target != head:
        try:
            git("merge-base", "--is-ancestor", head, target)
        except subprocess.CalledProcessError as error:
            raise RuntimeError("The upstream is behind or has diverged. Resolve the branch manually first.") from error
    git("cat-file", "-e", f"{target}:scripts/install-raspberry-pi.sh")
    return head, target


def build_release(release, revision, wheelhouse, backup):
    release.mkdir(mode=0o700)
    runtime = release / "venv"
    # Trixie's ARM64 system PyQt5 provides the exact binding pinned by the application.
    command(sys.executable, "-m", "venv", "--system-site-packages", runtime, timeout=180)
    python = runtime / "bin/python"
    with tempfile.TemporaryDirectory(prefix="build-", dir=release) as directory:
        source = Path(directory)
        archive = source / "source.tar"
        command("git", "-C", PROJECT, "archive", "--format=tar", "-o", archive, revision, timeout=120)
        with tarfile.open(archive) as tar:
            tar.extractall(source, filter="data")
        build = source / "src/polarprintstation/_build.json"
        save_json(build, {"commit": revision})
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONNOUSERSITE="1")
        env.pop("PYTHONPATH", None)
        flags = ["--no-index", "--find-links", str(wheelhouse)] if wheelhouse else []
        command(python, "-m", "pip", "install", *flags, source, "packaging", env=env, timeout=900)
        command(python, source / "scripts/check_dependencies.py", env=env, timeout=120)
        command(python, "-c", "import PyQt5.QtWidgets, requests, socketio, engineio", env=env, timeout=30)
        command(python, "-X", "faulthandler", "-m", "unittest", "discover", "-s", source / "tests", "-v",
                cwd=source, env=env, timeout=240)
        samples = []
        for relative in DATABASES:
            original = backup / "data" / relative
            if original.is_file():
                sample = source / relative
                sample.parent.mkdir(exist_ok=True)
                shutil.copy2(original, sample)
                samples.append(sample)
        command(python, "-m", "polarprintstation.migrations", *samples, env=env, timeout=120)
        schema = command(python, "-c", "from polarprintstation.migrations import SCHEMA_VERSION; print(SCHEMA_VERSION)",
                         env=env, text=True, capture_output=True, timeout=30).stdout
    save_json(release / "release.json", {"commit": revision, "schema": int(schema)})
    return runtime


def active_runtime(link, legacy_slot):
    if link.is_symlink():
        target = link.resolve(strict=True)
        if not target.is_relative_to(PROJECT / ".station-releases") or not (target / "bin/python").exists():
            raise RuntimeError(f"Unexpected managed virtual environment target: {target}")
        return {"kind": "managed", "path": str(target)}
    if link.is_dir() and (link / "bin/python").exists():
        return {"kind": "legacy", "path": str(legacy_slot)}
    if link.exists():
        raise RuntimeError(f"Unexpected virtual environment at {link}")
    return {"kind": "absent"}


def activate(link, desired, legacy):
    kind = desired["kind"]
    if kind == "legacy":
        saved = Path(desired["path"])
        if saved.is_dir():
            if link.is_symlink():
                link.unlink()
            saved.rename(link)
        elif not link.is_dir() or link.is_symlink():
            raise RuntimeError(f"The previous virtual environment is missing: {saved}")
    else:
        if link.is_dir() and not link.is_symlink():
            if legacy is None or legacy.exists():
                raise RuntimeError("Cannot retain the existing virtual environment.")
            link.rename(legacy)
        if kind == "managed":
            target = Path(desired["path"])
            if not (target / "bin/python").is_file():
                raise RuntimeError(f"The release environment is missing: {target}")
            pending = link.with_name(f".venv-{uuid4().hex}")
            pending.symlink_to(target, target_is_directory=True)
            try:
                pending.replace(link)
            finally:
                pending.unlink(missing_ok=True)
        else:
            link.unlink(missing_ok=True)
    sync_directory(link.parent)


def restore_transaction(journal, data, link, rollback, tx):
    if tx["db_restore"]:
        restore_databases(Path(tx["backup"]), data, tx["db_restore"])
    activate(link, tx["previous"], Path(tx["legacy"]) if tx["legacy"] else None)
    save_json(rollback, tx["previous_rollback"])
    save_json(journal, None)


def desktop_arg(value):
    value = str(value).replace("\\", "\\\\\\\\").replace("%", "%%")
    for char in ('"', "\x60", "$"):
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


def add_desktop_entry(entry, content, mode=0o644):
    if entry.exists() or entry.is_symlink():
        return
    entry.parent.mkdir(parents=True, exist_ok=True)
    pending = entry.with_name(f".{entry.name}.{uuid4().hex}")
    try:
        with pending.open("x", encoding="utf-8") as file:
            file.write(content)
        pending.chmod(mode)
        if not (entry.exists() or entry.is_symlink()):
            pending.replace(entry)
    finally:
        pending.unlink(missing_ok=True)


def launchers(data, link):
    home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    applications = home / "applications"
    live = applications / "org.polarprintstation.desktop"
    autostart = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart"
    template = (PROJECT / "scripts/org.polarprintstation.desktop").read_text(encoding="utf-8")
    args = " ".join(map(desktop_arg, (link / "bin/polarprintstation", "--data-dir", data)))
    content = template.replace('"@LAUNCHER@"', args)
    add_desktop_entry(live, content)
    add_desktop_entry(autostart / live.name, content)
    add_desktop_entry(desktop_directory() / live.name, content, mode=0o755)
    update = applications / "org.polarprintstation.update.desktop"
    template = (PROJECT / "scripts/org.polarprintstation.update.desktop").read_text(encoding="utf-8")
    args = " ".join(map(desktop_arg, (PROJECT / "scripts/update-debian.sh", "--data-dir", data,
                                     "--launcher")))
    add_desktop_entry(update, template.replace("@ARGS@", args))


def run(args):
    require_pi_platform()
    require_pi_channel()
    require_pi_storage()
    data = args.data_dir.resolve()
    if (not PROJECT.is_relative_to(MOUNT) or not data.is_relative_to(MOUNT)
            or data == MOUNT or data.is_relative_to(PROJECT) or PROJECT.is_relative_to(data)):
        raise RuntimeError("The checkout and data directory must be separate paths beneath /data.")
    if args.wheelhouse:
        args.wheelhouse = args.wheelhouse.expanduser().resolve()
        if not args.wheelhouse.is_dir():
            raise RuntimeError(f"Wheelhouse directory is missing: {args.wheelhouse}")
    if not data.exists():
        if args.action != "install":
            raise RuntimeError(f"Station data directory is missing: {data}")
        data.mkdir(mode=0o700, parents=True)
    releases = PROJECT / ".station-releases"
    releases.mkdir(mode=0o700, exist_ok=True)
    link = PROJECT / ".venv"
    rollback = releases / "rollback.json"
    journal = marker_path(data)
    with station_lock(data, exclusive=True):
        check_gui_processes()
        interrupted = read_json(journal)
        if bool(interrupted) != args.recover:
            instruction = "Run the updater with --recover." if interrupted else "No interrupted update to recover."
            raise RuntimeError(instruction)
        probe_python = link.resolve() / "bin/python"
        if not probe_python.is_file() and interrupted and interrupted["legacy"]:
            probe_python = Path(interrupted["legacy"]) / "bin/python"
        with legacy_locks(probe_python, data):
            check_printers(probe_python if probe_python.is_file() else Path(sys.executable), data, args.printer_network)
            if interrupted:
                confirm("Recover the environment and databases from before the interrupted operation?", "RECOVER")
                restore_transaction(journal, data, link, rollback, interrupted)
                print("Recovery complete.")
                return
            update(args, data, releases, link, rollback, journal, probe_python)


def rollback_databases(record, current):
    restoring = [name for name, version in current.items() if version > record["schema"]]
    for name in restoring:
        version = record["schemas"].get(name)
        if version is None or version > record["schema"]:
            raise RuntimeError(f"No compatible snapshot for {name}; preserve it and resolve manually.")
    return restoring


def update(args, data, releases, link, rollback, journal, probe_python):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    backups = data.with_name(data.name + "-backups")
    backups.mkdir(mode=0o700, exist_ok=True)
    backup = backups / stamp
    record = read_json(rollback)
    previous = active_runtime(link, releases / (stamp + "-legacy"))
    restoring = []
    if args.rollback:
        if not record or record["data"] != str(data) or record["runtime"]["kind"] == "absent":
            raise RuntimeError("There is no previous installed release for this data directory.")
        destination = record["runtime"]
        restoring = rollback_databases(record, database_versions(data))
        if restoring:
            print("Rollback will restore the pre-update databases for: " + ", ".join(restoring))
            print("A new backup will retain newer history. Models and settings files stay in place.")
        confirm("Roll back PolarPrintStation?", "ROLLBACK")
    else:
        head, revision = choose_revision(args.local or args.action == "install")
        expected = getattr(args, "expected_commit", None)
        if expected and revision != expected:
            raise RuntimeError("The available release changed after you checked. Check for updates again.")
        installed = read_json(Path(previous["path"]).parent / "release.json") if previous["kind"] == "managed" else None
        if installed and installed["commit"] == revision and head == revision:
            launchers(data, link)
            print(f"Already installed at {revision}.")
            return
        if args.action == "update" or previous["kind"] != "absent":
            confirm(f"Install Git commit {revision}?", "UPDATE")

    schemas = backup_data(data, backup)
    if not args.rollback:
        runtime = build_release(releases / stamp, revision, args.wheelhouse, backup)
        destination = {"kind": "managed", "path": str(runtime)}
        # A print may have been started externally while dependencies and tests ran.
        check_printers(probe_python if probe_python.is_file() else runtime / "bin/python",
                       data, args.printer_network)
        require_clean()
        if git("rev-parse", "HEAD") != head:
            raise RuntimeError("The checkout changed while staging the release. Start the update again.")
        if head != revision:
            command("git", "-C", PROJECT, "merge", "--ff-only", revision, timeout=120)
    legacy = previous["path"] if previous["kind"] == "legacy" else (
        destination["path"] if destination["kind"] == "legacy" else None)
    tx = {"previous": previous, "legacy": legacy, "backup": str(backup), "db_restore": [],
          "previous_rollback": record}
    save_json(journal, tx)
    try:
        if args.rollback:
            tx["db_restore"] = restoring
            save_json(journal, tx)
            restore_databases(Path(record["backup"]), data, restoring)
        activate(link, destination, Path(legacy) if legacy else None)
        if not args.rollback:
            tx["db_restore"] = list(schemas)
            save_json(journal, tx)
            env = dict(os.environ, PYTHONNOUSERSITE="1")
            env.pop("PYTHONPATH", None)
            command(runtime / "bin/python", "-m", "polarprintstation.migrations",
                    *(data / name for name in schemas), env=env, timeout=120)
        launchers(data, link)
        supported = (read_json(Path(previous["path"]).parent / "release.json")["schema"]
                     if previous["kind"] == "managed" else 1)
        save_json(rollback, None if args.rollback else
                  {"runtime": previous, "schemas": schemas, "schema": supported,
                   "backup": str(backup), "data": str(data)})
        save_json(journal, None)
    except BaseException:
        restore_transaction(journal, data, link, rollback, tx)
        raise
    print("Rollback complete." if args.rollback else f"Installed {revision}. Restart PolarPrintStation.")


def main():
    global gui_prompts
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("update", "install"))
    parser.add_argument("--data-dir", type=Path, default=Path("/data/Printing/PolarPrintStation"))
    parser.add_argument("--printer-network", default="192.168.10.0/24")
    parser.add_argument("--wheelhouse", type=Path)
    parser.add_argument("--expected-commit", help=argparse.SUPPRESS)
    parser.add_argument("--gui-prompts", action="store_true", help=argparse.SUPPRESS)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--local", action="store_true", help="Use committed HEAD without fetching")
    group.add_argument("--rollback", action="store_true", help="Activate the previous installation")
    group.add_argument("--recover", action="store_true", help="Undo an interrupted cutover")
    parser.add_argument("--launcher", action="store_true", help="Hold the menu-launched terminal open")
    args = parser.parse_args()
    gui_prompts = args.gui_prompts
    try:
        run(args)
        return 0
    except (OSError, RuntimeError, ValueError, sqlite3.Error, subprocess.SubprocessError, KeyboardInterrupt) as error:
        print(f"PolarPrintStation maintenance stopped: {error or 'interrupted'}", file=sys.stderr)
        return 1
    finally:
        if args.launcher:
            try:
                input("\nPress Enter to close this window.")
            except (EOFError, KeyboardInterrupt):
                pass


if __name__ == "__main__":
    raise SystemExit(main())
