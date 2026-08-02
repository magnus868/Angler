"""Hourly conditions: the Open-Meteo client, an on-disk cache, and the
simulated fallback used for demos and offline testing.

Open-Meteo needs no API key and no account.  Two endpoints are used: the
standard forecast API for pressure, wind, cloud and air temperature, and the
marine API for sea surface temperature and wave height.
"""

from __future__ import annotations

import json
import math
import os
import random
import time as time_module
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable, Optional
from zoneinfo import ZoneInfo

from .spots import Spot

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
USER_AGENT = "angler-sea-trout-forecast/1.0 (+https://github.com/magnus868/Angler)"
CACHE_TTL_SECONDS = 30 * 60
REQUEST_TIMEOUT_SECONDS = 20


class ForecastUnavailable(RuntimeError):
    """Raised when live conditions could not be fetched."""


@dataclass(frozen=True)
class HourConditions:
    """Everything the scoring model knows about one hour."""

    time: datetime  # local to the spot
    pressure_hpa: Optional[float] = None
    pressure_trend_3h: Optional[float] = None  # hPa change over the previous 3 h
    wind_speed_ms: Optional[float] = None
    wind_gust_ms: Optional[float] = None
    wind_from_deg: Optional[float] = None
    cloud_cover_pct: Optional[float] = None
    air_temp_c: Optional[float] = None
    precipitation_mm: Optional[float] = None
    water_temp_c: Optional[float] = None
    wave_height_m: Optional[float] = None


@dataclass
class ConditionSeries:
    """An hourly series plus a note about where it came from."""

    spot: Spot
    hours: list[HourConditions]
    source: str
    simulated: bool = False
    warnings: list[str] = field(default_factory=list)

    def window(self, start: datetime, end: datetime) -> list[HourConditions]:
        return [hour for hour in self.hours if start <= hour.time < end]


# ---------------------------------------------------------------------------
# Live fetch
# ---------------------------------------------------------------------------


def _get_json(url: str, params: dict[str, object]) -> dict:
    query = urllib.parse.urlencode(params, doseq=True)
    request = urllib.request.Request(
        f"{url}?{query}", headers={"User-Agent": USER_AGENT}
    )
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:  # pragma: no cover - network path
        raise ForecastUnavailable(
            f"{urllib.parse.urlsplit(url).netloc} returned HTTP {error.code}"
        ) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:  # pragma: no cover
        raise ForecastUnavailable(
            f"could not reach {urllib.parse.urlsplit(url).netloc}: {error}"
        ) from error


def cache_path(spot: Spot, days: int) -> Path:
    root = Path(
        os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")
    ) / "angler"
    return root / f"{spot.key}-{days}d.json"


def _read_cache(path: Path, max_age: Optional[float]) -> Optional[dict]:
    try:
        raw = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if max_age is not None and time_module.time() - raw.get("fetched_at", 0) > max_age:
        return None
    return raw


def _write_cache(path: Path, payload: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), "utf-8")
    except OSError:  # a broken cache must never break the forecast
        pass


def fetch_raw(spot: Spot, days: int) -> dict:
    """Fetch the two Open-Meteo payloads for ``spot``."""
    common = {
        "latitude": round(spot.latitude, 4),
        "longitude": round(spot.longitude, 4),
        "timezone": spot.timezone,
        "forecast_days": days,
    }
    weather = _get_json(
        FORECAST_URL,
        {
            **common,
            "hourly": ",".join(
                (
                    "temperature_2m",
                    "pressure_msl",
                    "wind_speed_10m",
                    "wind_gusts_10m",
                    "wind_direction_10m",
                    "cloud_cover",
                    "precipitation",
                )
            ),
            "wind_speed_unit": "ms",
        },
    )
    warnings: list[str] = []
    try:
        marine = _get_json(
            MARINE_URL,
            {**common, "hourly": "sea_surface_temperature,wave_height"},
        )
    except ForecastUnavailable as error:
        marine = {}
        warnings.append(f"marine data unavailable ({error})")
    return {
        "fetched_at": time_module.time(),
        "weather": weather,
        "marine": marine,
        "warnings": warnings,
    }


def _series_from_payload(spot: Spot, payload: dict, source: str) -> ConditionSeries:
    tz = ZoneInfo(spot.timezone)
    weather = payload.get("weather", {}).get("hourly", {})
    marine = payload.get("marine", {}).get("hourly", {})
    times = weather.get("time") or []
    if not times:
        raise ForecastUnavailable("forecast response contained no hourly data")

    marine_index = {stamp: i for i, stamp in enumerate(marine.get("time") or [])}

    def column(source_dict: dict, name: str) -> list:
        return source_dict.get(name) or []

    def value(values: list, index: int) -> Optional[float]:
        if index < len(values) and values[index] is not None:
            return float(values[index])
        return None

    pressures = column(weather, "pressure_msl")
    hours: list[HourConditions] = []
    for index, stamp in enumerate(times):
        moment = datetime.fromisoformat(stamp).replace(tzinfo=tz)
        pressure = value(pressures, index)
        trend = None
        if pressure is not None and index >= 3:
            earlier = value(pressures, index - 3)
            if earlier is not None:
                trend = round(pressure - earlier, 2)
        m_index = marine_index.get(stamp)
        hours.append(
            HourConditions(
                time=moment,
                pressure_hpa=pressure,
                pressure_trend_3h=trend,
                wind_speed_ms=value(column(weather, "wind_speed_10m"), index),
                wind_gust_ms=value(column(weather, "wind_gusts_10m"), index),
                wind_from_deg=value(column(weather, "wind_direction_10m"), index),
                cloud_cover_pct=value(column(weather, "cloud_cover"), index),
                air_temp_c=value(column(weather, "temperature_2m"), index),
                precipitation_mm=value(column(weather, "precipitation"), index),
                water_temp_c=(
                    value(column(marine, "sea_surface_temperature"), m_index)
                    if m_index is not None
                    else None
                ),
                wave_height_m=(
                    value(column(marine, "wave_height"), m_index)
                    if m_index is not None
                    else None
                ),
            )
        )

    warnings = list(payload.get("warnings") or [])
    if not any(hour.water_temp_c is not None for hour in hours):
        warnings.append(
            "no sea surface temperature for this point — water temperature "
            "left out of the score"
        )
    return ConditionSeries(spot=spot, hours=hours, source=source, warnings=warnings)


def load_conditions(
    spot: Spot,
    days: int = 3,
    *,
    use_cache: bool = True,
    offline: bool = False,
    simulate: bool = False,
) -> ConditionSeries:
    """Get hourly conditions, preferring live data and falling back gracefully."""
    if simulate:
        return simulated_conditions(spot, days)

    path = cache_path(spot, days)
    if use_cache:
        cached = _read_cache(path, CACHE_TTL_SECONDS)
        if cached:
            age_minutes = int((time_module.time() - cached["fetched_at"]) / 60)
            return _series_from_payload(
                spot, cached, f"Open-Meteo (cached {age_minutes} min ago)"
            )

    if offline:
        stale = _read_cache(path, None)
        if stale is None:
            raise ForecastUnavailable("offline mode and nothing in the cache")
        age_hours = (time_module.time() - stale["fetched_at"]) / 3600.0
        return _series_from_payload(
            spot, stale, f"Open-Meteo (stale cache, {age_hours:.1f} h old)"
        )

    payload = fetch_raw(spot, days)
    _write_cache(path, payload)
    return _series_from_payload(spot, payload, "Open-Meteo (live)")


# ---------------------------------------------------------------------------
# Simulated conditions
# ---------------------------------------------------------------------------


def simulated_conditions(spot: Spot, days: int = 3, seed: Optional[int] = None) -> ConditionSeries:
    """Plausible-but-invented weather, for demos and tests.

    It is a rough North Atlantic pattern -- a frontal system tracking through,
    with pressure falling then rising behind it -- not a forecast.  The score
    it produces is real; the weather it scores is not.
    """
    tz = ZoneInfo(spot.timezone)
    # Start at local midnight, so a "3 day" simulation covers three calendar
    # days exactly as Open-Meteo's forecast_days=3 does.
    start = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    # zlib.crc32 rather than hash(): the built-in is salted per process, and a
    # demo that reshuffles itself every time you run it is no use for comparing
    # anything.
    rng = random.Random(
        seed
        if seed is not None
        else int(start.timestamp() // 86400) ^ zlib.crc32(spot.key.encode())
    )

    # Seasonal sea temperature for the Faroes: coldest in March, warmest in August.
    day_of_year = start.timetuple().tm_yday
    seasonal = math.cos((day_of_year - 225) / 365.0 * 2 * math.pi)
    base_water = 8.6 + 2.6 * seasonal
    base_air = 8.0 + 4.5 * seasonal

    front_hour = rng.uniform(18, 40)
    wind_base = rng.uniform(120, 260)
    hours: list[HourConditions] = []
    pressures: list[float] = []
    for index in range(days * 24):
        moment = start + timedelta(hours=index)
        # Pressure: a trough passing at ``front_hour``.
        distance = (index - front_hour) / 16.0
        pressure = round(1016.0 - 14.0 / (1.0 + distance * distance) + rng.gauss(0, 0.25), 1)
        pressures.append(pressure)
        # Derive the trend from the published (rounded) values, exactly as the
        # real parser does, so the numbers on screen reconcile with each other.
        trend = round(pressure - pressures[index - 3], 2) if index >= 3 else None

        frontal = math.exp(-((index - front_hour) ** 2) / 200.0)
        wind = 3.4 + 7.5 * frontal + rng.gauss(0, 0.7)
        wind = max(0.4, wind)
        direction = (wind_base + 70.0 * math.tanh((index - front_hour) / 10.0)) % 360.0

        daily = math.sin((moment.hour - 9) / 24.0 * 2 * math.pi)
        cloud = max(0.0, min(100.0, 55.0 + 45.0 * frontal + rng.gauss(0, 18) - 8 * daily))
        hours.append(
            HourConditions(
                time=moment,
                pressure_hpa=pressure,
                pressure_trend_3h=trend,
                wind_speed_ms=round(wind, 1),
                wind_gust_ms=round(wind * rng.uniform(1.25, 1.6), 1),
                wind_from_deg=round(direction, 0),
                cloud_cover_pct=round(cloud),
                air_temp_c=round(base_air + 2.2 * daily + rng.gauss(0, 0.4), 1),
                precipitation_mm=round(max(0.0, (frontal - 0.45) * rng.uniform(0, 6)), 1),
                water_temp_c=round(base_water + 0.35 * math.sin(index / 30.0), 1),
                wave_height_m=round(max(0.15, 0.35 + 1.5 * frontal + rng.gauss(0, 0.12)), 2),
            )
        )

    return ConditionSeries(
        spot=spot,
        hours=hours,
        source="simulated conditions",
        simulated=True,
        warnings=["SIMULATED WEATHER — invented data, not a real forecast"],
    )


def summarise_wind(degrees: Optional[float]) -> str:
    """Compass point a wind direction is blowing *from*."""
    if degrees is None:
        return "?"
    points = (
        "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
        "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
    )
    return points[int((degrees % 360.0) / 22.5 + 0.5) % 16]


def mean(values: Iterable[Optional[float]]) -> Optional[float]:
    present = [value for value in values if value is not None]
    return sum(present) / len(present) if present else None
