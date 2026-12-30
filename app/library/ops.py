"""File operations on a user's library (WebUI side). The scanner picks up the result;
identity by hash keeps item ids across renames and moves.

Every path is resolved through ``resolve_rel``; writes are atomic (temp file + rename) so
Syncthing and the scanner never see half-written files.
"""

import io
import os
import re
import shutil
import tempfile
import zipfile
from copy import deepcopy
from pathlib import Path, PurePosixPath

from lxml import etree

from app.i18n import tr
from app.ingest.gpx import iter_items
from app.ingest.models import ParseError
from app.ingest.pipeline import file_format
from app.ingest.xmlsafe import local
from app.library.paths import (
    PathError,
    is_conflict,
    is_ignored,
    join,
    normalize_rel,
    resolve_rel,
    validate_name,
)

MAX_ZIP_FILES = 20_000
MAX_ZIP_BYTES = 2 * 1024**3
_UNSAFE_CHARS = re.compile(r'[\x00-\x1f/\\:*?"<>|]')
_CONFLICT_PART = re.compile(r"\.sync-conflict-(\d{8})-\d{6}(?:-[A-Z0-9]{7})?")

# same hardening as the parser, but comments are kept: write-back must not lose content
_WRITE_PARSER = etree.XMLParser(
    resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False
)
# GPX 1.1 child order, needed when inserting a <name>/<desc> that did not exist yet
_GPX_ORDER = {
    "wpt": ["ele", "time", "magvar", "geoidheight", "name", "cmt", "desc", "src", "link", "sym",
            "type", "fix", "sat", "hdop", "vdop", "pdop", "ageofdgpsdata", "dgpsid", "extensions"],
    "trk": ["name", "cmt", "desc", "src", "link", "number", "type", "extensions", "trkseg"],
    "rte": ["name", "cmt", "desc", "src", "link", "number", "type", "extensions", "rtept"],
}  # fmt: skip


class OpsError(ValueError):
    """Operation rejected; message is shown in the UI."""


def sanitize_name(name: str) -> str:
    """Make an uploaded file name safe instead of rejecting it."""
    name = _UNSAFE_CHARS.sub("_", PurePosixPath(name.replace("\\", "/")).name).strip()
    name = name.lstrip(".") or tr("Datei")
    stem, dot, suffix = name.rpartition(".")
    if dot and len(name.encode()) > 150:
        name = stem.encode()[:140].decode(errors="ignore") + "." + suffix
    return validate_name(name)


GPX_NS = "http://www.topografix.com/GPX/1/1"


def unique_path(folder: Path, name: str) -> Path:
    candidate = folder / name
    stem, suffix = Path(name).stem, Path(name).suffix
    n = 2
    while candidate.exists():
        candidate = folder / f"{stem} ({n}){suffix}"
        n += 1
    return candidate


def _atomic_write(target: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".pathifier-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root.resolve()).as_posix()


def create_folder(root: Path, parent: str, name: str) -> str:
    folder = resolve_rel(root, parent)
    if not folder.is_dir():
        raise OpsError(tr("Der übergeordnete Ordner existiert nicht."))
    target = folder / validate_name(name)
    if target.exists():
        raise OpsError(tr("„{0}“ existiert bereits.", target.name))
    target.mkdir()
    return _rel(root, target)


def rename(root: Path, rel: str, new_name: str) -> str:
    source = resolve_rel(root, rel)
    if not source.exists() or source == root.resolve():
        raise OpsError(tr("Nicht gefunden."))
    new_name = validate_name(new_name)
    if source.is_file():
        suffix = source.suffix
        if Path(new_name).suffix.lower() != suffix.lower():
            new_name += suffix  # the format is defined by the extension; keep it
    target = source.parent / new_name
    if target.exists() and target != source:
        raise OpsError(tr("„{0}“ existiert bereits.", new_name))
    source.rename(target)
    return _rel(root, target)


def move(root: Path, rels: list[str], target_folder: str) -> list[str]:
    folder = resolve_rel(root, target_folder)
    if not folder.is_dir():
        raise OpsError(tr("Zielordner existiert nicht."))
    sources = [resolve_rel(root, r) for r in rels]
    for src in sources:
        if not src.exists():
            raise OpsError(tr("„{0}“ nicht gefunden.", src.name))
        if src.is_dir() and (folder == src or src in folder.parents):
            raise OpsError(tr("Ein Ordner kann nicht in sich selbst verschoben werden."))
        if src.parent == folder:
            continue
        if (folder / src.name).exists():
            raise OpsError(tr("Im Ziel gibt es „{0}“ bereits.", src.name))
    moved = []
    for src in sources:
        if src.parent != folder:
            src.rename(folder / src.name)
        moved.append(_rel(root, folder / src.name))
    return moved


def copy(
    src_root: Path, rels: list[str], dst_root: Path, target_folder: str
) -> list[tuple[str, str]]:
    """Copy files/folders (possibly into another user's library). Name clashes get a
    " (2)" suffix instead of an error. Returns (source rel, copy rel) for every copied file and
    folder, so notes and styles can follow. Syncthing artefacts and conflicts stay behind."""
    folder = resolve_rel(dst_root, target_folder)
    if not folder.is_dir():
        raise OpsError(tr("Zielordner existiert nicht."))
    sources = [resolve_rel(src_root, r) for r in rels]
    for src in sources:
        if not src.exists() or src == src_root.resolve():
            raise OpsError(tr("„{0}“ nicht gefunden.", src.name))
        if src.is_dir() and (folder == src or src in folder.parents):
            raise OpsError(tr("Ein Ordner kann nicht in sich selbst kopiert werden."))
    pairs: list[tuple[str, str]] = []
    for src in sources:
        target = unique_path(folder, src.name)
        if src.is_file():
            shutil.copy2(src, target)
            pairs.append((_rel(src_root, src), _rel(dst_root, target)))
            continue
        target.mkdir()
        pairs.append((_rel(src_root, src), _rel(dst_root, target)))
        for dirpath, dirnames, filenames in os.walk(src):
            base = Path(dirpath)
            dirnames[:] = sorted(d for d in dirnames if not is_ignored(d))
            for d in dirnames:
                (target / (base / d).relative_to(src)).mkdir()
                pairs.append(
                    (_rel(src_root, base / d), _rel(dst_root, target / (base / d).relative_to(src)))
                )
            for name in sorted(filenames):
                if is_ignored(name) or is_conflict(name):
                    continue
                dst = target / (base / name).relative_to(src)
                shutil.copy2(base / name, dst)
                pairs.append((_rel(src_root, base / name), _rel(dst_root, dst)))
    return pairs


def delete(root: Path, rels: list[str]) -> None:
    for rel in rels:
        path = resolve_rel(root, rel)
        if path == root.resolve():
            raise OpsError(tr("Die Bibliothek selbst kann nicht gelöscht werden."))
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()


def save_upload(root: Path, folder_rel: str, filename: str, data: bytes) -> list[str]:
    """Store one uploaded file; ZIPs are extracted with their folder structure."""
    folder = resolve_rel(root, folder_rel)
    if not folder.is_dir():
        raise OpsError(tr("Zielordner existiert nicht."))
    name = sanitize_name(filename)
    if name.lower().endswith(".zip"):
        return import_zip(root, folder_rel, data)
    if file_format(name) is None:
        raise OpsError(tr("„{0}“: nur GPX, KML, KMZ, GeoJSON oder ZIP.", name))
    target = unique_path(folder, name)
    _atomic_write(target, data)
    return [_rel(root, target)]


def import_zip(root: Path, folder_rel: str, data: bytes | Path) -> list[str]:
    """Extract supported files keeping the folder structure; ``data`` may be a temp file."""
    folder_rel = normalize_rel(folder_rel)
    try:
        zf = zipfile.ZipFile(data if isinstance(data, Path) else io.BytesIO(data))
    except (zipfile.BadZipFile, OSError) as e:
        raise OpsError(tr("Ungültige ZIP-Datei.")) from e
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > MAX_ZIP_FILES:
            raise OpsError(tr("ZIP enthält mehr als {0} Dateien.", MAX_ZIP_FILES))
        if sum(i.file_size for i in infos) > MAX_ZIP_BYTES:
            raise OpsError(tr("ZIP ist entpackt zu groß."))
        written: list[str] = []
        budget = MAX_ZIP_BYTES
        for info in infos:
            parts = [p for p in PurePosixPath(info.filename.replace("\\", "/")).parts if p != "/"]
            if not parts or any(p in ("..", ".") or is_ignored(p) for p in parts):
                continue  # traversal attempts, __MACOSX, .DS_Store, Syncthing leftovers
            if file_format(parts[-1]) is None:
                continue
            try:
                safe = [sanitize_name(p) for p in parts]
            except PathError:
                continue
            target_folder = resolve_rel(root, join(folder_rel, "/".join(safe[:-1])))
            target_folder.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as fh:
                content = fh.read(min(budget, info.file_size) + 1)
            if len(content) > info.file_size or len(content) > budget:
                raise OpsError(tr("ZIP ist entpackt zu groß."))  # header lied about the size
            budget -= len(content)
            target = unique_path(target_folder, safe[-1])
            _atomic_write(target, content)
            written.append(_rel(root, target))
    if not written:
        raise OpsError(tr("Die ZIP-Datei enthält keine GPX/KML/KMZ/GeoJSON-Dateien."))
    return written


def _set_child(el: etree._Element, name: str, value: str | None) -> None:
    ns = etree.QName(el).namespace
    tag = f"{{{ns}}}{name}" if ns else name
    existing = next((c for c in el if local(c.tag) == name), None)
    if not value:
        if existing is not None:
            el.remove(existing)
        return
    if existing is not None:
        existing.text = value
        return
    new = etree.Element(tag)
    new.text = value
    order = _GPX_ORDER.get(local(el.tag), [])
    later = set(order[order.index(name) + 1 :]) if name in order else set()
    for i, child in enumerate(el):
        if local(child.tag) in later:
            el.insert(i, new)
            break
    else:
        el.append(new)


def write_gpx_metadata(path: Path, idx: int, name: str | None, description: str | None) -> None:
    """Write title/description of item ``idx`` into the GPX (so Locus sees them after sync)."""
    try:
        tree = etree.parse(str(path), _WRITE_PARSER)
    except etree.XMLSyntaxError as e:
        raise OpsError(tr("Die GPX-Datei ist nicht lesbar.")) from e
    root = tree.getroot()
    if local(root.tag) != "gpx":
        raise OpsError(tr("Keine GPX-Datei."))
    try:
        target = next((el for i, (el, _) in enumerate(iter_items(root)) if i == idx), None)
    except ParseError as e:
        raise OpsError(str(e)) from e
    if target is None:
        raise OpsError(tr("Das Element ist nicht mehr in der Datei."))
    _set_child(target, "name", (name or "").strip() or None)
    _set_child(target, "desc", (description or "").strip() or None)
    data = etree.tostring(tree, xml_declaration=True, encoding="UTF-8")
    _atomic_write(path, data)


def remove_gpx_item(root: Path, rel: str, idx: int) -> None:
    """Remove item ``idx`` (a waypoint, track or route) from a GPX file with several items."""
    path = resolve_rel(root, rel)
    if not path.is_file() or path.suffix.lower() != ".gpx":
        raise OpsError(tr("Einzelne Elemente lassen sich nur aus GPX-Dateien löschen."))
    try:
        tree = etree.parse(str(path), _WRITE_PARSER)
    except etree.XMLSyntaxError as e:
        raise OpsError(tr("Die GPX-Datei ist nicht lesbar.")) from e
    gpx = tree.getroot()
    if local(gpx.tag) != "gpx":
        raise OpsError(tr("Keine GPX-Datei."))
    try:
        target = next((el for i, (el, _) in enumerate(iter_items(gpx)) if i == idx), None)
    except ParseError as e:
        raise OpsError(str(e)) from e
    if target is None:
        raise OpsError(tr("Das Element ist nicht mehr in der Datei."))
    gpx.remove(target)
    _atomic_write(path, etree.tostring(tree, xml_declaration=True, encoding="UTF-8"))


def extract_gpx_item(root: Path, rel: str, idx: int, folder_rel: str) -> str:
    """Move item ``idx`` (track, route or waypoint) out of a GPX file with several items into
    a GPX file of its own in ``folder_rel`` - the element is copied as it is (extensions too).
    Returns the new file's path relative to ``root``."""
    path = resolve_rel(root, rel)
    if not path.is_file() or path.suffix.lower() != ".gpx":
        raise OpsError(tr("Einzelne Elemente lassen sich nur aus GPX-Dateien herauslösen."))
    folder = resolve_rel(root, folder_rel)
    if not folder.is_dir():
        raise OpsError(tr("Zielordner existiert nicht."))
    try:
        tree = etree.parse(str(path), _WRITE_PARSER)
    except etree.XMLSyntaxError as e:
        raise OpsError(tr("Die GPX-Datei ist nicht lesbar.")) from e
    gpx = tree.getroot()
    if local(gpx.tag) != "gpx":
        raise OpsError(tr("Keine GPX-Datei."))
    try:
        target = next((el for i, (el, _) in enumerate(iter_items(gpx)) if i == idx), None)
    except ParseError as e:
        raise OpsError(str(e)) from e
    if target is None:
        raise OpsError(tr("Das Element ist nicht mehr in der Datei."))
    # a new document with the same root (namespaces, version, creator) and only this element
    out = etree.Element(gpx.tag, nsmap=gpx.nsmap)
    for k, v in gpx.attrib.items():
        out.set(k, v)
    out.append(deepcopy(target))
    name_el = next((c for c in target if local(c.tag) == "name"), None)
    name = (name_el.text or "").strip() if name_el is not None else ""
    new_path = unique_path(folder, sanitize_name(f"{(name or path.stem)[:80]}.gpx"))
    _atomic_write(new_path, etree.tostring(out, xml_declaration=True, encoding="UTF-8"))
    gpx.remove(target)
    _atomic_write(path, etree.tostring(tree, xml_declaration=True, encoding="UTF-8"))
    return _rel(root, new_path)


def add_waypoint(
    root: Path, folder_rel: str, file_rel: str | None, name: str, lat: float, lon: float,
    sym: str | None = None, description: str | None = None,
) -> str:  # fmt: skip
    """Add a waypoint (POI) to an existing GPX file (``file_rel``) or to a new one named after
    the POI in ``folder_rel``. Returns the file's path relative to ``root``."""
    name = (name or "").strip() or tr("Punkt")
    if file_rel:
        path = resolve_rel(root, file_rel)
        if not path.is_file() or path.suffix.lower() != ".gpx":
            raise OpsError(tr("Die Zieldatei ist keine GPX-Datei."))
        try:
            tree = etree.parse(str(path), _WRITE_PARSER)
        except etree.XMLSyntaxError as e:
            raise OpsError(tr("Die GPX-Datei ist nicht lesbar.")) from e
        gpx = tree.getroot()
        if local(gpx.tag) != "gpx":
            raise OpsError(tr("Keine GPX-Datei."))
    else:
        folder = resolve_rel(root, folder_rel)
        if not folder.is_dir():
            raise OpsError(tr("Zielordner existiert nicht."))
        path = unique_path(folder, sanitize_name(f"{name[:80]}.gpx"))
        gpx = etree.Element(f"{{{GPX_NS}}}gpx", nsmap={None: GPX_NS})
        gpx.set("version", "1.1")
        gpx.set("creator", "Pathifier")
        tree = etree.ElementTree(gpx)
    ns = gpx.nsmap.get(None) or GPX_NS
    wpt = etree.Element(f"{{{ns}}}wpt", lat=f"{lat:.7f}", lon=f"{lon:.7f}")
    for tag, value in (("name", name), ("desc", description), ("sym", sym)):
        if value:
            etree.SubElement(wpt, f"{{{ns}}}{tag}").text = value
    # GPX order: metadata, wpt*, rte*, trk*, extensions - new points after the last wpt
    children = list(gpx)
    last_wpt = max((i for i, c in enumerate(children) if local(c.tag) == "wpt"), default=None)
    later = ("rte", "trk", "extensions")
    first_after = next((i for i, c in enumerate(children) if local(c.tag) in later), len(children))
    gpx.insert(last_wpt + 1 if last_wpt is not None else first_after, wpt)
    _atomic_write(path, etree.tostring(tree, xml_declaration=True, encoding="UTF-8",
                                       pretty_print=not file_rel))  # fmt: skip
    return _rel(root, path)


def keep_conflict(root: Path, rel: str) -> str:
    """Turn a Syncthing conflict copy into a regular file next to the original."""
    path = resolve_rel(root, rel)
    if not path.is_file() or not is_conflict(path.name):
        raise OpsError(tr("Keine Konfliktdatei."))
    match = _CONFLICT_PART.search(path.name)
    assert match is not None
    stem = path.name[: match.start()]
    suffix = path.name[match.end() :]
    date = match.group(1)
    target = unique_path(
        path.parent, f"{stem} (Konflikt {date[:4]}-{date[4:6]}-{date[6:8]}){suffix}"
    )
    path.rename(target)
    return _rel(root, target)
