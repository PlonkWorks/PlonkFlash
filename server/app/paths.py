"""
Safe paths, carried over from the old PlonkFlash receiver (receiver/app/paths.py), where it was
tested. Nothing that comes from a request reaches the filesystem without passing through here.
"""
import re
from pathlib import Path

_COMPONENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def safe_component(value: str) -> str:
    """Return `value` if it's a safe single path component, else raise ValueError.

    Rejects "." and "..", anything with "/" or "\\", empty strings and leading dots, so
    ".hidden" and "/abs" never reach the filesystem.
    """
    if value in (".", "..") or not _COMPONENT.fullmatch(value):
        raise ValueError(f"unsafe path component: {value!r}")
    return value


def safe_join(base, *parts: str) -> Path:
    """Join validated components under `base`, then check the result really is inside it.

    The containment check is defence in depth: the filesystem has the final word, not the regex.
    """
    base = Path(base)
    result = base
    for part in parts:
        result = result / safe_component(part)
    if not result.resolve().is_relative_to(base.resolve()):
        raise ValueError(f"path escapes base: {result!r}")
    return result
