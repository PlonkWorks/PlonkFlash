"""
Release files on disk: files/<project>/<version>/<name>. Adapted from the old receiver's store.py:
written to a unique temp file, then published with an atomic, no-clobber link. A file that's
already there is never overwritten: a published version is permanent.
"""
import json
import os
import tempfile
from pathlib import Path

from plonkmanifest import image_file_name

from app.paths import safe_join

# The only four files a release has. Nothing else is ever stored or served. These are the names
# ON DISK, and they never change, so every release ever stored stays where it is. The names people
# see in URLs come from each release's signed manifest (public_names below).
RELEASE_FILES = ("manifest.json", "manifest.sig", "firmware.bin", "factory.bin")


def image_names(release) -> dict:
    """The image file names a release's signed manifest gives, e.g.
    {"factory": "PlonkWave-factory-1.0.2.bin", "ota": "PlonkWave-Launcher-1.0.2.bin"}.
    (Releases from before the naming rule say factory.bin and firmware.bin.)"""
    manifest = json.loads(bytes(release["manifest"]))
    return {"factory": image_file_name(manifest["factory"]["url"]),
            "ota": image_file_name(manifest["ota"]["url"])}


def public_names(release) -> dict:
    """URL file name -> name on disk, for one release. The publish step checked the manifest's
    URLs (plonkmanifest.problems_in), so both image names are safe, and different."""
    names = image_names(release)
    return {"manifest.json": "manifest.json", "manifest.sig": "manifest.sig",
            names["ota"]: "firmware.bin", names["factory"]: "factory.bin"}


class AlreadyThere(Exception):
    """A different file is already stored under this name."""


def release_path(files_dir: Path, project: str, version: str, name: str) -> Path:
    if name not in RELEASE_FILES:
        raise ValueError(f"not a release file: {name!r}")
    return safe_join(files_dir, project, version, name)


def store_file(files_dir: Path, project: str, version: str, name: str, data: bytes) -> Path:
    dest = release_path(files_dir, project, version, name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=dest.name + ".", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, 0o644)
        try:
            os.link(tmp, dest)               # atomic, and fails if dest already exists
        except FileExistsError:
            if dest.read_bytes() != data:
                raise AlreadyThere(f"{project} {version} {name}")
        return dest
    finally:
        tmp.unlink(missing_ok=True)
