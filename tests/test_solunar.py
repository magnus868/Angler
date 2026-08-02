"""Solunar period construction."""

from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from angler import solunar
from angler.spots import NORDRAGOTA as SPOT

TZ = ZoneInfo(SPOT.timezone)


class MoonDayTests(unittest.TestCase):
    def test_events_land_inside_the_local_day(self):
        info = solunar.moon_day(date(2026, 8, 3), SPOT)
        for moment in (info.moonrise, info.moonset, info.overhead, info.underfoot):
            if moment is None:
                continue
            self.assertEqual(moment.date(), date(2026, 8, 3))
            self.assertEqual(moment.tzinfo, TZ)

    def test_phase_weight_favours_springs_over_neaps(self):
        full = solunar.MoonDay(
            date(2026, 8, 3), None, None, None, None, 1.0, "Full moon", 385000
        )
        new = solunar.MoonDay(
            date(2026, 8, 3), None, None, None, None, 0.0, "New moon", 385000
        )
        quarter = solunar.MoonDay(
            date(2026, 8, 3), None, None, None, None, 0.5, "First quarter", 385000
        )
        self.assertAlmostEqual(full.phase_weight, new.phase_weight)
        self.assertGreater(full.phase_weight, quarter.phase_weight)
        self.assertAlmostEqual(full.phase_weight, 1.12, places=2)
        self.assertAlmostEqual(quarter.phase_weight, 0.68, places=2)

    def test_perigee_counts_for_more_than_apogee(self):
        near = solunar.MoonDay(date(2026, 8, 3), None, None, None, None, 1.0, "Full", 357000)
        far = solunar.MoonDay(date(2026, 8, 3), None, None, None, None, 1.0, "Full", 406000)
        self.assertGreater(near.distance_weight, far.distance_weight)
        self.assertLessEqual(near.distance_weight, 1.06)
        self.assertGreaterEqual(far.distance_weight, 0.94)


class PeriodTests(unittest.TestCase):
    def setUp(self):
        self.day = date(2026, 8, 3)
        self.info = solunar.moon_day(self.day, SPOT)
        self.periods = solunar.periods_for_day(self.day, SPOT)

    def test_a_normal_day_has_two_majors_and_up_to_two_minors(self):
        kinds = [period.kind for period in self.periods]
        self.assertEqual(kinds.count("major"), 2)
        self.assertLessEqual(kinds.count("minor"), 2)

    def test_majors_are_centred_on_the_culminations(self):
        majors = {p.label: p for p in self.periods if p.kind == "major"}
        self.assertEqual(majors["moon overhead"].peak, self.info.overhead)
        self.assertEqual(majors["moon underfoot"].peak, self.info.underfoot)
        overhead = majors["moon overhead"]
        self.assertEqual(overhead.end - overhead.start, timedelta(hours=2))

    def test_minors_are_centred_on_moonrise_and_moonset(self):
        minors = {p.label: p for p in self.periods if p.kind == "minor"}
        self.assertEqual(minors["moonrise"].peak, self.info.moonrise)
        rise = minors["moonrise"]
        self.assertEqual(rise.end - rise.start, timedelta(minutes=90))

    def test_strength_peaks_at_the_middle_and_vanishes_outside(self):
        period = self.periods[0]
        self.assertAlmostEqual(period.strength_at(period.peak), period.peak_strength)
        self.assertEqual(period.strength_at(period.start - timedelta(minutes=1)), 0.0)
        self.assertEqual(period.strength_at(period.end + timedelta(minutes=1)), 0.0)
        self.assertAlmostEqual(period.strength_at(period.start), 0.0, places=6)
        halfway = period.peak + (period.end - period.peak) / 2
        self.assertGreater(period.strength_at(halfway), 0.0)
        self.assertLess(period.strength_at(halfway), period.peak_strength)

    def test_majors_outrank_minors(self):
        majors = [p for p in self.periods if p.kind == "major"]
        minors = [p for p in self.periods if p.kind == "minor"]
        self.assertGreater(majors[0].peak_strength, minors[0].peak_strength)


class PeriodsBetweenTests(unittest.TestCase):
    def test_windows_spilling_over_midnight_are_included(self):
        """A period anchored at 23:40 must still be found at 00:10 next day."""
        start = datetime(2026, 8, 3, 0, 0, tzinfo=TZ)
        end = start + timedelta(days=1)
        windows = solunar.periods_between(start, end, SPOT)
        self.assertTrue(all(w.end >= start and w.start <= end for w in windows))
        # Every window overlapping the day is present, including any anchored
        # on the neighbouring days.
        same_day_only = solunar.periods_for_day(date(2026, 8, 3), SPOT)
        self.assertGreaterEqual(len(windows), len(same_day_only))

    def test_windows_are_ordered(self):
        start = datetime(2026, 8, 3, 0, 0, tzinfo=TZ)
        windows = solunar.periods_between(start, start + timedelta(days=3), SPOT)
        self.assertEqual(windows, sorted(windows, key=lambda w: w.start))
        self.assertGreater(len(windows), 8)


class SolunarStateTests(unittest.TestCase):
    def setUp(self):
        self.day = date(2026, 8, 3)
        self.info = solunar.moon_day(self.day, SPOT)
        self.windows = solunar.periods_for_day(self.day, SPOT)
        self.major = next(w for w in self.windows if w.kind == "major")

    def test_peak_of_a_major_beats_the_gaps(self):
        inside = solunar.solunar_state(self.major.peak, self.windows, self.info)
        outside_time = self.major.end + timedelta(hours=2)
        outside = solunar.solunar_state(outside_time, self.windows, self.info)
        self.assertGreater(inside.strength, outside.strength)
        self.assertIsNotNone(inside.period)
        self.assertIn("at peak", inside.note)

    def test_between_periods_falls_back_to_the_baseline(self):
        far = datetime(2026, 8, 3, 12, 0, tzinfo=TZ)
        while any(w.strength_at(far) > 0 for w in self.windows):
            far += timedelta(minutes=20)
        state = solunar.solunar_state(far, self.windows, self.info)
        self.assertIsNone(state.period)
        self.assertEqual(state.note, "between solunar periods")
        expected = (
            solunar.BASELINE_STRENGTH
            * self.info.phase_weight
            * self.info.distance_weight
        )
        self.assertAlmostEqual(state.strength, min(1.0, expected), places=6)

    def test_strength_never_leaves_zero_to_one(self):
        moment = datetime(2026, 8, 3, 0, 0, tzinfo=TZ)
        for _ in range(24 * 6):
            state = solunar.solunar_state(moment, self.windows, self.info)
            self.assertGreaterEqual(state.strength, 0.0)
            self.assertLessEqual(state.strength, 1.0)
            moment += timedelta(minutes=10)

    def test_overlapping_windows_take_the_stronger(self):
        """Where a minor and a major overlap, the major must win."""
        moment = self.major.peak
        state = solunar.solunar_state(moment, self.windows, self.info)
        self.assertEqual(state.period.kind, "major")

    def test_a_full_moon_period_beats_the_same_period_at_the_quarter(self):
        spring = solunar.MoonDay(
            self.day, None, None, None, None, 1.0, "Full moon", 385000
        )
        neap = solunar.MoonDay(
            self.day, None, None, None, None, 0.5, "First quarter", 385000
        )
        at_peak = self.major.peak
        self.assertGreater(
            solunar.solunar_state(at_peak, self.windows, spring).strength,
            solunar.solunar_state(at_peak, self.windows, neap).strength,
        )


if __name__ == "__main__":
    unittest.main()
