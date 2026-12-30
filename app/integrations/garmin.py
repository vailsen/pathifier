"""Garmin Connect access behind a small interface.

``garminconnect`` is unofficial and may break with any Garmin change or MFA variant. Everything
here raises ``GarminError`` (message safe for the UI, never containing credentials); callers
must treat every call as fallible. Tests use a fake backend with the same interface.
"""

import io
import logging
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Protocol

from app.i18n import tr

log = logging.getLogger(__name__)

PAGE_SIZE = 100


class GarminError(Exception):
    """Any Garmin failure; ``str(e)`` is shown to the user."""


class GarminAuthError(GarminError):
    """Credentials/tokens rejected - the user has to connect again."""


class GarminRateLimited(GarminError):
    """Garmin asked us to slow down."""


@dataclass(frozen=True)
class Activity:
    id: int
    name: str | None
    type_key: str | None
    start_time: float | None
    # Garmin's summary: changes when the activity is edited (e.g. trimmed) in Garmin Connect
    duration_s: float | None = None
    distance_m: float | None = None
    # the whole list entry (calories, heart rate, training effect, ...; ``garmin_summary``);
    # None where only a partial view is known (details of one activity)
    raw: dict[str, Any] | None = field(default=None, compare=False, repr=False)


class GarminClient(Protocol):
    def list_activities(self, start: int, limit: int) -> list[Activity]: ...
    def download_original(self, activity_id: int) -> bytes: ...
    def download_gpx(self, activity_id: int) -> bytes:
        """The activity as Garmin shows it now. Unlike the original FIT, this includes edits
        made in Garmin Connect (trimmed start/end)."""
        ...

    def get_activity(self, activity_id: int) -> Activity | None:
        """The activity's current summary (title, type, times) as Garmin shows it now."""
        ...

    def wellness(self, kind: str, start: date, end: date) -> Any:
        """Garmin's raw JSON for one health source (``garmin_wellness.KINDS``) and date range."""
        ...

    def gear(self) -> Any:
        """Garmin's raw list of the user's equipment (``garmin_gear.parse_gear``)."""
        ...

    def gear_activities(self, uuid: str) -> Any:
        """Garmin's raw list of the activities one piece of equipment was used for."""
        ...

    def dump_tokens(self) -> str: ...


class LoginSession(Protocol):
    """One pending login. Holds the MFA state in memory between ``start`` and ``finish_mfa``."""

    def start(self, email: str, password: str) -> bool:
        """True if an MFA code is needed."""
        ...

    def finish_mfa(self, code: str) -> None: ...
    def tokens(self) -> str: ...


class GarminBackend(Protocol):
    def new_login(self) -> LoginSession: ...
    def from_tokens(self, tokens: str) -> GarminClient: ...


def extract_fit(data: bytes) -> bytes:
    """Garmin's "original" download is a ZIP with the FIT inside (sometimes the bare FIT)."""
    if data[8:12] == b".FIT":
        return data
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for info in zf.infolist():
                if info.filename.lower().endswith(".fit") and info.file_size < 200 * 1024**2:
                    return zf.read(info)
    except zipfile.BadZipFile as e:
        raise GarminError(tr("Download ist weder FIT noch ZIP.")) from e
    raise GarminError(
        tr("Der Download enthält keine FIT-Datei (z. B. manuell erfasste Aktivität).")
    )


def _parse_start(value: Any) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace(" ", "T")).replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None


def activity_from_json(raw: dict[str, Any], *, keep_raw: bool = True) -> Activity | None:
    try:
        activity_id = int(raw["activityId"])
    except (KeyError, TypeError, ValueError):
        return None
    type_key = (raw.get("activityType") or {}).get("typeKey")
    return Activity(
        activity_id, raw.get("activityName"), type_key, _parse_start(raw.get("startTimeGMT")),
        _number(raw.get("elapsedDuration") or raw.get("duration")), _number(raw.get("distance")),
        raw if keep_raw else None,
    )  # fmt: skip


def activity_from_detail(raw: dict[str, Any] | None) -> Activity | None:
    """One activity's details (``get_activity``): type and summary sit in sub-objects."""
    if not raw:
        return None
    summary = raw.get("summaryDTO") or {}

    def pick(key: str) -> Any:
        return raw[key] if raw.get(key) is not None else summary.get(key)

    return activity_from_json({
        "activityId": raw.get("activityId"), "activityName": raw.get("activityName"),
        "activityType": raw.get("activityType") or raw.get("activityTypeDTO"),
        "startTimeGMT": pick("startTimeGMT"), "elapsedDuration": pick("elapsedDuration"),
        "duration": pick("duration"), "distance": pick("distance"),
    }, keep_raw=False)  # fmt: skip


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and value >= 0 else None


# ------------------------------------------------------------------ real backend


def _translate(e: Exception) -> GarminError:
    from garminconnect import (
        GarminConnectAuthenticationError,
        GarminConnectConnectionError,
        GarminConnectTooManyRequestsError,
    )

    if isinstance(e, GarminError):
        return e
    if isinstance(e, GarminConnectAuthenticationError):
        return GarminAuthError(tr("Garmin hat die Anmeldung abgelehnt. Bitte neu verbinden."))
    if isinstance(e, GarminConnectTooManyRequestsError):
        return GarminRateLimited(tr("Garmin meldet zu viele Anfragen – später erneut versuchen."))
    if isinstance(e, GarminConnectConnectionError):
        return GarminError(tr("Garmin ist nicht erreichbar oder hat die Anfrage abgelehnt."))
    log.warning("Unexpected Garmin error: %s", type(e).__name__)
    return GarminError(tr("Unerwarteter Fehler bei Garmin."))


class _ConnectClient:
    def __init__(self, garmin: Any) -> None:
        self.garmin = garmin

    def list_activities(self, start: int, limit: int) -> list[Activity]:
        try:
            raw = self.garmin.get_activities(start, limit)
        except Exception as e:
            raise _translate(e) from e
        return [a for a in (activity_from_json(r) for r in raw or []) if a is not None]

    def download_original(self, activity_id: int) -> bytes:
        from garminconnect import Garmin

        try:
            return self.garmin.download_activity(
                str(activity_id), dl_fmt=Garmin.ActivityDownloadFormat.ORIGINAL
            )
        except Exception as e:
            raise _translate(e) from e

    def get_activity(self, activity_id: int) -> Activity | None:
        try:
            raw = self.garmin.get_activity(str(activity_id))
        except Exception as e:
            raise _translate(e) from e
        return activity_from_detail(raw if isinstance(raw, dict) else None)

    def download_gpx(self, activity_id: int) -> bytes:
        from garminconnect import Garmin

        try:
            return self.garmin.download_activity(
                str(activity_id), dl_fmt=Garmin.ActivityDownloadFormat.GPX
            )
        except Exception as e:
            raise _translate(e) from e

    def wellness(self, kind: str, start: date, end: date) -> Any:
        g, s, e = self.garmin, start.isoformat(), end.isoformat()
        calls = {
            "steps": lambda: g.get_daily_steps(s, e),
            "rhr": lambda: g.get_rhr_daily(s, e),
            "sleep": lambda: g.get_sleep_daily(s, e),
            "vo2max": lambda: g.get_max_metrics_range(s, e),
            "weight": lambda: g.get_body_composition(s, e),
            "bp": lambda: g.get_blood_pressure(s, e),
            "hrv": lambda: g.get_hrv_data_range(s, e),
        }
        try:
            return calls[kind]()
        except Exception as e:
            raise _translate(e) from e

    def gear(self) -> Any:
        try:
            return self.garmin.get_gear(self.garmin.profile_id)
        except Exception as e:
            raise _translate(e) from e

    def gear_activities(self, uuid: str) -> Any:
        try:
            return self.garmin.get_gear_activities(uuid, 1000)
        except Exception as e:
            raise _translate(e) from e

    def dump_tokens(self) -> str:
        return self.garmin.client.dumps()


class _ConnectLogin:
    def __init__(self) -> None:
        self.garmin: Any = None

    def start(self, email: str, password: str) -> bool:
        from garminconnect import Garmin

        try:
            self.garmin = Garmin(email, password, return_on_mfa=True)
            status, _ = self.garmin.login()
        except Exception as e:
            raise _translate(e) from e
        return status == "needs_mfa"

    def finish_mfa(self, code: str) -> None:
        try:
            self.garmin.resume_login(None, code.strip())
        except Exception as e:
            raise _translate(e) from e

    def tokens(self) -> str:
        return self.garmin.client.dumps()


class ConnectBackend:
    """The real thing, via the unofficial ``garminconnect`` library."""

    def new_login(self) -> LoginSession:
        return _ConnectLogin()

    def from_tokens(self, tokens: str) -> GarminClient:
        from garminconnect import Garmin

        garmin = Garmin()
        try:
            garmin.login(tokens)  # JSON token string; refreshes if needed
        except Exception as e:
            raise _translate(e) from e
        return _ConnectClient(garmin)
