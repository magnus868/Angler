"""Parsing Open-Meteo payloads, caching, and the simulated fallback."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from angler import conditions as module
from angler.conditions import (
    ConditionSeries,
    ForecastUnavailable,
    HourConditions,
    _series_from_payload,
    load_conditions,
    mean,
    simulated_conditions,
    summarise_wind,
)
from angler.spots import NORDRAGOTA as SPOT

TZ = ZoneInfo(SPOT.timezone)


def payload(hours: int = 6, *, marine: bool = True, offset_marine: bool = False) -> dict:
    """A payload shaped exactly like the two Open-Meteo endpoints return."""
    stamps = [
        (datetime(2026, 8, 3, 0, 0) + timedelta(hours=index)).strftime("%Y-%m-%dT%H:%M")
        for index in range(hours)
    ]
    weather = {
        "latitude": 62.2,
        "longitude": -6.75,
        "timezone": "Atlantic/Faroe",
        "hourly": {
            "time": stamps,
            "temperature_2m": [11.0 + index * 0.1 for index in range(hours)],
            "pressure_msl": [1015.0 - index * 0.5 for index in range(hours)],
            "wind_speed_10m": [4.0 + index * 0.2 for index in range(hours)],
            "wind_gusts_10m": [7.0 + index * 0.3 for index in range(hours)],
            "wind_direction_10m": [140 + index for index in range(hours)],
            "cloud_cover": [50 + index for index in range(hours)],
            "precipitation": [0.0] * hours,
        },
    }
    result = {"fetched_at": time.time(), "weather": weather, "marine": {}, "warnings": []}
    if marine:
        marine_stamps = stamps[1:] if offset_marine else stamps
        result["marine"] = {
            "hourly": {
                "time": marine_stamps,
                "sea_surface_temperature": [
                    11.4 + index * 0.05 for index in range(len(marine_stamps))
                ],
                "wave_height": [0.5 + index * 0.05 for index in range(len(marine_stamps))],
            }
        }
    return result


class ParsingTests(unittest.TestCase):
    def test_reads_every_field(self):
        series = _series_from_payload(SPOT, payload(), "test")
        self.assertEqual(len(series.hours), 6)
        first = series.hours[0]
        self.assertEqual(first.time, datetime(2026, 8, 3, 0, 0, tzinfo=TZ))
        self.assertEqual(first.pressure_hpa, 1015.0)
        self.assertEqual(first.wind_speed_ms, 4.0)
        self.assertEqual(first.wind_gust_ms, 7.0)
        self.assertEqual(first.wind_from_deg, 140)
        self.assertEqual(first.cloud_cover_pct, 50)
        self.assertEqual(first.air_temp_c, 11.0)
        self.assertEqual(first.water_temp_c, 11.4)
        self.assertEqual(first.wave_height_m, 0.5)

    def test_times_are_local_to_the_spot(self):
        series = _series_from_payload(SPOT, payload(), "test")
        for hour in series.hours:
            self.assertEqual(hour.time.tzinfo, TZ)

    def test_pressure_trend_looks_back_three_hours(self):
        series = _series_from_payload(SPOT, payload(), "test")
        self.assertIsNone(series.hours[0].pressure_trend_3h)
        self.assertIsNone(series.hours[2].pressure_trend_3h)
        self.assertAlmostEqual(series.hours[3].pressure_trend_3h, -1.5)
        self.assertAlmostEqual(series.hours[5].pressure_trend_3h, -1.5)

    def test_marine_data_is_matched_by_timestamp_not_by_position(self):
        """The marine API can start an hour later; readings must not shift."""
        series = _series_from_payload(SPOT, payload(offset_marine=True), "test")
        self.assertIsNone(series.hours[0].water_temp_c)
        self.assertEqual(series.hours[1].water_temp_c, 11.4)

    def test_missing_marine_data_warns_but_still_works(self):
        series = _series_from_payload(SPOT, payload(marine=False), "test")
        self.assertTrue(all(hour.water_temp_c is None for hour in series.hours))
        self.assertTrue(any("sea surface temperature" in w for w in series.warnings))

    def test_nulls_in_a_column_become_none(self):
        raw = payload()
        raw["weather"]["hourly"]["pressure_msl"][2] = None
        raw["weather"]["hourly"]["cloud_cover"][0] = None
        series = _series_from_payload(SPOT, raw, "test")
        self.assertIsNone(series.hours[2].pressure_hpa)
        self.assertIsNone(series.hours[0].cloud_cover_pct)
        self.assertIsNone(series.hours[5].pressure_trend_3h)

    def test_an_empty_response_is_an_error(self):
        with self.assertRaises(ForecastUnavailable):
            _series_from_payload(SPOT, {"weather": {"hourly": {"time": []}}}, "test")

    def test_upstream_warnings_are_carried_through(self):
        raw = payload(marine=False)
        raw["warnings"] = ["marine data unavailable (timeout)"]
        series = _series_from_payload(SPOT, raw, "test")
        self.assertIn("marine data unavailable (timeout)", series.warnings)


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_fresh_cache_is_used_instead_of_the_network(self):
        path = module.cache_path(SPOT, 3)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload()), "utf-8")
        with mock.patch.object(module, "fetch_raw", side_effect=AssertionError("fetched")):
            series = load_conditions(SPOT, days=3)
        self.assertIn("cached", series.source)
        self.assertEqual(len(series.hours), 6)

    def test_a_stale_cache_is_refetched(self):
        path = module.cache_path(SPOT, 3)
        path.parent.mkdir(parents=True, exist_ok=True)
        stale = payload()
        stale["fetched_at"] = time.time() - module.CACHE_TTL_SECONDS - 60
        path.write_text(json.dumps(stale), "utf-8")
        with mock.patch.object(module, "fetch_raw", return_value=payload()) as fetch:
            series = load_conditions(SPOT, days=3)
        fetch.assert_called_once()
        self.assertEqual(series.source, "Open-Meteo (live)")

    def test_fetching_writes_the_cache(self):
        with mock.patch.object(module, "fetch_raw", return_value=payload()):
            load_conditions(SPOT, days=3)
        self.assertTrue(module.cache_path(SPOT, 3).exists())

    def test_offline_accepts_a_stale_cache(self):
        path = module.cache_path(SPOT, 3)
        path.parent.mkdir(parents=True, exist_ok=True)
        stale = payload()
        stale["fetched_at"] = time.time() - 8 * 3600
        path.write_text(json.dumps(stale), "utf-8")
        with mock.patch.object(module, "fetch_raw", side_effect=AssertionError("fetched")):
            series = load_conditions(SPOT, days=3, offline=True)
        self.assertIn("stale cache", series.source)

    def test_offline_with_no_cache_fails_clearly(self):
        with self.assertRaises(ForecastUnavailable) as caught:
            load_conditions(SPOT, days=3, offline=True)
        self.assertIn("cache", str(caught.exception))

    def test_no_cache_skips_a_perfectly_good_cache(self):
        path = module.cache_path(SPOT, 3)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload()), "utf-8")
        with mock.patch.object(module, "fetch_raw", return_value=payload()) as fetch:
            load_conditions(SPOT, days=3, use_cache=False)
        fetch.assert_called_once()

    def test_a_corrupt_cache_is_ignored(self):
        path = module.cache_path(SPOT, 3)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", "utf-8")
        with mock.patch.object(module, "fetch_raw", return_value=payload()):
            series = load_conditions(SPOT, days=3)
        self.assertEqual(series.source, "Open-Meteo (live)")

    def test_an_unwritable_cache_does_not_break_the_forecast(self):
        with mock.patch.object(
            module.Path, "mkdir", side_effect=OSError("read-only file system")
        ):
            with mock.patch.object(module, "fetch_raw", return_value=payload()):
                series = load_conditions(SPOT, days=3)
        self.assertEqual(len(series.hours), 6)

    def test_different_spots_and_lengths_get_different_cache_files(self):
        self.assertNotEqual(module.cache_path(SPOT, 3), module.cache_path(SPOT, 5))


class FetchTests(unittest.TestCase):
    def test_marine_failure_degrades_instead_of_failing(self):
        def fake_get(url, params):
            if "marine" in url:
                raise ForecastUnavailable("marine-api.open-meteo.com returned HTTP 500")
            return payload()["weather"]

        with mock.patch.object(module, "_get_json", side_effect=fake_get):
            raw = module.fetch_raw(SPOT, 3)
        self.assertEqual(raw["marine"], {})
        self.assertTrue(any("marine data unavailable" in w for w in raw["warnings"]))

    def test_the_request_asks_for_metres_per_second(self):
        seen = {}

        def fake_get(url, params):
            seen[url] = params
            return payload()["weather"] if "marine" not in url else payload()["marine"]

        with mock.patch.object(module, "_get_json", side_effect=fake_get):
            module.fetch_raw(SPOT, 3)
        weather_params = seen[module.FORECAST_URL]
        self.assertEqual(weather_params["wind_speed_unit"], "ms")
        self.assertEqual(weather_params["timezone"], SPOT.timezone)
        self.assertEqual(weather_params["forecast_days"], 3)
        self.assertIn("pressure_msl", weather_params["hourly"])
        self.assertIn(
            "sea_surface_temperature", seen[module.MARINE_URL]["hourly"]
        )


class SimulationTests(unittest.TestCase):
    def test_covers_the_requested_span(self):
        series = simulated_conditions(SPOT, days=3, seed=1)
        self.assertEqual(len(series.hours), 72)
        self.assertTrue(series.simulated)
        self.assertTrue(any("SIMULATED" in w for w in series.warnings))

    def test_is_deterministic_for_a_seed(self):
        first = simulated_conditions(SPOT, days=2, seed=7).hours
        second = simulated_conditions(SPOT, days=2, seed=7).hours
        self.assertEqual(
            [hour.pressure_hpa for hour in first], [hour.pressure_hpa for hour in second]
        )

    def test_values_are_physically_plausible(self):
        series = simulated_conditions(SPOT, days=5, seed=3)
        for hour in series.hours:
            self.assertTrue(960 < hour.pressure_hpa < 1050)
            self.assertTrue(0 <= hour.wind_speed_ms < 40)
            self.assertTrue(0 <= hour.cloud_cover_pct <= 100)
            self.assertTrue(0 <= hour.wind_from_deg < 360)
            self.assertTrue(2 < hour.water_temp_c < 16)
            self.assertGreaterEqual(hour.wind_gust_ms, hour.wind_speed_ms)
            self.assertGreater(hour.wave_height_m, 0)

    def test_hours_are_consecutive_and_ordered(self):
        series = simulated_conditions(SPOT, days=2, seed=5)
        for earlier, later in zip(series.hours, series.hours[1:]):
            self.assertEqual(later.time - earlier.time, timedelta(hours=1))

    def test_pressure_trend_matches_the_pressure_series(self):
        series = simulated_conditions(SPOT, days=2, seed=11)
        hours = series.hours
        for index in range(3, len(hours)):
            self.assertAlmostEqual(
                hours[index].pressure_trend_3h,
                hours[index].pressure_hpa - hours[index - 3].pressure_hpa,
                places=1,
            )

    def test_load_conditions_can_be_asked_for_simulation(self):
        series = load_conditions(SPOT, days=2, simulate=True)
        self.assertTrue(series.simulated)


class HelperTests(unittest.TestCase):
    def test_compass_points(self):
        self.assertEqual(summarise_wind(0), "N")
        self.assertEqual(summarise_wind(90), "E")
        self.assertEqual(summarise_wind(180), "S")
        self.assertEqual(summarise_wind(270), "W")
        self.assertEqual(summarise_wind(135), "SE")
        self.assertEqual(summarise_wind(359), "N")
        self.assertEqual(summarise_wind(None), "?")

    def test_mean_ignores_missing_values(self):
        self.assertEqual(mean([1.0, None, 3.0]), 2.0)
        self.assertIsNone(mean([None, None]))
        self.assertIsNone(mean([]))

    def test_window_selects_a_half_open_range(self):
        series = ConditionSeries(
            spot=SPOT,
            hours=[
                HourConditions(time=datetime(2026, 8, 3, hour, tzinfo=TZ))
                for hour in range(6)
            ],
            source="test",
        )
        picked = series.window(
            datetime(2026, 8, 3, 2, tzinfo=TZ), datetime(2026, 8, 3, 4, tzinfo=TZ)
        )
        self.assertEqual([hour.time.hour for hour in picked], [2, 3])


if __name__ == "__main__":
    unittest.main()
