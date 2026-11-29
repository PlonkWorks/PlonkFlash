"""
Release files on disk: files/<project>/<version>/<name>. Adapted from the old receiver's store.py:
written to a unique temp file, then published with an atomic, no-clobber link. A file that's
already there is never overwritten: a published version is permanent.
"""
import os
import tempfile
from pathlib import Path

from app.paths import safe_join

# The only four files a release has. Nothing else is ever stored or served.
RELEASE_FILES = ("manifest.json", "manifest.sig", "firmware.bin", "factory.bin")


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
