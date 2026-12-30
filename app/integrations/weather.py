"""Historical weather per tour from Open-Meteo (free, no key; https://open-meteo.com).

One request per tour (or per place and day range shared by several tours): hourly values at
the middle of the tour's bounding box, rounded to ~5 km (the model grid is ~10 km anyway, and
the exact home address never leaves the server). Older tours come from the archive (ERA5,
about a week behind), recent ones from the forecast API, which keeps the past months.

``summarize`` turns the hours of the tour into one line: a category (clear, cloudy, fog,
rain, snow, storm), temperatures, precipitation, snow and wind. Pure function, tested.
"""

import logging
import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import httpx

from app.config import Settings
from app.i18n import tr

log = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(15.0, connect=5.0)
GRID = 0.05  # degrees the place is rounded to (privacy, shared requests)
ARCHIVE_LAG_DAYS = 6  # the archive is about five days behind
HOURLY = "temperature_2m,precipitation,snowfall,weather_code,wind_speed_10m,wind_gusts_10m"

_transport: httpx.AsyncBaseTransport | None = None  # tests plug in a fake Open-Meteo

# WMO weather codes -> category; the order is the severity (the worst hour can decide)
CATEGORIES = ("clear", "cloudy", "fog", "rain", "snow", "storm")
LABELS = {
    "clear": "Sonnig", "cloudy": "Bewölkt", "fog": "Nebel", "rain": "Regen", "snow": "Schnee",
    "storm": "Gewitter",
}  # fmt: skip


class WeatherError(RuntimeError):
    pass


class WeatherRateLimited(WeatherError):
    pass


def code_category(code: int | None) -> str | None:
    if code is None:
        return None
    if code <= 1:
        return "clear"
    if code <= 3:
        return "cloudy"
    if code in (45, 48):
        return "fog"
    if 71 <= code <= 77 or code in (85, 86):
        return "snow"
    if code >= 95:
        return "storm"
    if 51 <= code <= 67 or 80 <= code <= 82:
        return "rain"
    return None


@dataclass(frozen=True)
class Weather:
    cat: str | None
    temp_avg: float | None = None
    temp_min: float | None = None
    temp_max: float | None = None
    precip: float | None = None
    snow: float | None = None
    wind_max: float | None = None
    gust_max: float | None = None


NO_DATA = Weather(None)


def place_key(lat: float, lon: float, start: float, end: float) -> str:
    """What a tour's weather depends on: the rounded place and the hours."""
    lat_r, lon_r = round(lat / GRID) * GRID, round(lon / GRID) * GRID
    return f"{lat_r:.2f},{lon_r:.2f},{int(start // 3600)},{math.ceil(end / 3600)}"


def summarize(hourly: dict, start: float, end: float) -> Weather:
    """The weather of the hours the tour touches (unix times, hourly arrays as Open-Meteo
    sends them with ``timeformat=unixtime``)."""
    times = hourly.get("time") or []
    first, last = start // 3600 * 3600, max(start, end)
    idx = [i for i, t in enumerate(times) if isinstance(t, int | float) and first <= t <= last]
    if not idx:
        return NO_DATA

    def values(key: str) -> list[float]:
        col = hourly.get(key) or []
        return [col[i] for i in idx if i < len(col) and isinstance(col[i], int | float)]

    temps, precip, snow = values("temperature_2m"), values("precipitation"), values("snowfall")
    codes = [int(c) for c in values("weather_code")]
    cats = [c for c in (code_category(c) for c in codes) if c]
    if not temps and not cats:
        return NO_DATA
    precip_sum, snow_sum = sum(precip), sum(snow)
    n = len(cats) or 1

    def share(cat: str) -> float:
        return sum(1 for c in cats if c == cat) / n

    # the worst that really mattered: a thunderstorm hour; snow or rain that fell (or most
    # hours say so); fog for most of the time; else clouds or sun, whichever dominates
    if "storm" in cats:
        cat = "storm"
    elif snow_sum >= 0.5 or share("snow") >= 0.3:
        cat = "snow"
    elif precip_sum >= 1.0 or share("rain") >= 0.3:
        cat = "rain"
    elif share("fog") >= 0.5:
        cat = "fog"
    elif cats:
        cat = "cloudy" if share("cloudy") + share("fog") + share("rain") > 0.5 else "clear"
    else:
        cat = None
    winds, gusts = values("wind_speed_10m"), values("wind_gusts_10m")
    return Weather(
        cat=cat,
        temp_avg=round(sum(temps) / len(temps), 1) if temps else None,
        temp_min=round(min(temps), 1) if temps else None,
        temp_max=round(max(temps), 1) if temps else None,
        precip=round(precip_sum, 1) if precip else None,
        snow=round(snow_sum, 1) if snow else None,
        wind_max=round(max(winds)) if winds else None,
        gust_max=round(max(gusts)) if gusts else None,
    )


def day_range(start: float, end: float) -> tuple[date, date]:
    """The UTC days the tour touches (the request asks for whole days in GMT)."""
    return (
        datetime.fromtimestamp(start, UTC).date(),
        datetime.fromtimestamp(max(start, end), UTC).date(),
    )


class WeatherClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self._http = httpx.AsyncClient(
            timeout=TIMEOUT, transport=transport or _transport,
            headers={"User-Agent": settings.geocoder_user_agent},
        )  # fmt: skip

    @property
    def enabled(self) -> bool:
        return bool(self.settings.weather_url)

    async def close(self) -> None:
        await self._http.aclose()

    async def hourly(self, lat: float, lon: float, first: date, last: date) -> dict:
        """Hourly values for the rounded place over the days (archive or, for the last days,
        the forecast API's past)."""
        recent = last > datetime.now(UTC).date() - timedelta(days=ARCHIVE_LAG_DAYS)
        url = self.settings.weather_recent_url if recent else self.settings.weather_url
        if not url:
            raise WeatherError(tr("Wetter ist abgeschaltet."))
        params = {
            "latitude": f"{round(lat / GRID) * GRID:.2f}",
            "longitude": f"{round(lon / GRID) * GRID:.2f}",
            "start_date": first.isoformat(), "end_date": last.isoformat(),
            "hourly": HOURLY, "timeformat": "unixtime", "timezone": "GMT",
            "wind_speed_unit": "kmh",
        }  # fmt: skip
        try:
            res = await self._http.get(url, params=params)
        except httpx.HTTPError as e:
            raise WeatherError(tr("Open-Meteo nicht erreichbar ({0})", type(e).__name__)) from e
        if res.status_code == 429:
            raise WeatherRateLimited(tr("Open-Meteo: zu viele Anfragen"))
        if res.status_code >= 400:
            raise WeatherError(tr("Open-Meteo antwortet {0}", res.status_code))
        try:
            data = res.json()
        except ValueError as e:
            raise WeatherError(tr("Open-Meteo: keine gültige Antwort")) from e
        hourly = data.get("hourly") if isinstance(data, dict) else None
        return hourly if isinstance(hourly, dict) else {}


ICONS = {
    "clear": "wb_sunny", "cloudy": "cloud", "fog": "blur_on", "rain": "umbrella",
    "snow": "ac_unit", "storm": "thunderstorm",
}  # fmt: skip


def _num(v: float) -> str:
    return f"{v:.0f}".replace("-", "−")


def describe(row) -> tuple[str, str]:
    """(icon, text) for the details: "Regen · 12 °C (9 bis 15 °C) · 6 mm · Wind bis 22 km/h,
    Böen 41 km/h"."""
    parts = [tr(LABELS.get(row["cat"], ""))]
    if row["temp_avg"] is not None:
        temp = f"{_num(row['temp_avg'])} °C"
        if row["temp_min"] is not None and row["temp_max"] - row["temp_min"] >= 2:
            temp += tr(" ({0} bis {1} °C)", _num(row["temp_min"]), _num(row["temp_max"]))
        parts.append(temp)
    if row["snow"]:
        parts.append(tr("{0:.0f} cm Schnee", row["snow"]))
    elif row["precip"] and row["precip"] >= 0.5:
        parts.append(tr("{0:.0f} mm Niederschlag", row["precip"]))
    if row["wind_max"] is not None:
        wind = tr("Wind bis {0:.0f} km/h", row["wind_max"])
        if row["gust_max"] is not None and row["gust_max"] > row["wind_max"] + 10:
            wind += tr(", Böen {0:.0f} km/h", row["gust_max"])
        parts.append(wind)
    return ICONS.get(row["cat"], "cloud"), " · ".join(p for p in parts if p)
