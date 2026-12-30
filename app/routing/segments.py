"""BRouter map data: rd5 tiles (5°x5°, named by the south-west corner, e.g. ``E10_N45``) from
brouter.de, stored in the segment folder shared with the BRouter container (§4.4).

Downloads go to ``<name>.rd5.part`` and are renamed atomically when complete; BRouter picks
new and replaced files up without a restart (R0 spike). One file at a time, only the tiles the
admin selected, at most weekly (rule 7 in spirit: we are a guest on brouter.de)."""

import contextlib
import os
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx

from app.i18n import tr

TIMEOUT = httpx.Timeout(60.0, connect=10.0)
CATALOGUE_TTL_S = 24 * 3600
CHUNK = 1 << 20
_transport: httpx.AsyncBaseTransport | None = None  # tests plug in a fake brouter.de

NAME_RE = re.compile(r"^[EW]\d{1,3}_[NS]\d{1,2}$")
# Apache/nginx index line: <a href="E5_N45.rd5">E5_N45.rd5</a>   15-Nov-2026 01:03   253481309
_LISTING_RE = re.compile(
    r'href="([EW]\d{1,3}_[NS]\d{1,2})\.rd5"[^\n]*?(\d{2}-\w{3}-\d{4} \d{2}:\d{2})\s+(\d+)'
)

# presets for the admin's region map (tiles covering the area; BRouter cannot go finer)
PRESETS: dict[str, tuple[str, ...]] = {
    "DACH": ("E5_N45", "E10_N45", "E15_N45", "E5_N50", "E10_N50"),
    "Deutschland": ("E5_N45", "E10_N45", "E5_N50", "E10_N50"),
    "Österreich": ("E5_N45", "E10_N45", "E15_N45"),
    "Schweiz": ("E5_N45", "E10_N45"),
    "Alpen": ("E5_N40", "E5_N45", "E10_N45", "E15_N45"),
}


class SegmentError(RuntimeError):
    pass


@dataclass(frozen=True)
class Remote:
    size: int | None
    stamp: str | None  # Last-Modified (HTTP) or the listing's date
    etag: str | None = None


@dataclass(frozen=True)
class Local:
    size: int
    mtime: float


def valid_name(name: str) -> bool:
    return bool(NAME_RE.match(name))


def bounds_of(name: str) -> tuple[float, float, float, float] | None:
    """The area a segment file covers: "E5_N45" = 5..10 °E, 45..50 °N (BRouter's 5° grid)."""
    if not valid_name(name):
        return None
    lon_part, lat_part = name.split("_")
    lon = int(lon_part[1:]) * (1 if lon_part[0] == "E" else -1)
    lat = int(lat_part[1:]) * (1 if lat_part[0] == "N" else -1)
    return (float(lon), float(lat), float(lon + 5), float(lat + 5))


def parse_listing(html: str) -> dict[str, Remote]:
    return {m.group(1): Remote(int(m.group(3)), m.group(2)) for m in _LISTING_RE.finditer(html)}


def _stamp_ts(stamp: str | None) -> float | None:
    if not stamp:
        return None
    try:
        return parsedate_to_datetime(stamp).timestamp()
    except (TypeError, ValueError):
        return None


class SegmentStore:
    def __init__(
        self, folder: Path, source_url: str, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.folder = folder
        self.source_url = source_url.rstrip("/") + "/"
        self._transport = transport
        self._catalogue: tuple[float, dict[str, Remote]] | None = None

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=TIMEOUT, transport=self._transport or _transport, follow_redirects=True,
            headers={"User-Agent": "Pathifier/1.0 (self-hosted route planner)"},
        )  # fmt: skip

    # ------------------------------------------------------------------ local files

    def writable(self) -> bool:
        """True if Pathifier can manage the files (shared volume with BRouter)."""
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        return os.access(self.folder, os.W_OK)

    def local(self) -> dict[str, Local]:
        out = {}
        if not self.folder.is_dir():
            return out
        for p in self.folder.glob("*.rd5"):
            name = p.stem
            if valid_name(name):
                st = p.stat()
                out[name] = Local(st.st_size, st.st_mtime)
        return out

    def free_bytes(self) -> int | None:
        try:
            st = os.statvfs(self.folder if self.folder.exists() else self.folder.parent)
        except OSError:
            return None
        return st.f_bavail * st.f_frsize

    def delete(self, name: str) -> bool:
        if not valid_name(name):
            raise SegmentError(tr("Ungültiger Kachelname: {0!r}", name))
        path = self.folder / f"{name}.rd5"
        if not path.exists():
            return False
        path.unlink()
        return True

    # ------------------------------------------------------------------ brouter.de

    async def catalogue(self, *, refresh: bool = False) -> dict[str, Remote]:
        """All tiles brouter.de offers, with size and date (one request, cached a day)."""
        if not refresh and self._catalogue and time.time() - self._catalogue[0] < CATALOGUE_TTL_S:
            return self._catalogue[1]
        async with self._client() as http:
            try:
                resp = await http.get(self.source_url)
                resp.raise_for_status()
            except httpx.HTTPError as e:
                raise SegmentError(tr("Kachelliste nicht abrufbar ({0})", e)) from e
        tiles = parse_listing(resp.text)
        if not tiles:
            raise SegmentError(tr("Kachelliste leer oder unbekanntes Format."))
        self._catalogue = (time.time(), tiles)
        return tiles

    async def head(self, name: str) -> Remote:
        async with self._client() as http:
            try:
                resp = await http.head(f"{self.source_url}{name}.rd5")
            except httpx.HTTPError as e:
                raise SegmentError(tr("{0}: nicht erreichbar ({1})", name, e)) from e
        if resp.status_code == 404:
            raise SegmentError(tr("{0}: gibt es auf dem Server nicht", name))
        if resp.status_code != 200:
            raise SegmentError(f"{name}: HTTP {resp.status_code}")
        size = resp.headers.get("content-length")
        return Remote(int(size) if size and size.isdigit() else None,
                      resp.headers.get("last-modified"), resp.headers.get("etag"))  # fmt: skip

    async def download(
        self, name: str, progress: Callable[[int, int | None], Awaitable[None] | None] | None = None
    ) -> Remote:
        """Load one tile to ``<name>.rd5.part``, then rename it into place."""
        if not valid_name(name):
            raise SegmentError(tr("Ungültiger Kachelname: {0!r}", name))
        self.folder.mkdir(parents=True, exist_ok=True)
        part = self.folder / f"{name}.rd5.part"
        done = 0
        try:
            async with (
                self._client() as http,
                http.stream("GET", f"{self.source_url}{name}.rd5") as resp,
            ):
                if resp.status_code != 200:
                    raise SegmentError(f"{name}: HTTP {resp.status_code}")
                total = resp.headers.get("content-length")
                total_n = int(total) if total and total.isdigit() else None
                with part.open("wb") as f:
                    async for chunk in resp.aiter_bytes(CHUNK):
                        f.write(chunk)
                        done += len(chunk)
                        if progress is not None:
                            r = progress(done, total_n)
                            if r is not None:
                                await r
                if total_n is not None and done != total_n:
                    raise SegmentError(
                        tr(
                            "{0}: unvollständig ({1} von {2} Bytes)",
                            name,
                            done,
                            total_n,
                        )
                    )
                meta = Remote(done, resp.headers.get("last-modified"), resp.headers.get("etag"))
            os.replace(part, self.folder / f"{name}.rd5")
        except httpx.HTTPError as e:
            raise SegmentError(tr("{0}: Download abgebrochen ({1})", name, e)) from e
        finally:
            with contextlib.suppress(FileNotFoundError):
                part.unlink()
        return meta


def is_newer(remote: Remote, last_modified: str | None, etag: str | None) -> bool:
    """Does brouter.de have a newer file than the one we loaded?"""
    if remote.etag and etag:
        return remote.etag != etag
    new, old = _stamp_ts(remote.stamp), _stamp_ts(last_modified)
    if new is None or old is None:
        return remote.stamp != last_modified
    return new > old
