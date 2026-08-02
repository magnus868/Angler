"""Positions of the Sun and Moon, and the rise / set / transit times we build
solunar periods from.

The series used here are the low-precision ones from the Astronomical Almanac
(Sun: ~0.01 deg; Moon: ~0.3 deg in longitude, ~0.2 deg in latitude).  That is
ample for a fishing forecast -- it places moonrise, moonset and lunar transit
within roughly two minutes of the true time, and the solunar windows built on
top of them are one to two hours wide.

Everything in this module works in UTC and plain floats.  Timezone handling
lives in the calling code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

RAD = math.pi / 180.0
J2000 = 2451545.0
DAY = timedelta(days=1)

# Standard altitude of the Sun's centre at rise/set: refraction + semidiameter.
SUN_RISESET_ALTITUDE = -0.8333
CIVIL_TWILIGHT_ALTITUDE = -6.0

MEAN_LUNAR_DISTANCE_KM = 385000.6


# ---------------------------------------------------------------------------
# Time
# ---------------------------------------------------------------------------


def julian_day(moment: datetime) -> float:
    """Julian Day number for an aware datetime (converted to UTC)."""
    if moment.tzinfo is None:
        raise ValueError("julian_day() needs a timezone-aware datetime")
    utc = moment.astimezone(timezone.utc)
    year, month = utc.year, utc.month
    day = (
        utc.day
        + (utc.hour + (utc.minute + (utc.second + utc.microsecond / 1e6) / 60.0) / 60.0)
        / 24.0
    )
    if month <= 2:
        year -= 1
        month += 12
    a = year // 100
    b = 2 - a + a // 4  # Gregorian calendar
    return (
        math.floor(365.25 * (year + 4716))
        + math.floor(30.6001 * (month + 1))
        + day
        + b
        - 1524.5
    )


def from_julian_day(jd: float) -> datetime:
    """Inverse of :func:`julian_day`, returning an aware UTC datetime."""
    z = math.floor(jd + 0.5)
    fraction = (jd + 0.5) - z
    alpha = math.floor((z - 1867216.25) / 36524.25)
    a = z + 1 + alpha - math.floor(alpha / 4)
    b = a + 1524
    c = math.floor((b - 122.1) / 365.25)
    d = math.floor(365.25 * c)
    e = math.floor((b - d) / 30.6001)
    day = b - d - math.floor(30.6001 * e) + fraction
    month = e - 1 if e < 14 else e - 13
    year = c - 4716 if month > 2 else c - 4715
    whole_day = int(math.floor(day))
    seconds = (day - whole_day) * 86400.0
    base = datetime(int(year), int(month), whole_day, tzinfo=timezone.utc)
    return base + timedelta(seconds=round(seconds, 3))


def julian_centuries(jd: float) -> float:
    return (jd - J2000) / 36525.0


def greenwich_mean_sidereal_time(jd: float) -> float:
    """Greenwich mean sidereal time in degrees, normalised to [0, 360)."""
    t = julian_centuries(jd)
    theta = (
        280.46061837
        + 360.98564736629 * (jd - J2000)
        + 0.000387933 * t * t
        - t * t * t / 38710000.0
    )
    return theta % 360.0


def obliquity(t: float) -> float:
    """Mean obliquity of the ecliptic in degrees."""
    return 23.439291 - 0.0130042 * t - 1.64e-7 * t * t + 5.04e-7 * t * t * t


# ---------------------------------------------------------------------------
# Bodies
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Equatorial:
    """Geocentric apparent position of a body."""

    right_ascension: float  # degrees
    declination: float  # degrees
    distance_km: float
    ecliptic_longitude: float  # degrees

    @property
    def horizontal_parallax(self) -> float:
        """Equatorial horizontal parallax in degrees (negligible for the Sun)."""
        return math.degrees(math.asin(6378.14 / self.distance_km))


def _to_equatorial(lon_deg: float, lat_deg: float, distance_km: float, t: float) -> Equatorial:
    eps = obliquity(t) * RAD
    lon = lon_deg * RAD
    lat = lat_deg * RAD
    sin_lon, cos_lon = math.sin(lon), math.cos(lon)
    ra = math.atan2(
        sin_lon * math.cos(eps) - math.tan(lat) * math.sin(eps), cos_lon
    )
    dec = math.asin(
        math.sin(lat) * math.cos(eps) + math.cos(lat) * math.sin(eps) * sin_lon
    )
    return Equatorial(
        right_ascension=math.degrees(ra) % 360.0,
        declination=math.degrees(dec),
        distance_km=distance_km,
        ecliptic_longitude=lon_deg % 360.0,
    )


def sun_position(jd: float) -> Equatorial:
    """Apparent geocentric position of the Sun."""
    t = julian_centuries(jd)
    mean_lon = 280.46646 + 36000.76983 * t + 0.0003032 * t * t
    mean_anomaly = (357.52911 + 35999.05029 * t - 0.0001537 * t * t) * RAD
    eccentricity = 0.016708634 - 0.000042037 * t - 0.0000001267 * t * t
    centre = (
        (1.914602 - 0.004817 * t - 0.000014 * t * t) * math.sin(mean_anomaly)
        + (0.019993 - 0.000101 * t) * math.sin(2 * mean_anomaly)
        + 0.000289 * math.sin(3 * mean_anomaly)
    )
    true_lon = mean_lon + centre
    true_anomaly = mean_anomaly + centre * RAD
    radius_au = (1.000001018 * (1 - eccentricity**2)) / (
        1 + eccentricity * math.cos(true_anomaly)
    )
    # Nutation in longitude + aberration, to apparent longitude.
    omega = (125.04 - 1934.136 * t) * RAD
    apparent_lon = true_lon - 0.00569 - 0.00478 * math.sin(omega)
    return _to_equatorial(apparent_lon, 0.0, radius_au * 149597870.7, t)


def moon_position(jd: float) -> Equatorial:
    """Apparent geocentric position of the Moon (low-precision series)."""
    t = julian_centuries(jd)
    lon = (
        218.32
        + 481267.8813 * t
        + 6.29 * math.sin((134.9 + 477198.85 * t) * RAD)
        - 1.27 * math.sin((259.2 - 413335.38 * t) * RAD)
        + 0.66 * math.sin((235.7 + 890534.23 * t) * RAD)
        + 0.21 * math.sin((269.9 + 954397.70 * t) * RAD)
        - 0.19 * math.sin((357.5 + 35999.05 * t) * RAD)
        - 0.11 * math.sin((186.6 + 966404.05 * t) * RAD)
    )
    lat = (
        5.13 * math.sin((93.3 + 483202.03 * t) * RAD)
        + 0.28 * math.sin((228.2 + 960400.87 * t) * RAD)
        - 0.28 * math.sin((318.3 + 6003.18 * t) * RAD)
        - 0.17 * math.sin((217.6 - 407332.20 * t) * RAD)
    )
    parallax = (
        0.9508
        + 0.0518 * math.cos((134.9 + 477198.85 * t) * RAD)
        + 0.0095 * math.cos((259.2 - 413335.38 * t) * RAD)
        + 0.0078 * math.cos((235.7 + 890534.23 * t) * RAD)
        + 0.0028 * math.cos((269.9 + 954397.70 * t) * RAD)
    )
    distance_km = 6378.14 / math.sin(parallax * RAD)
    return _to_equatorial(lon, lat, distance_km, t)


def moon_illumination(jd: float) -> float:
    """Illuminated fraction of the Moon's disk, 0.0 (new) .. 1.0 (full)."""
    sun = sun_position(jd)
    moon = moon_position(jd)
    sun_ra, sun_dec = sun.right_ascension * RAD, sun.declination * RAD
    moon_ra, moon_dec = moon.right_ascension * RAD, moon.declination * RAD
    elongation = math.acos(
        max(
            -1.0,
            min(
                1.0,
                math.sin(sun_dec) * math.sin(moon_dec)
                + math.cos(sun_dec) * math.cos(moon_dec) * math.cos(sun_ra - moon_ra),
            ),
        )
    )
    phase_angle = math.atan2(
        sun.distance_km * math.sin(elongation),
        moon.distance_km - sun.distance_km * math.cos(elongation),
    )
    return (1.0 + math.cos(phase_angle)) / 2.0


def moon_age_days(jd: float) -> float:
    """Days since the last new moon (0 .. ~29.53), from Sun/Moon elongation."""
    difference = (
        moon_position(jd).ecliptic_longitude - sun_position(jd).ecliptic_longitude
    ) % 360.0
    return difference / 360.0 * 29.530588853


PHASE_NAMES = (
    "New moon",
    "Waxing crescent",
    "First quarter",
    "Waxing gibbous",
    "Full moon",
    "Waning gibbous",
    "Last quarter",
    "Waning crescent",
)


def phase_name(jd: float) -> str:
    """Name of the Moon's phase, using 45-degree-wide bins around each phase."""
    age = moon_age_days(jd)
    index = int((age / 29.530588853 * 8.0) + 0.5) % 8
    return PHASE_NAMES[index]


# ---------------------------------------------------------------------------
# Horizontal coordinates and event searching
# ---------------------------------------------------------------------------


def altitude(position: Equatorial, jd: float, latitude: float, longitude: float) -> float:
    """Geocentric altitude of a body in degrees, east longitude positive."""
    hour_angle = (
        greenwich_mean_sidereal_time(jd) + longitude - position.right_ascension
    ) * RAD
    lat = latitude * RAD
    dec = position.declination * RAD
    sin_alt = math.sin(lat) * math.sin(dec) + math.cos(lat) * math.cos(dec) * math.cos(
        hour_angle
    )
    return math.degrees(math.asin(max(-1.0, min(1.0, sin_alt))))


def hour_angle(position: Equatorial, jd: float, longitude: float) -> float:
    """Local hour angle in degrees, normalised to [-180, 180)."""
    value = greenwich_mean_sidereal_time(jd) + longitude - position.right_ascension
    return (value + 180.0) % 360.0 - 180.0


def sun_altitude(moment: datetime, latitude: float, longitude: float) -> float:
    jd = julian_day(moment)
    return altitude(sun_position(jd), jd, latitude, longitude)


def moon_altitude(moment: datetime, latitude: float, longitude: float) -> float:
    jd = julian_day(moment)
    return altitude(moon_position(jd), jd, latitude, longitude)


def _bisect(fn: Callable[[float], float], lo: float, hi: float, tolerance_days: float) -> float:
    """Root of a monotone-in-the-bracket function, by bisection."""
    f_lo = fn(lo)
    while hi - lo > tolerance_days:
        mid = (lo + hi) / 2.0
        f_mid = fn(mid)
        if (f_lo < 0) == (f_mid < 0):
            lo, f_lo = mid, f_mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def _crossings(
    fn: Callable[[float], float],
    jd_start: float,
    jd_end: float,
    step_minutes: float,
    rising: Optional[bool],
) -> list[float]:
    """Julian days where ``fn`` crosses zero, scanned coarsely then bisected.

    ``rising=True`` keeps upward crossings only, ``False`` downward ones,
    ``None`` keeps both.
    """
    step = step_minutes / 1440.0
    found: list[float] = []
    jd = jd_start
    value = fn(jd)
    while jd < jd_end:
        next_jd = min(jd + step, jd_end)
        next_value = fn(next_jd)
        if value == 0.0:
            value = 1e-12  # avoid an exact-zero sample swallowing the crossing
        if (value < 0) != (next_value < 0):
            upward = value < 0
            if rising is None or rising == upward:
                found.append(_bisect(fn, jd, next_jd, 1.0 / 86400.0))
        jd, value = next_jd, next_value
    return found


@dataclass(frozen=True)
class BodyEvents:
    """Rise, set and culmination times for one body over one local day."""

    rise: Optional[datetime]
    set: Optional[datetime]
    transit: Optional[datetime]  # upper culmination -- body due south/north, highest
    antitransit: Optional[datetime]  # lower culmination -- "underfoot"
    always_up: bool = False
    always_down: bool = False


def _moon_threshold(position: Equatorial) -> float:
    """Altitude of the Moon's centre at rise/set (parallax, refraction, radius)."""
    return 0.7275 * position.horizontal_parallax - 0.5667


def body_events(
    body: str,
    day_start: datetime,
    day_end: datetime,
    latitude: float,
    longitude: float,
) -> BodyEvents:
    """Rise/set/culmination events for ``body`` within [day_start, day_end)."""
    if body == "sun":
        position_of = sun_position

        def threshold(position: Equatorial) -> float:
            return SUN_RISESET_ALTITUDE

    elif body == "moon":
        position_of = moon_position
        threshold = _moon_threshold
    else:  # pragma: no cover - programming error
        raise ValueError(f"unknown body {body!r}")

    jd_start = julian_day(day_start)
    jd_end = julian_day(day_end)

    def altitude_above_horizon(jd: float) -> float:
        position = position_of(jd)
        return altitude(position, jd, latitude, longitude) - threshold(position)

    rises = _crossings(altitude_above_horizon, jd_start, jd_end, 10.0, rising=True)
    sets = _crossings(altitude_above_horizon, jd_start, jd_end, 10.0, rising=False)

    def upper_transit_offset(jd: float) -> float:
        return hour_angle(position_of(jd), jd, longitude)

    # The hour angle sweeps -180 -> +180; upper transit is the upward crossing
    # of zero, lower transit the wrap-around, which we find by shifting by 180.
    def lower_transit_offset(jd: float) -> float:
        return (upper_transit_offset(jd) + 360.0) % 360.0 - 180.0

    transits = _crossings(upper_transit_offset, jd_start, jd_end, 10.0, rising=True)
    antitransits = _crossings(lower_transit_offset, jd_start, jd_end, 10.0, rising=True)

    midday_altitude = altitude_above_horizon((jd_start + jd_end) / 2.0)
    return BodyEvents(
        rise=from_julian_day(rises[0]) if rises else None,
        set=from_julian_day(sets[0]) if sets else None,
        transit=from_julian_day(transits[0]) if transits else None,
        antitransit=from_julian_day(antitransits[0]) if antitransits else None,
        always_up=not rises and not sets and midday_altitude > 0,
        always_down=not rises and not sets and midday_altitude <= 0,
    )


def twilight_events(
    day_start: datetime, day_end: datetime, latitude: float, longitude: float
) -> tuple[Optional[datetime], Optional[datetime]]:
    """Start of civil dawn and end of civil dusk within the given window."""

    def sun_above_civil(jd: float) -> float:
        return (
            altitude(sun_position(jd), jd, latitude, longitude) - CIVIL_TWILIGHT_ALTITUDE
        )

    jd_start, jd_end = julian_day(day_start), julian_day(day_end)
    dawns = _crossings(sun_above_civil, jd_start, jd_end, 10.0, rising=True)
    dusks = _crossings(sun_above_civil, jd_start, jd_end, 10.0, rising=False)
    return (
        from_julian_day(dawns[0]) if dawns else None,
        from_julian_day(dusks[0]) if dusks else None,
    )
