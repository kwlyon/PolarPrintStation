"""Evidence-backed native slicing profiles for the original Polar3D models."""

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType

from .protocol import NATIVE_PROFILES, ONBOARD_PROFILES, SUPPORT_FIRMWARE
from .transport import MaxUpload


REGISTRY_VERSION = 1
# These names resolve to separate controller files. Their numeric labels do not
# establish geometry, slicer defaults or compatibility with local CuraEngine.
NATIVE_REGISTRY = MappingProxyType({
    firmware: tuple(NATIVE_PROFILES.items()) for firmware in ("17.10.11", "1.4.01", "demo-1")
})


@dataclass(frozen=True)
class NativeSlicingProfile:
    printer: str
    serial: str
    firmware: str
    name: str
    resource: str
    diameter: float
    height: float
    support_digest: str = ""


def native_profiles(view):
    verified = view.commissioning
    firmware = view.firmware.strip()
    if (not verified or not view.serial or view.identity_conflict or not view.printer.enabled
            or firmware == "demo-1" and not view.simulated
            or verified.serial.casefold() != view.serial.casefold() or verified.firmware != firmware
            or not verified.diameter or verified.diameter <= 0
            or not verified.height or verified.height <= 0):
        return ()
    stock = tuple(NativeSlicingProfile(view.printer.id, view.serial.casefold(), firmware,
                                       name, resource, verified.diameter, verified.height)
                  for name, resource in NATIVE_REGISTRY.get(firmware, ()) if name in verified.profiles)
    supports = tuple(NativeSlicingProfile(view.printer.id, view.serial.casefold(), firmware,
                                          name, ONBOARD_PROFILES[name], verified.diameter, verified.height, digest)
                     for name, digest in verified.support_profiles) if firmware == SUPPORT_FIRMWARE else ()
    return stock + supports


@dataclass(frozen=True)
class PreparedModel:
    digest: str
    profiles: tuple[NativeSlicingProfile, ...]
    transform: tuple
    registry: int = REGISTRY_VERSION

    def allows(self, view):
        return self.registry == REGISTRY_VERSION and any(
            profile in self.profiles for profile in native_profiles(view))

    def encode(self):
        data = asdict(self)
        # Keep the v1 manifest readable after rolling back to a build without support presets.
        for profile in data["profiles"]:
            digest = profile.pop("support_digest")
            if digest:
                profile["resource"] += "#" + digest
        return json.dumps(data, separators=(",", ":"))

    @classmethod
    def decode(cls, payload):
        data = json.loads(payload)
        profiles = []
        for profile in data["profiles"]:
            profile["resource"], _, digest = profile["resource"].partition("#")
            profiles.append(NativeSlicingProfile(**profile, support_digest=digest))
        data["profiles"] = tuple(profiles)
        scale, angles, offset, center, drop = data["transform"]
        data["transform"] = tuple(scale), tuple(angles), tuple(offset), center, drop
        return cls(**data)

    def verify(self, path):
        if model_digest(path) != self.digest:
            raise ValueError("The queued model has changed. Prepare and submit it again.")


def model_digest(path):
    with path.open("rb") as stream:
        return _copy_digest(stream)


def checked_upload(path, expected, jobs_dir):
    """Copy approved bytes to a private, per-request path before starting upload."""
    path = Path(path).resolve(strict=True)
    jobs_dir = jobs_dir.resolve()
    if not path.is_relative_to(jobs_dir):
        raise ValueError("Queued model must be stored inside this station's models directory")
    snapshot = TemporaryDirectory(prefix=".prepared-", dir=jobs_dir)
    try:
        with path.open("rb") as source, (Path(snapshot.name) / path.name).open("xb") as destination:
            if _copy_digest(source, destination) != expected.digest:
                raise ValueError("The queued model has changed. Prepare and submit it again.")
    except BaseException:
        snapshot.cleanup()
        raise
    return snapshot


def _copy_digest(stream, destination=None):
    digest = sha256()
    total = 0
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        total += len(chunk)
        if total > MaxUpload:
            raise ValueError("Saved model exceeds the station's maximum upload size")
        digest.update(chunk)
        if destination is not None:
            destination.write(chunk)
    return digest.hexdigest()
