"""Turning conditions into a sea trout score.

Five factors, weighted, each scored 0..1 and each able to say why.  The
weights below are opinionated and meant for sea trout (*sjóbirtingur*) fished
from a Faroese beach: fish that hunt sandeel, shrimp and gammarus in shallow
water, that hate flat calm bright days, and that switch on in low light and a
bit of chop.

Any factor whose data is missing drops out and the remaining weights are
renormalised, so a spot with no sea surface temperature still gets a sensible
score from the other four.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional, Sequence

from . import astro, solunar
from .conditions import HourConditions, summarise_wind
from .solunar import MoonDay, Period
from .spots import Spot

WEIGHTS = {
    "Solunar": 22.0,
    "Wind": 22.0,
    "Light & cloud": 20.0,
    "Pressure": 18.0,
    "Water temp": 18.0,
}

# How much each factor is worth as an explanation of a *single hour*, used
# only when choosing which one to name in the one-line summary.
HEADLINE_BIAS = {"Water temp": 0.4, "Pressure": 0.8}

RATINGS = (
    (82.0, "PRIME"),
    (66.0, "GOOD"),
    (48.0, "FAIR"),
    (30.0, "SLOW"),
    (0.0, "POOR"),
)

# The weighted average of the five factors lives in a narrow band in practice:
# something is always half-decent, and something is always wrong.  Left raw, a
# dead flat bright noon and a perfect falling-barometer dusk would come out
# 0.50 and 0.83, and every hour would read "good".  These anchors stretch that
# working band across the full 0-100 scale so the ratings actually separate.
# Calibrated against the scenario grid in tests/test_scoring.py.
RAW_FLOOR = 0.32
RAW_CEILING = 0.92


def stretch(raw: float) -> float:
    """Map a raw weighted average (roughly 0.2 .. 0.95) onto 0 .. 100."""
    scaled = (raw - RAW_FLOOR) / (RAW_CEILING - RAW_FLOOR)
    return max(0.0, min(1.0, scaled)) * 100.0


def rating_for(score: float) -> str:
    for threshold, name in RATINGS:
        if score >= threshold:
            return name
    return "POOR"  # pragma: no cover - unreachable, the table ends at 0


def _interpolate(table: Sequence[tuple[float, float]], x: float) -> float:
    """Piecewise-linear lookup over an ascending table of (x, y) points."""
    if x <= table[0][0]:
        return table[0][1]
    if x >= table[-1][0]:
        return table[-1][1]
    for (x0, y0), (x1, y1) in zip(table, table[1:]):
        if x0 <= x <= x1:
            span = x1 - x0
            return y0 if span == 0 else y0 + (y1 - y0) * (x - x0) / span
    return table[-1][1]  # pragma: no cover


@dataclass(frozen=True)
class Factor:
    name: str
    weight: float
    value: Optional[float]  # 0..1, or None when the input is missing
    note: str

    @property
    def available(self) -> bool:
        return self.value is not None

    @property
    def points(self) -> float:
        return (self.value or 0.0) * self.weight


# ---------------------------------------------------------------------------
# Individual factors
# ---------------------------------------------------------------------------


def score_solunar(state: solunar.SolunarState) -> Factor:
    return Factor("Solunar", WEIGHTS["Solunar"], state.strength, state.note)


PRESSURE_TREND_TABLE = (
    (-4.0, 0.62),
    (-3.0, 0.75),
    (-2.0, 0.95),
    (-1.4, 1.00),
    (-0.7, 0.92),
    (-0.2, 0.76),
    (0.0, 0.68),
    (0.6, 0.58),
    (1.5, 0.45),
    (2.5, 0.35),
    (4.0, 0.28),
)

PRESSURE_LEVEL_TABLE = (
    (980.0, 0.30),
    (995.0, 0.58),
    (1005.0, 0.85),
    (1012.0, 1.00),
    (1018.0, 0.95),
    (1024.0, 0.75),
    (1032.0, 0.55),
    (1040.0, 0.45),
)


def score_pressure(hour: HourConditions) -> Factor:
    weight = WEIGHTS["Pressure"]
    if hour.pressure_hpa is None:
        return Factor("Pressure", weight, None, "no pressure data")

    level = _interpolate(PRESSURE_LEVEL_TABLE, hour.pressure_hpa)
    trend = hour.pressure_trend_3h
    if trend is None:
        return Factor(
            "Pressure",
            weight,
            level,
            f"{hour.pressure_hpa:.0f} hPa, trend unknown",
        )

    trend_score = _interpolate(PRESSURE_TREND_TABLE, trend)
    value = 0.65 * trend_score + 0.35 * level
    if trend <= -1.0:
        shape = "falling — fish often feed ahead of the front"
    elif trend < -0.3:
        shape = "easing off"
    elif trend <= 0.3:
        shape = "steady"
    elif trend < 1.2:
        shape = "rising"
    else:
        shape = "rising hard — classic slow, bright post-frontal spell"
    return Factor(
        "Pressure",
        weight,
        value,
        f"{hour.pressure_hpa:.0f} hPa, {trend:+.1f} hPa/3h, {shape}",
    )


WATER_TEMP_TABLE = (
    (1.0, 0.10),
    (3.0, 0.20),
    (5.0, 0.42),
    (7.0, 0.72),
    (8.5, 0.92),
    (10.0, 1.00),
    (13.0, 1.00),
    (14.5, 0.88),
    (16.0, 0.66),
    (17.5, 0.42),
    (19.0, 0.22),
    (21.0, 0.10),
)


def score_water_temp(hour: HourConditions) -> Factor:
    weight = WEIGHTS["Water temp"]
    temp = hour.water_temp_c
    if temp is None:
        return Factor("Water temp", weight, None, "no sea temperature for this point")
    value = _interpolate(WATER_TEMP_TABLE, temp)
    if temp < 5:
        note = "cold — fish slow, work deeper water and fish slowly"
    elif temp < 8.5:
        note = "cool but fishable"
    elif temp <= 13.5:
        note = "prime feeding range"
    elif temp <= 16:
        note = "warm — best early and late"
    else:
        note = "too warm inshore, fish will hold deeper"
    return Factor("Water temp", weight, value, f"{temp:.1f} °C, {note}")


WIND_SPEED_TABLE = (
    (0.0, 0.30),
    (1.0, 0.46),
    (2.0, 0.66),
    (3.0, 0.86),
    (4.0, 0.97),
    (5.0, 1.00),
    (8.0, 1.00),
    (10.0, 0.84),
    (12.0, 0.64),
    (14.0, 0.45),
    (16.0, 0.28),
    (20.0, 0.12),
)


def relative_wind_angle(wind_from: float, shore_facing: float) -> float:
    """Angle in degrees between the wind and dead-onshore (0 = straight in)."""
    return abs((wind_from - shore_facing + 180.0) % 360.0 - 180.0)


def describe_wind_direction(angle: float) -> str:
    if angle <= 40:
        return "onshore"
    if angle <= 80:
        return "side-onshore"
    if angle <= 110:
        return "cross-shore"
    if angle <= 145:
        return "side-offshore"
    return "offshore"


def score_wind(hour: HourConditions, spot: Spot) -> Factor:
    weight = WEIGHTS["Wind"]
    speed = hour.wind_speed_ms
    if speed is None:
        return Factor("Wind", weight, None, "no wind data")

    speed_score = _interpolate(WIND_SPEED_TABLE, speed)
    if hour.wind_from_deg is None:
        return Factor(
            "Wind", weight, speed_score, f"{speed:.0f} m/s, direction unknown"
        )

    angle = relative_wind_angle(hour.wind_from_deg, spot.shore_facing)
    # Onshore and side-onshore push food into the shallows and put a ripple on
    # the water; offshore flattens it off and is the least useful, but far from
    # hopeless on a beach.
    direction_score = 0.60 + 0.40 * (math.cos(math.radians(angle)) + 1.0) / 2.0
    value = speed_score * (0.62 + 0.38 * direction_score)

    if speed < 1.5:
        shape = "flat calm, hard work"
    elif speed <= 9:
        shape = "good ripple"
    elif speed <= 13:
        shape = "getting lumpy"
    else:
        shape = "too much wind to fish comfortably"
    return Factor(
        "Wind",
        weight,
        min(1.0, value),
        f"{summarise_wind(hour.wind_from_deg)} {speed:.0f} m/s "
        f"({describe_wind_direction(angle)}), {shape}",
    )


LIGHT_TABLE = (
    (-18.0, 0.50),
    (-12.0, 0.58),
    (-6.0, 0.86),
    (-2.0, 1.00),
    (2.0, 1.00),
    (6.0, 0.82),
    (12.0, 0.60),
    (20.0, 0.45),
    (30.0, 0.38),
    (50.0, 0.35),
)


def score_light(hour: HourConditions, spot: Spot) -> Factor:
    weight = WEIGHTS["Light & cloud"]
    sun_alt = astro.sun_altitude(hour.time, spot.latitude, spot.longitude)
    value = _interpolate(LIGHT_TABLE, sun_alt)

    cloud = hour.cloud_cover_pct
    cloud_note = "cloud unknown"
    if cloud is not None:
        fraction = max(0.0, min(1.0, cloud / 100.0))
        if sun_alt > 3.0:
            # Cloud matters most when the sun is up: it takes the glare off the
            # shallows and keeps fish hunting through the middle of the day.
            value += (1.0 - value) * fraction * 0.70
        cloud_note = (
            f"{cloud:.0f}% cloud"
            + (
                ", overcast cover"
                if fraction >= 0.75
                else ", broken cloud"
                if fraction >= 0.35
                else ", bright"
            )
        )

    if sun_alt < -6:
        light_note = "dark"
    elif sun_alt < 0:
        light_note = "twilight — prime low light"
    elif sun_alt < 6:
        light_note = "sun low — prime low light"
    elif sun_alt < 15:
        light_note = "sun up"
    else:
        light_note = "sun high"
    return Factor(
        "Light & cloud", weight, min(1.0, value), f"{light_note}, {cloud_note}"
    )


# ---------------------------------------------------------------------------
# Combining
# ---------------------------------------------------------------------------


GUST_TABLE = ((0.0, 1.0), (15.0, 1.0), (20.0, 0.72), (25.0, 0.50), (32.0, 0.40))
SWELL_TABLE = ((0.0, 1.0), (1.6, 1.0), (2.4, 0.78), (3.2, 0.55), (4.5, 0.40))


def fishability(hour: HourConditions) -> tuple[float, Optional[str]]:
    """Multiplier for conditions that make a beach physically hard to fish.

    Smooth ramps rather than thresholds: an hour of 16.9 m/s gusts and an hour
    of 17.1 m/s are the same session, and a step here would show up as a cliff
    between two adjacent hours of the forecast.
    """
    multiplier = 1.0
    reasons: list[str] = []

    gust = hour.wind_gust_ms if hour.wind_gust_ms is not None else hour.wind_speed_ms
    if gust is not None:
        gust_factor = _interpolate(GUST_TABLE, gust)
        multiplier *= gust_factor
        if gust_factor < 0.95:
            reasons.append(f"gusting {gust:.0f} m/s")

    if hour.wave_height_m is not None:
        swell_factor = _interpolate(SWELL_TABLE, hour.wave_height_m)
        multiplier *= swell_factor
        if swell_factor < 0.95:
            reasons.append(f"{hour.wave_height_m:.1f} m sea running")

    return max(0.35, multiplier), ("; ".join(reasons) if reasons else None)


@dataclass(frozen=True)
class HourScore:
    hour: HourConditions
    score: float  # 0..100
    factors: list[Factor]
    penalty: float
    penalty_note: Optional[str]
    solunar_period: Optional[Period]

    @property
    def time(self) -> datetime:
        return self.hour.time

    @property
    def rating(self) -> str:
        return rating_for(self.score)

    @property
    def in_solunar_period(self) -> bool:
        return self.solunar_period is not None

    def factor(self, name: str) -> Factor:
        for item in self.factors:
            if item.name == name:
                return item
        raise KeyError(name)  # pragma: no cover

    @property
    def headline(self) -> str:
        """The factor doing the most to help or hurt, as a short phrase."""
        available = [factor for factor in self.factors if factor.available]
        if not available:
            return "no data"
        if self.penalty < 0.8 and self.penalty_note:
            return self.penalty_note
        # Solunar is a bonus, not an obstacle: most of the day sits between
        # periods, and "limited by solunar" would be the headline on almost
        # every hour while saying nothing you can act on.  A wind or a sea
        # temperature genuinely working against you is worth naming.
        weak_links = [factor for factor in available if factor.name != "Solunar"]
        if weak_links:
            worst = min(weak_links, key=lambda f: (f.value or 0) * f.weight)
            if (worst.value or 0) < 0.45:
                return f"limited by {worst.name.lower()} — {worst.note}"
        # Name the factor that stands out, not simply the heaviest one: when
        # everything is fine, "wind" every time says nothing, whereas the
        # factor furthest above the rest is the reason this hour beat the
        # others.  Sea temperature barely moves in a day and pressure moves
        # slowly, so they explain a day rather than an hour -- discount them.
        average = sum(f.value or 0 for f in available) / len(available)
        best = max(
            available,
            key=lambda f: ((f.value or 0) - average) * f.weight * HEADLINE_BIAS.get(f.name, 1.0),
        )
        return f"{best.name.lower()} — {best.note}"


def score_hour(
    hour: HourConditions,
    spot: Spot,
    windows: list[Period],
    moon: MoonDay,
) -> HourScore:
    """Score a single hour, 0..100."""
    state = solunar.solunar_state(hour.time, windows, moon)
    factors = [
        score_solunar(state),
        score_wind(hour, spot),
        score_light(hour, spot),
        score_pressure(hour),
        score_water_temp(hour),
    ]
    available = [factor for factor in factors if factor.available]
    total_weight = sum(factor.weight for factor in available)
    raw = sum(factor.points for factor in available) / total_weight if total_weight else 0.0
    penalty, penalty_note = fishability(hour)
    return HourScore(
        hour=hour,
        score=round(max(0.0, min(100.0, stretch(raw) * penalty)), 1),
        factors=factors,
        penalty=penalty,
        penalty_note=penalty_note,
        solunar_period=state.period,
    )


@dataclass(frozen=True)
class Window:
    """A run of consecutive hours worth fishing."""

    start: datetime
    end: datetime
    peak: datetime
    peak_score: float
    mean_score: float
    reason: str

    @property
    def length_hours(self) -> float:
        return (self.end - self.start).total_seconds() / 3600.0

    @property
    def rating(self) -> str:
        return rating_for(self.peak_score)


def best_windows(
    scores: Sequence[HourScore], threshold: Optional[float] = None, limit: int = 3
) -> list[Window]:
    """Group the good hours into contiguous sessions, best first.

    The cutoff floats with the day: on a poor day you still want to be told
    when the least bad couple of hours are, and on a good day you do not want
    to be told the whole day is worth fishing.  A single below-cutoff hour in
    the middle of a run does not split the session -- nobody packs up for an
    hour and comes back.
    """
    if not scores:
        return []
    top = max(score.score for score in scores)
    cutoff = threshold if threshold is not None else max(38.0, top - 18.0)

    windows: list[Window] = []
    run: list[HourScore] = []

    def flush() -> None:
        if not run:
            return
        peak = max(run, key=lambda item: item.score)
        windows.append(
            Window(
                start=run[0].time,
                end=run[-1].time + timedelta(hours=1),
                peak=peak.time,
                peak_score=peak.score,
                mean_score=round(sum(i.score for i in run) / len(run), 1),
                reason=peak.headline,
            )
        )
        run.clear()

    pending_dip: Optional[HourScore] = None
    previous: Optional[HourScore] = None
    for score in scores:
        gap = previous is not None and score.time - previous.time > timedelta(hours=1)
        if gap:
            pending_dip = None
            flush()
        if score.score >= cutoff:
            if run and pending_dip is not None:
                run.append(pending_dip)  # bridge a single sub-cutoff hour
            pending_dip = None
            run.append(score)
        elif run and pending_dip is None and score.score >= cutoff - 12.0:
            pending_dip = score
        else:
            pending_dip = None
            flush()
        previous = score
    flush()

    windows.sort(key=lambda window: (-window.peak_score, window.start))
    return windows[:limit]


@dataclass(frozen=True)
class DayForecast:
    date: datetime
    moon: MoonDay
    hours: list[HourScore]
    windows: list[Window]
    sunrise: Optional[datetime]
    sunset: Optional[datetime]

    @property
    def peak_score(self) -> float:
        return max((hour.score for hour in self.hours), default=0.0)

    @property
    def day_score(self) -> float:
        """The day's headline number: how good its best session looks.

        Averaging the whole day would bury a superb dawn under a dead
        afternoon, and taking the single best hour would call a day prime on
        one lucky hour.  So: the best three consecutive hours -- a session.
        """
        scores = [hour.score for hour in self.hours]
        if not scores:
            return 0.0
        if len(scores) < 3:
            return round(sum(scores) / len(scores), 1)
        best = max(
            sum(scores[index : index + 3]) / 3.0 for index in range(len(scores) - 2)
        )
        return round(best, 1)

    @property
    def rating(self) -> str:
        return rating_for(self.day_score)
