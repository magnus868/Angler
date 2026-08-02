"""The scoring model, including the calibration the ratings depend on."""

from __future__ import annotations

import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from angler import scoring, solunar
from angler.conditions import HourConditions
from angler.scoring import (
    _interpolate,
    best_windows,
    describe_wind_direction,
    fishability,
    rating_for,
    relative_wind_angle,
    score_hour,
    score_light,
    score_pressure,
    score_water_temp,
    score_wind,
    stretch,
)
from angler.spots import NORDRAGOTA as SPOT

TZ = ZoneInfo(SPOT.timezone)
DAY = date(2026, 8, 3)


def conditions(**overrides) -> HourConditions:
    base = dict(
        time=datetime(2026, 8, 3, 21, 0, tzinfo=TZ),
        pressure_hpa=1012.0,
        pressure_trend_3h=-1.0,
        wind_speed_ms=5.0,
        wind_gust_ms=7.0,
        wind_from_deg=SPOT.shore_facing,
        cloud_cover_pct=70.0,
        air_temp_c=12.0,
        water_temp_c=11.0,
        wave_height_m=0.6,
    )
    base.update(overrides)
    return HourConditions(**base)


class InterpolationTests(unittest.TestCase):
    table = ((0.0, 0.0), (10.0, 1.0), (20.0, 0.0))

    def test_clamps_outside_the_table(self):
        self.assertEqual(_interpolate(self.table, -5), 0.0)
        self.assertEqual(_interpolate(self.table, 99), 0.0)

    def test_interpolates_between_points(self):
        self.assertAlmostEqual(_interpolate(self.table, 5.0), 0.5)
        self.assertAlmostEqual(_interpolate(self.table, 15.0), 0.5)
        self.assertAlmostEqual(_interpolate(self.table, 10.0), 1.0)

    def test_is_continuous(self):
        previous = _interpolate(self.table, 0.0)
        x = 0.0
        while x <= 20.0:
            current = _interpolate(self.table, x)
            self.assertLess(abs(current - previous), 0.02)
            previous = current
            x += 0.1


class RatingTests(unittest.TestCase):
    def test_bands(self):
        self.assertEqual(rating_for(95), "PRIME")
        self.assertEqual(rating_for(82), "PRIME")
        self.assertEqual(rating_for(81.9), "GOOD")
        self.assertEqual(rating_for(66), "GOOD")
        self.assertEqual(rating_for(48), "FAIR")
        self.assertEqual(rating_for(30), "SLOW")
        self.assertEqual(rating_for(0), "POOR")

    def test_stretch_maps_the_working_band_onto_the_scale(self):
        self.assertEqual(stretch(scoring.RAW_FLOOR), 0.0)
        self.assertEqual(stretch(scoring.RAW_CEILING), 100.0)
        self.assertEqual(stretch(0.1), 0.0)
        self.assertEqual(stretch(1.0), 100.0)
        self.assertLess(stretch(0.6), stretch(0.7))


class WindTests(unittest.TestCase):
    def test_relative_angle_wraps(self):
        self.assertEqual(relative_wind_angle(135, 135), 0)
        self.assertEqual(relative_wind_angle(315, 135), 180)
        self.assertEqual(relative_wind_angle(10, 350), 20)
        self.assertEqual(relative_wind_angle(350, 10), 20)

    def test_direction_labels(self):
        self.assertEqual(describe_wind_direction(0), "onshore")
        self.assertEqual(describe_wind_direction(90), "cross-shore")
        self.assertEqual(describe_wind_direction(180), "offshore")

    def test_a_ripple_beats_flat_calm_and_a_gale(self):
        calm = score_wind(conditions(wind_speed_ms=0.2), SPOT).value
        ripple = score_wind(conditions(wind_speed_ms=5.0), SPOT).value
        gale = score_wind(conditions(wind_speed_ms=17.0), SPOT).value
        self.assertGreater(ripple, calm)
        self.assertGreater(ripple, gale)
        self.assertGreater(calm, gale)

    def test_onshore_beats_offshore_at_the_same_speed(self):
        onshore = score_wind(conditions(wind_from_deg=SPOT.shore_facing), SPOT).value
        offshore = score_wind(
            conditions(wind_from_deg=(SPOT.shore_facing + 180) % 360), SPOT
        ).value
        self.assertGreater(onshore, offshore)
        # Offshore is worse, not hopeless.
        self.assertGreater(offshore / onshore, 0.8)

    def test_missing_direction_still_scores_on_speed(self):
        factor = score_wind(conditions(wind_from_deg=None), SPOT)
        self.assertTrue(factor.available)
        self.assertIn("direction unknown", factor.note)

    def test_missing_wind_drops_out(self):
        self.assertFalse(score_wind(conditions(wind_speed_ms=None), SPOT).available)


class PressureTests(unittest.TestCase):
    def test_falling_beats_rising(self):
        falling = score_pressure(conditions(pressure_trend_3h=-1.4)).value
        steady = score_pressure(conditions(pressure_trend_3h=0.0)).value
        rising = score_pressure(conditions(pressure_trend_3h=2.5)).value
        self.assertGreater(falling, steady)
        self.assertGreater(steady, rising)

    def test_a_crashing_barometer_is_not_the_best_case(self):
        gentle = score_pressure(conditions(pressure_trend_3h=-1.4)).value
        crashing = score_pressure(conditions(pressure_trend_3h=-4.0)).value
        self.assertGreater(gentle, crashing)

    def test_extreme_highs_and_lows_score_below_normal(self):
        normal = score_pressure(conditions(pressure_hpa=1012)).value
        high = score_pressure(conditions(pressure_hpa=1035)).value
        low = score_pressure(conditions(pressure_hpa=980)).value
        self.assertGreater(normal, high)
        self.assertGreater(normal, low)

    def test_note_explains_the_trend(self):
        self.assertIn("falling", score_pressure(conditions(pressure_trend_3h=-1.5)).note)
        self.assertIn("steady", score_pressure(conditions(pressure_trend_3h=0.0)).note)
        self.assertIn("rising", score_pressure(conditions(pressure_trend_3h=2.0)).note)

    def test_missing_trend_falls_back_to_the_level(self):
        factor = score_pressure(conditions(pressure_trend_3h=None))
        self.assertTrue(factor.available)
        self.assertIn("trend unknown", factor.note)


class WaterTemperatureTests(unittest.TestCase):
    def test_the_optimum_is_the_faroese_summer_range(self):
        best = score_water_temp(conditions(water_temp_c=11.0)).value
        self.assertAlmostEqual(best, 1.0)
        for temperature in (2.0, 5.0, 7.0, 16.0, 19.0):
            self.assertLess(score_water_temp(conditions(water_temp_c=temperature)).value, best)

    def test_curve_is_monotone_either_side_of_the_optimum(self):
        rising = [score_water_temp(conditions(water_temp_c=t)).value for t in (1, 3, 5, 7, 9)]
        self.assertEqual(rising, sorted(rising))
        falling = [
            score_water_temp(conditions(water_temp_c=t)).value for t in (14, 16, 18, 20)
        ]
        self.assertEqual(falling, sorted(falling, reverse=True))

    def test_missing_reading_drops_out(self):
        self.assertFalse(score_water_temp(conditions(water_temp_c=None)).available)


class LightTests(unittest.TestCase):
    def _at(self, hour, **overrides):
        return score_light(
            conditions(time=datetime(2026, 10, 15, hour, 0, tzinfo=TZ), **overrides), SPOT
        ).value

    def test_low_light_beats_the_middle_of_the_day(self):
        # Mid-October at 62 N: sunrise around 08:00, sunset around 18:00.
        self.assertGreater(self._at(8, cloud_cover_pct=20), self._at(13, cloud_cover_pct=20))
        self.assertGreater(self._at(18, cloud_cover_pct=20), self._at(13, cloud_cover_pct=20))

    def test_cloud_rescues_the_middle_of_the_day(self):
        bright = self._at(13, cloud_cover_pct=0)
        overcast = self._at(13, cloud_cover_pct=100)
        self.assertGreater(overcast, bright)
        self.assertGreater(overcast - bright, 0.15)

    def test_cloud_barely_matters_in_the_dark(self):
        self.assertAlmostEqual(
            self._at(2, cloud_cover_pct=0), self._at(2, cloud_cover_pct=100), places=6
        )

    def test_night_is_not_written_off(self):
        self.assertGreater(self._at(2, cloud_cover_pct=50), 0.4)

    def test_missing_cloud_still_scores_the_light(self):
        factor = score_light(conditions(cloud_cover_pct=None), SPOT)
        self.assertTrue(factor.available)
        self.assertIn("cloud unknown", factor.note)


class FishabilityTests(unittest.TestCase):
    def test_calm_conditions_are_unpenalised(self):
        multiplier, note = fishability(conditions())
        self.assertEqual(multiplier, 1.0)
        self.assertIsNone(note)

    def test_gales_and_big_seas_are_penalised(self):
        multiplier, note = fishability(conditions(wind_gust_ms=25.0, wave_height_m=3.2))
        self.assertLess(multiplier, 0.5)
        self.assertIn("gusting", note)
        self.assertIn("sea running", note)

    def test_never_drops_below_the_floor(self):
        multiplier, _ = fishability(conditions(wind_gust_ms=40.0, wave_height_m=8.0))
        self.assertGreaterEqual(multiplier, 0.35)

    def test_no_cliff_edges(self):
        """Adjacent hours must not jump because a threshold was crossed."""
        previous = fishability(conditions(wind_gust_ms=0.0))[0]
        gust = 0.0
        while gust <= 35.0:
            current = fishability(conditions(wind_gust_ms=gust))[0]
            self.assertLess(abs(current - previous), 0.02, f"jump at {gust} m/s")
            previous = current
            gust += 0.25


class ScoreHourTests(unittest.TestCase):
    def setUp(self):
        self.moon = solunar.moon_day(DAY, SPOT)
        self.windows = solunar.periods_for_day(DAY, SPOT)

    def score(self, **overrides) -> float:
        return score_hour(conditions(**overrides), SPOT, self.windows, self.moon).score

    def test_score_is_bounded(self):
        self.assertGreaterEqual(self.score(), 0.0)
        self.assertLessEqual(self.score(), 100.0)
        self.assertLessEqual(
            self.score(
                wind_speed_ms=25, wind_gust_ms=40, water_temp_c=1, pressure_trend_3h=5,
                wave_height_m=6, cloud_cover_pct=0,
            ),
            5.0,
        )

    def test_missing_factors_renormalise_rather_than_zero_out(self):
        with_water = self.score()
        without_water = self.score(water_temp_c=None)
        result = score_hour(
            conditions(water_temp_c=None), SPOT, self.windows, self.moon
        )
        self.assertFalse(result.factor("Water temp").available)
        # Water temperature was scoring near its maximum, so dropping it should
        # move the total a little, not gut it.
        self.assertLess(abs(with_water - without_water), 12.0)
        self.assertGreater(without_water, 40.0)

    def test_headline_names_the_weak_link(self):
        result = score_hour(
            conditions(water_temp_c=1.0), SPOT, self.windows, self.moon
        )
        self.assertIn("limited by water temp", result.headline)

    def test_headline_prefers_a_factor_that_changes_within_the_day(self):
        """Sea temperature is the same all day, so it explains nothing about
        why one hour beat another; low light does."""
        dawn = datetime(2026, 10, 15, 8, 0, tzinfo=TZ)
        result = score_hour(
            conditions(time=dawn, water_temp_c=11.0, cloud_cover_pct=60,
                       wind_speed_ms=3.0, pressure_trend_3h=0.0),
            SPOT,
            solunar.periods_for_day(dawn.date(), SPOT),
            solunar.moon_day(dawn.date(), SPOT),
        )
        self.assertIn("light", result.headline)
        self.assertNotIn("water temp", result.headline)

    def test_headline_reports_a_penalty_when_one_dominates(self):
        result = score_hour(
            conditions(wind_gust_ms=30.0), SPOT, self.windows, self.moon
        )
        self.assertIn("gusting", result.headline)

    def test_every_factor_is_reported(self):
        result = score_hour(conditions(), SPOT, self.windows, self.moon)
        self.assertEqual(
            {factor.name for factor in result.factors}, set(scoring.WEIGHTS)
        )
        for factor in result.factors:
            self.assertTrue(factor.note)


class CalibrationTests(unittest.TestCase):
    """The scenarios the 0-100 scale was tuned against.

    These are the anchors: if a change makes a flat calm bright noon score as
    well as a falling-barometer dusk, the model has stopped being useful even
    if every other test still passes.
    """

    # (conditions, worst rating the scenario may sink to, best it may reach).
    # The ceiling is the real assertion: a flat calm bright day under a rising
    # 1026 mb must never be able to advertise itself as worth fishing.
    scenarios = {
        "dusk, onshore F3, overcast, glass falling": (
            dict(water_temp_c=11, wind_speed_ms=5, wind_from_deg=135, cloud_cover_pct=90,
                 pressure_hpa=1008, pressure_trend_3h=-1.5),
            ("FAIR", "PRIME"),
        ),
        "typical summer afternoon": (
            dict(water_temp_c=11, wind_speed_ms=4, wind_from_deg=200, cloud_cover_pct=60,
                 pressure_hpa=1015, pressure_trend_3h=0.0),
            ("SLOW", "GOOD"),
        ),
        "flat calm, bright, high pressure": (
            dict(water_temp_c=11, wind_speed_ms=0.5, wind_from_deg=200, cloud_cover_pct=5,
                 pressure_hpa=1026, pressure_trend_3h=1.8),
            ("POOR", "SLOW"),
        ),
        "cold winter water, calm noon": (
            dict(water_temp_c=5, wind_speed_ms=2, wind_from_deg=90, cloud_cover_pct=30,
                 pressure_hpa=1030, pressure_trend_3h=1.0),
            ("POOR", "SLOW"),
        ),
        "post-frontal north-westerly gale": (
            dict(water_temp_c=9.5, wind_speed_ms=15, wind_from_deg=315, cloud_cover_pct=20,
                 pressure_hpa=1022, pressure_trend_3h=3.0, wind_gust_ms=21,
                 wave_height_m=2.5),
            ("POOR", "POOR"),
        ),
        "too warm, still, sunny August noon": (
            dict(water_temp_c=16.5, wind_speed_ms=1.0, wind_from_deg=200,
                 cloud_cover_pct=10, pressure_hpa=1024, pressure_trend_3h=0.6),
            ("POOR", "SLOW"),
        ),
    }

    ORDER = ["POOR", "SLOW", "FAIR", "GOOD", "PRIME"]

    def setUp(self):
        self.moon = solunar.moon_day(DAY, SPOT)
        self.windows = solunar.periods_for_day(DAY, SPOT)

    def _score(self, overrides, hour):
        moment = datetime(2026, 8, 3, hour, 0, tzinfo=TZ)
        return score_hour(
            conditions(time=moment, **overrides), SPOT, self.windows, self.moon
        ).score

    def test_scenarios_land_in_their_expected_bands(self):
        for name, (overrides, (floor, ceiling)) in self.scenarios.items():
            with self.subTest(name):
                scores = [self._score(overrides, hour) for hour in range(0, 24, 3)]
                ratings = [rating_for(score) for score in scores]
                worst = min(ratings, key=self.ORDER.index)
                best = max(ratings, key=self.ORDER.index)
                detail = f"{name}: {list(zip(range(0, 24, 3), scores))}"
                self.assertGreaterEqual(
                    self.ORDER.index(worst), self.ORDER.index(floor), detail
                )
                self.assertLessEqual(
                    self.ORDER.index(best), self.ORDER.index(ceiling), detail
                )

    def test_scenarios_stay_in_order(self):
        order = [
            "dusk, onshore F3, overcast, glass falling",
            "typical summer afternoon",
            "flat calm, bright, high pressure",
            "post-frontal north-westerly gale",
        ]
        best_of = [
            max(self._score(self.scenarios[name][0], hour) for hour in range(0, 24, 3))
            for name in order
        ]
        self.assertEqual(best_of, sorted(best_of, reverse=True), dict(zip(order, best_of)))

    def test_the_scale_actually_spreads_out(self):
        """A day of real weather must not come out as one flat rating."""
        every = [
            self._score(overrides, hour)
            for overrides, _ in self.scenarios.values()
            for hour in range(0, 24, 3)
        ]
        self.assertLess(min(every), 25)
        self.assertGreater(max(every), 85)
        self.assertGreater(len({rating_for(score) for score in every}), 3)


class WindowTests(unittest.TestCase):
    def _hours(self, scores):
        start = datetime(2026, 8, 3, 0, 0, tzinfo=TZ)
        moon = solunar.moon_day(DAY, SPOT)
        windows = solunar.periods_for_day(DAY, SPOT)
        result = []
        for index, value in enumerate(scores):
            hour = score_hour(
                conditions(time=start + timedelta(hours=index)), SPOT, windows, moon
            )
            result.append(replace(hour, score=float(value)))
        return result

    def test_no_hours_means_no_windows(self):
        self.assertEqual(best_windows([]), [])

    def test_groups_a_run_of_good_hours(self):
        hours = self._hours([10, 10, 80, 85, 90, 10, 10, 10])
        windows = best_windows(hours, threshold=70)
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0].start.hour, 2)
        self.assertEqual(windows[0].end.hour, 5)
        self.assertEqual(windows[0].peak.hour, 4)
        self.assertEqual(windows[0].peak_score, 90)
        self.assertEqual(windows[0].length_hours, 3)
        self.assertEqual(windows[0].rating, "PRIME")

    def test_a_single_dip_does_not_split_a_session(self):
        hours = self._hours([10, 80, 85, 62, 88, 84, 10, 10])
        windows = best_windows(hours, threshold=70)
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0].length_hours, 5)

    def test_a_deep_dip_does_split_a_session(self):
        hours = self._hours([10, 80, 85, 20, 88, 84, 10, 10])
        windows = best_windows(hours, threshold=70)
        self.assertEqual(len(windows), 2)

    def test_windows_come_back_best_first_and_capped(self):
        hours = self._hours([90, 10, 80, 10, 95, 10, 85, 10, 88, 10])
        windows = best_windows(hours, threshold=70, limit=3)
        self.assertEqual(len(windows), 3)
        self.assertEqual([w.peak_score for w in windows], [95, 90, 88])

    def test_a_poor_day_still_reports_its_least_bad_hours(self):
        hours = self._hours([20, 22, 44, 46, 25, 20, 20, 20])
        windows = best_windows(hours)
        self.assertTrue(windows)
        self.assertEqual(windows[0].peak_score, 46)


if __name__ == "__main__":
    unittest.main()
