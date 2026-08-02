"""Assembling the day-by-day forecast."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from . import astro, solunar
from .conditions import ConditionSeries
from .scoring import DayForecast, HourScore, best_windows, score_hour
from .spots import Spot


@dataclass(frozen=True)
class Forecast:
    spot: Spot
    generated_at: datetime
    days: list[DayForecast]
    source: str
    simulated: bool
    warnings: list[str]

    @property
    def all_hours(self) -> list[HourScore]:
        return [hour for day in self.days for hour in day.hours]

    def upcoming(self, now: Optional[datetime] = None) -> list[HourScore]:
        moment = now or self.generated_at
        return [hour for hour in self.all_hours if hour.time >= moment - timedelta(hours=1)]


def build_forecast(
    series: ConditionSeries,
    *,
    from_now: bool = True,
    days: Optional[int] = None,
) -> Forecast:
    """Score every hour in ``series`` and group it into days."""
    spot = series.spot
    tz = ZoneInfo(spot.timezone)
    now = datetime.now(tz)

    hours = sorted(series.hours, key=lambda hour: hour.time)
    if from_now:
        upcoming = [hour for hour in hours if hour.time >= now - timedelta(hours=1)]
        # If the whole series is in the past (a stale cache, say), score it
        # anyway rather than showing nothing.
        hours = upcoming or hours

    if not hours:
        return Forecast(
            spot=spot,
            generated_at=now,
            days=[],
            source=series.source,
            simulated=series.simulated,
            warnings=list(series.warnings),
        )

    windows = solunar.periods_between(
        hours[0].time - timedelta(hours=2), hours[-1].time + timedelta(hours=2), spot
    )

    by_day: dict[date, list[HourScore]] = {}
    moons: dict[date, solunar.MoonDay] = {}
    for hour in hours:
        day = hour.time.date()
        if day not in moons:
            moons[day] = solunar.moon_day(day, spot)
        by_day.setdefault(day, []).append(score_hour(hour, spot, windows, moons[day]))

    forecast_days: list[DayForecast] = []
    for day in sorted(by_day):
        day_start = datetime.combine(day, time(0, 0), tzinfo=tz)
        sun = astro.body_events(
            "sun", day_start, day_start + timedelta(days=1), spot.latitude, spot.longitude
        )
        scored = by_day[day]
        forecast_days.append(
            DayForecast(
                date=day_start,
                moon=moons[day],
                hours=scored,
                windows=best_windows(scored),
                sunrise=sun.rise.astimezone(tz) if sun.rise else None,
                sunset=sun.set.astimezone(tz) if sun.set else None,
            )
        )

    if days is not None:
        forecast_days = forecast_days[:days]

    return Forecast(
        spot=spot,
        generated_at=now,
        days=forecast_days,
        source=series.source,
        simulated=series.simulated,
        warnings=list(series.warnings),
    )


def to_dict(forecast: Forecast) -> dict:
    """A JSON-serialisable view of the whole forecast."""

    def stamp(moment: Optional[datetime]) -> Optional[str]:
        return moment.isoformat(timespec="minutes") if moment else None

    return {
        "spot": {
            "key": forecast.spot.key,
            "name": forecast.spot.name,
            "latitude": forecast.spot.latitude,
            "longitude": forecast.spot.longitude,
            "shore_facing": forecast.spot.shore_facing,
            "timezone": forecast.spot.timezone,
        },
        "generated_at": stamp(forecast.generated_at),
        "source": forecast.source,
        "simulated": forecast.simulated,
        "warnings": forecast.warnings,
        "days": [
            {
                "date": day.date.date().isoformat(),
                "day_score": day.day_score,
                "rating": day.rating,
                "sunrise": stamp(day.sunrise),
                "sunset": stamp(day.sunset),
                "moon": {
                    "phase": day.moon.phase,
                    "illumination": round(day.moon.illumination, 3),
                    "rise": stamp(day.moon.moonrise),
                    "set": stamp(day.moon.moonset),
                    "overhead": stamp(day.moon.overhead),
                    "underfoot": stamp(day.moon.underfoot),
                    "distance_km": round(day.moon.distance_km),
                },
                "windows": [
                    {
                        "start": stamp(window.start),
                        "end": stamp(window.end),
                        "peak": stamp(window.peak),
                        "peak_score": window.peak_score,
                        "mean_score": window.mean_score,
                        "rating": window.rating,
                        "reason": window.reason,
                    }
                    for window in day.windows
                ],
                "hours": [
                    {
                        "time": stamp(hour.time),
                        "score": hour.score,
                        "rating": hour.rating,
                        "solunar_period": (
                            hour.solunar_period.label if hour.solunar_period else None
                        ),
                        "factors": {
                            factor.name: {
                                "value": (
                                    round(factor.value, 3)
                                    if factor.value is not None
                                    else None
                                ),
                                "weight": factor.weight,
                                "note": factor.note,
                            }
                            for factor in hour.factors
                        },
                        "conditions": {
                            "pressure_hpa": hour.hour.pressure_hpa,
                            "pressure_trend_3h": hour.hour.pressure_trend_3h,
                            "wind_speed_ms": hour.hour.wind_speed_ms,
                            "wind_gust_ms": hour.hour.wind_gust_ms,
                            "wind_from_deg": hour.hour.wind_from_deg,
                            "cloud_cover_pct": hour.hour.cloud_cover_pct,
                            "air_temp_c": hour.hour.air_temp_c,
                            "water_temp_c": hour.hour.water_temp_c,
                            "wave_height_m": hour.hour.wave_height_m,
                            "precipitation_mm": hour.hour.precipitation_mm,
                        },
                    }
                    for hour in day.hours
                ],
            }
            for day in forecast.days
        ],
    }
