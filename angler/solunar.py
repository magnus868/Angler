"""Solunar periods.

Solunar theory says fish feed hardest when the Moon is overhead or underfoot
(the *major* periods) and, less strongly, around moonrise and moonset (the
*minor* periods); and that the effect is strongest around new and full moon,
when the Sun and Moon pull together.

The physical mechanism people usually point at is tide -- a lunar transit and
the tidal bulge that follows it are the same clock -- which is exactly why it
is worth having in a beach forecast even though this tool has no tide table.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from . import astro
from .spots import Spot

MAJOR_HALF_WIDTH = timedelta(minutes=60)
MINOR_HALF_WIDTH = timedelta(minutes=45)

MAJOR_PEAK_STRENGTH = 1.0
MINOR_PEAK_STRENGTH = 0.72
BASELINE_STRENGTH = 0.32


@dataclass(frozen=True)
class Period:
    """One solunar window."""

    kind: str  # "major" or "minor"
    label: str  # e.g. "moon overhead"
    start: datetime
    peak: datetime
    end: datetime

    @property
    def peak_strength(self) -> float:
        return MAJOR_PEAK_STRENGTH if self.kind == "major" else MINOR_PEAK_STRENGTH

    def strength_at(self, moment: datetime) -> float:
        """Strength of this window at ``moment``, tapering linearly to nothing."""
        if not self.start <= moment <= self.end:
            return 0.0
        half_width = (
            MAJOR_HALF_WIDTH if self.kind == "major" else MINOR_HALF_WIDTH
        ).total_seconds()
        distance = abs((moment - self.peak).total_seconds())
        taper = max(0.0, 1.0 - (distance / half_width) ** 2)
        return self.peak_strength * taper


@dataclass(frozen=True)
class MoonDay:
    """The Moon's behaviour over one local day at one spot."""

    day: date
    moonrise: Optional[datetime]
    moonset: Optional[datetime]
    overhead: Optional[datetime]
    underfoot: Optional[datetime]
    illumination: float
    phase: str
    distance_km: float

    @property
    def phase_weight(self) -> float:
        """Multiplier for how much the phase favours feeding.

        New and full moon score highest (spring tides, strongest solunar
        signal); the quarters, with their weaker neap tides, score lowest.
        """
        from_full_or_new = min(self.illumination, 1.0 - self.illumination)
        # 0.0 at new/full, 0.5 at the quarters.
        return 1.12 - 0.44 * (from_full_or_new / 0.5)

    @property
    def distance_weight(self) -> float:
        """Small boost when the Moon is near perigee (bigger tides)."""
        ratio = astro.MEAN_LUNAR_DISTANCE_KM / max(self.distance_km, 1.0)
        return min(1.06, max(0.94, 1.0 + (ratio - 1.0) * 0.8))


def _local_day_bounds(day: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(0, 0), tzinfo=tz)
    return start, start + timedelta(days=1)


def moon_day(day: date, spot: Spot) -> MoonDay:
    """Moon events for one local calendar day at ``spot``."""
    tz = ZoneInfo(spot.timezone)
    start, end = _local_day_bounds(day, tz)
    events = astro.body_events("moon", start, end, spot.latitude, spot.longitude)
    noon_jd = astro.julian_day(start + timedelta(hours=12))

    def to_local(moment: Optional[datetime]) -> Optional[datetime]:
        return moment.astimezone(tz) if moment else None

    return MoonDay(
        day=day,
        moonrise=to_local(events.rise),
        moonset=to_local(events.set),
        overhead=to_local(events.transit),
        underfoot=to_local(events.antitransit),
        illumination=astro.moon_illumination(noon_jd),
        phase=astro.phase_name(noon_jd),
        distance_km=astro.moon_position(noon_jd).distance_km,
    )


def periods_for_day(day: date, spot: Spot) -> list[Period]:
    """The major and minor solunar windows anchored to ``day``'s moon events."""
    info = moon_day(day, spot)
    windows: list[Period] = []
    anchors = (
        ("major", "moon overhead", info.overhead, MAJOR_HALF_WIDTH),
        ("major", "moon underfoot", info.underfoot, MAJOR_HALF_WIDTH),
        ("minor", "moonrise", info.moonrise, MINOR_HALF_WIDTH),
        ("minor", "moonset", info.moonset, MINOR_HALF_WIDTH),
    )
    for kind, label, peak, half_width in anchors:
        if peak is None:
            continue
        windows.append(
            Period(
                kind=kind,
                label=label,
                start=peak - half_width,
                peak=peak,
                end=peak + half_width,
            )
        )
    return sorted(windows, key=lambda period: period.start)


def periods_between(start: datetime, end: datetime, spot: Spot) -> list[Period]:
    """Every solunar window overlapping [start, end].

    Days either side are included as well, because a window anchored just
    before local midnight spills into the next day.
    """
    tz = ZoneInfo(spot.timezone)
    first = start.astimezone(tz).date() - timedelta(days=1)
    last = end.astimezone(tz).date() + timedelta(days=1)
    windows: list[Period] = []
    day = first
    while day <= last:
        windows.extend(
            period
            for period in periods_for_day(day, spot)
            if period.end >= start and period.start <= end
        )
        day += timedelta(days=1)
    return sorted(windows, key=lambda period: period.start)


@dataclass(frozen=True)
class SolunarState:
    """How strong the solunar signal is at a single moment."""

    strength: float  # 0..1 after phase weighting
    period: Optional[Period]
    note: str


def solunar_state(
    moment: datetime, windows: list[Period], info: MoonDay
) -> SolunarState:
    """Blend the active window (if any) with the moon-phase weighting."""
    active: Optional[Period] = None
    raw = BASELINE_STRENGTH
    for period in windows:
        value = period.strength_at(moment)
        if value > raw - BASELINE_STRENGTH:
            candidate = BASELINE_STRENGTH + value * (1.0 - BASELINE_STRENGTH)
            if candidate > raw:
                raw, active = candidate, period

    weighted = raw * info.phase_weight * info.distance_weight
    strength = max(0.0, min(1.0, weighted))

    if active is None:
        note = "between solunar periods"
    else:
        minutes = round(abs((moment - active.peak).total_seconds()) / 60.0)
        if minutes <= 7:
            note = f"{active.kind} period at peak ({active.label})"
        elif strength < 0.5:
            note = f"edge of the {active.kind} period ({active.label})"
        else:
            note = (
                f"{active.kind} period ({active.label}, {minutes} min from peak)"
            )
    return SolunarState(strength=strength, period=active, note=note)
