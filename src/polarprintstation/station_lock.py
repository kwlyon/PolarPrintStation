"""Coordinate Debian GUI startup and maintenance across both profiles."""

from contextlib import contextmanager
from pathlib import Path
import sys


def marker_path(data):
    return data.parent / f".{data.name}.maintenance.json"


@contextmanager
def station_lock(data: Path, *, exclusive=False):
    if sys.platform != "linux":
        yield
        return

    import fcntl

    with (data.parent / f".{data.name}.maintenance.lock").open("a+b") as handle:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(handle, mode | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Close PolarPrintStation and any other maintenance terminal first.") from error
        if not exclusive and marker_path(data).exists():
            raise RuntimeError("An interrupted update needs recovery. Run scripts/update-debian.sh --recover.")
        yield
