"""Library paths: relative POSIX paths below ``/data/users/<user>/library``.

Every path that comes from a user or a request goes through ``resolve_rel`` before any
file system access.
"""

import re
from pathlib import Path, PurePosixPath

from app.config import Settings
from app.i18n import tr

# Syncthing and editor artifacts; never indexed
_IGNORED_NAMES = {".stfolder", ".stignore", ".stversions", ".nicegui", "__MACOSX", "Thumbs.db"}
_CONFLICT_RE = re.compile(r"\.sync-conflict-\d{8}-\d{6}(-[A-Z0-9]{7})?")
_FORBIDDEN_CHARS = re.compile(r'[\x00-\x1f/\\:*?"<>|]')
MAX_NAME_BYTES = 200


# the library folder of saved routes (app/routing/plans.py writes their copies there): the
# tree shows it with its own icon, on top
PLANS_FOLDER = "Geplante Routen"


class PathError(ValueError):
    """Invalid or unsafe path/name; message is shown in the UI."""


def library_root(settings: Settings, username: str) -> Path:
    return settings.users_dir / username / "library"


def is_ignored(name: str) -> bool:
    return (
        name in _IGNORED_NAMES
        or name.startswith(".")  # includes .syncthing.*.tmp
        or name.startswith("~syncthing~")
        or name.endswith((".tmp", ".part", "~"))
    )


def is_conflict(name: str) -> bool:
    return bool(_CONFLICT_RE.search(name))


def validate_name(name: str) -> str:
    """A single file or folder name as entered by the user."""
    name = name.strip()
    if not name or name in (".", ".."):
        raise PathError(tr("Der Name darf nicht leer sein."))
    if _FORBIDDEN_CHARS.search(name):
        raise PathError(tr('Der Name darf keines dieser Zeichen enthalten: / \\ : * ? " < > |'))
    if name.startswith(".") or is_ignored(name):
        raise PathError(tr("Namen mit führendem Punkt oder Sync-Endungen sind nicht erlaubt."))
    if len(name.encode()) > MAX_NAME_BYTES:
        raise PathError(tr("Der Name ist zu lang."))
    return name


def normalize_rel(rel: str) -> str:
    """Canonical relative path ('' is the library root)."""
    if rel in ("", "/", "."):
        return ""
    parts = PurePosixPath(rel.strip("/")).parts
    if any(p in ("", ".", "..") for p in parts):
        raise PathError(tr("Ungültiger Pfad."))
    for p in parts:
        validate_name(p)
    return "/".join(parts)


def resolve_rel(root: Path, rel: str) -> Path:
    """Absolute path for ``rel``; refuses anything that would leave ``root``."""
    rel = normalize_rel(rel)
    root_resolved = root.resolve()
    target = (root_resolved / rel).resolve() if rel else root_resolved
    if target != root_resolved and root_resolved not in target.parents:
        raise PathError(tr("Pfad liegt außerhalb der Bibliothek."))
    return target


def parent_of(rel: str) -> str:
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


def join(folder: str, name: str) -> str:
    return f"{folder}/{name}" if folder else name
