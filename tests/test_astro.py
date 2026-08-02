"""Checks on the Sun/Moon maths.

There is no reference ephemeris to hand here, so these tests pin the code
against things about the sky that are independently known: the obliquity of
the ecliptic, the equation of time, the synodic month, the Moon's distance,
and the fact that a full moon crosses the meridian at local midnight.  Getting
a coefficient wrong breaks at least one of them.
"""

from __future__ import annotations

import math
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from angler import astro
from angler.spots import NORDRAGOTA

UTC = timezone.utc


def at(year, month, day, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


class JulianDayTests(unittest.TestCase):
    def test_j2000_epoch(self):
        self.assertAlmostEqual(astro.julian_day(at(2000, 1, 1, 12)), 2451545.0, places=6)

    def test_known_dates(self):
        # Standard worked examples: 1957 Oct 4.81 UT and 1992 Oct 13.0 TD.
        sputnik = at(1957, 10, 4) + timedelta(days=0.81)
        self.assertAlmostEqual(astro.julian_day(sputnik), 2436116.31, places=2)
        self.assertAlmostEqual(astro.julian_day(at(1992, 10, 13)), 2448908.5, places=6)

    def test_round_trip(self):
        for moment in (at(1899, 12, 31, 18), at(2026, 8, 2, 23, 41), at(2100, 3, 1)):
            recovered = astro.from_julian_day(astro.julian_day(moment))
            self.assertLess(abs((recovered - moment).total_seconds()), 1.0)

    def test_naive_datetime_rejected(self):
        with self.assertRaises(ValueError):
            astro.julian_day(datetime(2026, 8, 2))

    def test_sidereal_time_advances_faster_than_solar(self):
        first = astro.greenwich_mean_sidereal_time(astro.julian_day(at(2026, 8, 2)))
        second = astro.greenwich_mean_sidereal_time(astro.julian_day(at(2026, 8, 3)))
        drift = (second - first) % 360.0
        # A sidereal day is ~3m56s short of a solar day: 0.9856 degrees.
        self.assertAlmostEqual(drift, 0.9856, places=3)


class SunTests(unittest.TestCase):
    def test_declination_extremes_match_obliquity(self):
        declinations = []
        moment = at(2026, 1, 1)
        while moment < at(2027, 1, 1):
            declinations.append(astro.sun_position(astro.julian_day(moment)).declination)
            moment += timedelta(hours=6)
        self.assertAlmostEqual(max(declinations), 23.44, delta=0.03)
        self.assertAlmostEqual(min(declinations), -23.44, delta=0.03)

    def test_equinox_and_solstice_dates(self):
        """Declination crosses zero in late March and late September."""
        crossings = []
        moment = at(2026, 1, 1)
        previous = astro.sun_position(astro.julian_day(moment)).declination
        while moment < at(2027, 1, 1):
            moment += timedelta(hours=6)
            current = astro.sun_position(astro.julian_day(moment)).declination
            if (previous < 0) != (current < 0):
                crossings.append(moment)
            previous = current
        self.assertEqual(len(crossings), 2)
        march, september = crossings
        self.assertEqual(march.month, 3)
        self.assertIn(march.day, range(19, 22))
        self.assertEqual(september.month, 9)
        self.assertIn(september.day, range(21, 25))

    def test_equation_of_time(self):
        """Solar noon at Greenwich swings by the equation of time.

        The true extremes are about +16.4 min (early November, sun ahead) and
        -14.2 min (mid February), which show up here as transits 16.4 minutes
        before and 14.2 minutes after 12:00 UT.
        """
        offsets = []
        day = at(2026, 1, 1)
        while day < at(2027, 1, 1):
            events = astro.body_events("sun", day, day + timedelta(days=1), 51.5, 0.0)
            noon = day + timedelta(hours=12)
            offsets.append((events.transit - noon).total_seconds() / 60.0)
            day += timedelta(days=1)
        self.assertAlmostEqual(min(offsets), -16.4, delta=0.6)
        self.assertAlmostEqual(max(offsets), 14.2, delta=0.6)

    def test_noon_altitude_at_equinox(self):
        """At the equinox the noon sun stands at (90 - latitude) degrees."""
        day = at(2026, 3, 20)
        events = astro.body_events(
            "sun", day, day + timedelta(days=1), NORDRAGOTA.latitude, NORDRAGOTA.longitude
        )
        jd = astro.julian_day(events.transit)
        altitude = astro.altitude(
            astro.sun_position(jd), jd, NORDRAGOTA.latitude, NORDRAGOTA.longitude
        )
        self.assertAlmostEqual(altitude, 90.0 - NORDRAGOTA.latitude, delta=0.6)

    def test_faroese_day_length(self):
        """Norðragøta gets ~20 h of daylight midsummer and ~5 h midwinter."""
        tz = ZoneInfo(NORDRAGOTA.timezone)

        def day_length(local_day):
            start = datetime(*local_day, tzinfo=tz)
            events = astro.body_events(
                "sun",
                start,
                start + timedelta(days=1),
                NORDRAGOTA.latitude,
                NORDRAGOTA.longitude,
            )
            return (events.set - events.rise).total_seconds() / 3600.0

        self.assertAlmostEqual(day_length((2026, 6, 21)), 19.9, delta=0.6)
        self.assertAlmostEqual(day_length((2026, 12, 21)), 5.0, delta=0.6)

    def test_midnight_sun_north_of_the_arctic_circle(self):
        day = at(2026, 6, 21)
        events = astro.body_events("sun", day, day + timedelta(days=1), 78.0, 15.0)
        self.assertTrue(events.always_up)
        self.assertIsNone(events.rise)

        polar_night = at(2026, 12, 21)
        dark = astro.body_events(
            "sun", polar_night, polar_night + timedelta(days=1), 78.0, 15.0
        )
        self.assertTrue(dark.always_down)


class MoonTests(unittest.TestCase):
    def test_distance_stays_in_the_real_range(self):
        distances = []
        moment = at(2026, 1, 1)
        while moment < at(2027, 1, 1):
            distances.append(astro.moon_position(astro.julian_day(moment)).distance_km)
            moment += timedelta(hours=6)
        self.assertGreater(min(distances), 352_000)
        self.assertLess(min(distances), 372_000)
        self.assertGreater(max(distances), 398_000)
        self.assertLess(max(distances), 410_000)
        mean = sum(distances) / len(distances)
        self.assertAlmostEqual(mean, 385_000, delta=4_000)

    def test_synodic_month(self):
        """Successive new moons average 29.5306 days apart.

        Individual months swing by a third of a day either side of the mean,
        so this needs several years to average out -- over one year the
        sample mean is itself uncertain by about an hour.
        """
        new_moons = []
        moment = at(2022, 1, 1)
        previous_age = astro.moon_age_days(astro.julian_day(moment))
        while moment < at(2030, 1, 1):
            moment += timedelta(hours=2)
            age = astro.moon_age_days(astro.julian_day(moment))
            if age < previous_age:  # the age wrapped: a new moon just happened
                new_moons.append(moment)
            previous_age = age
        self.assertGreaterEqual(len(new_moons), 98)
        gaps = [
            (b - a).total_seconds() / 86400.0 for a, b in zip(new_moons, new_moons[1:])
        ]
        self.assertAlmostEqual(sum(gaps) / len(gaps), 29.5306, delta=0.02)
        # The real spread of the synodic month is roughly 29.27 to 29.83 days.
        self.assertGreater(min(gaps), 29.15)
        self.assertLess(max(gaps), 29.95)

    def test_illumination_tracks_phase(self):
        moment = at(2026, 1, 1)
        pairs = []
        while moment < at(2026, 4, 1):
            jd = astro.julian_day(moment)
            pairs.append((astro.moon_age_days(jd), astro.moon_illumination(jd)))
            moment += timedelta(hours=6)
        near_new = [k for age, k in pairs if age < 0.4 or age > 29.1]
        near_full = [k for age, k in pairs if 14.3 < age < 15.4]
        self.assertLess(max(near_new), 0.02)
        self.assertGreater(min(near_full), 0.98)

    def test_full_moon_crosses_the_meridian_at_local_midnight(self):
        """The defining geometry of a full moon: opposite the Sun in the sky."""
        moment = at(2026, 5, 1)
        best, best_illumination = None, 0.0
        while moment < at(2026, 6, 1):
            illumination = astro.moon_illumination(astro.julian_day(moment))
            if illumination > best_illumination:
                best, best_illumination = moment, illumination
            moment += timedelta(hours=1)
        self.assertGreater(best_illumination, 0.99)

        day = best.replace(hour=0, minute=0)
        window = (day - timedelta(hours=12), day + timedelta(days=1, hours=12))
        moon = _nearest_transit("moon", best, window, 0.0)
        sun_midnight = _nearest_antitransit("sun", best, window, 0.0)
        offset = abs((moon - sun_midnight).total_seconds()) / 3600.0
        self.assertLess(offset, 1.0)

    def test_new_moon_crosses_the_meridian_at_local_noon(self):
        moment = at(2026, 5, 1)
        worst, worst_illumination = None, 1.0
        while moment < at(2026, 6, 1):
            illumination = astro.moon_illumination(astro.julian_day(moment))
            if illumination < worst_illumination:
                worst, worst_illumination = moment, illumination
            moment += timedelta(hours=1)
        self.assertLess(worst_illumination, 0.01)

        window = (worst - timedelta(hours=14), worst + timedelta(hours=14))
        moon = _nearest_transit("moon", worst, window, 0.0)
        sun_noon = _nearest_transit("sun", worst, window, 0.0)
        offset = abs((moon - sun_noon).total_seconds()) / 3600.0
        self.assertLess(offset, 1.0)

    def test_moonrise_slips_later_each_day(self):
        """Moonrise runs ~50 minutes later daily, averaged over a month."""
        tz = ZoneInfo(NORDRAGOTA.timezone)
        rises = []
        day = datetime(2026, 3, 1, tzinfo=tz)
        while day < datetime(2026, 4, 1, tzinfo=tz):
            events = astro.body_events(
                "moon",
                day,
                day + timedelta(days=1),
                NORDRAGOTA.latitude,
                NORDRAGOTA.longitude,
            )
            if events.rise:
                rises.append(events.rise)
            day += timedelta(days=1)
        gaps = [
            (b - a).total_seconds() / 60.0
            for a, b in zip(rises, rises[1:])
            if (b - a).total_seconds() < 36 * 3600
        ]
        self.assertGreater(len(gaps), 20)
        self.assertAlmostEqual(sum(gaps) / len(gaps), 24 * 60 + 50, delta=12)

    def test_moon_skips_a_day_of_rising_occasionally(self):
        """Because the lunar day is longer than 24 h, some days have no rise."""
        tz = ZoneInfo(NORDRAGOTA.timezone)
        missing = 0
        day = datetime(2026, 1, 1, tzinfo=tz)
        while day < datetime(2026, 2, 1, tzinfo=tz):
            events = astro.body_events(
                "moon",
                day,
                day + timedelta(days=1),
                NORDRAGOTA.latitude,
                NORDRAGOTA.longitude,
            )
            if events.rise is None:
                missing += 1
            day += timedelta(days=1)
        self.assertGreaterEqual(missing, 1)


class EventConsistencyTests(unittest.TestCase):
    def test_body_sits_on_the_horizon_at_the_computed_rise_time(self):
        day = at(2026, 8, 2)
        for body, tolerance in (("sun", 0.02), ("moon", 0.05)):
            events = astro.body_events(
                body,
                day,
                day + timedelta(days=1),
                NORDRAGOTA.latitude,
                NORDRAGOTA.longitude,
            )
            for moment in (events.rise, events.set):
                if moment is None:
                    continue
                jd = astro.julian_day(moment)
                position = (
                    astro.sun_position(jd) if body == "sun" else astro.moon_position(jd)
                )
                height = astro.altitude(
                    jd=jd,
                    position=position,
                    latitude=NORDRAGOTA.latitude,
                    longitude=NORDRAGOTA.longitude,
                )
                expected = (
                    astro.SUN_RISESET_ALTITUDE
                    if body == "sun"
                    else astro._moon_threshold(position)
                )
                self.assertAlmostEqual(height, expected, delta=tolerance)

    def test_altitude_peaks_at_transit(self):
        day = at(2026, 8, 2)
        events = astro.body_events(
            "sun", day, day + timedelta(days=1), NORDRAGOTA.latitude, NORDRAGOTA.longitude
        )
        peak = astro.sun_altitude(
            events.transit, NORDRAGOTA.latitude, NORDRAGOTA.longitude
        )
        for offset_minutes in (-90, -20, 20, 90):
            nearby = astro.sun_altitude(
                events.transit + timedelta(minutes=offset_minutes),
                NORDRAGOTA.latitude,
                NORDRAGOTA.longitude,
            )
            self.assertLess(nearby, peak)

    def test_transit_and_antitransit_are_half_a_day_apart(self):
        day = at(2026, 8, 2)
        events = astro.body_events(
            "sun", day, day + timedelta(days=1), NORDRAGOTA.latitude, NORDRAGOTA.longitude
        )
        gap = abs((events.transit - events.antitransit).total_seconds()) / 3600.0
        self.assertAlmostEqual(min(gap, 24.0 - gap), 12.0, delta=0.1)

    def test_twilight_brackets_sunrise_and_sunset(self):
        day = datetime(2026, 10, 1, tzinfo=UTC)
        dawn, dusk = astro.twilight_events(
            day, day + timedelta(days=1), NORDRAGOTA.latitude, NORDRAGOTA.longitude
        )
        events = astro.body_events(
            "sun", day, day + timedelta(days=1), NORDRAGOTA.latitude, NORDRAGOTA.longitude
        )
        self.assertLess(dawn, events.rise)
        self.assertGreater(dusk, events.set)


def _position_of(body):
    return astro.sun_position if body == "sun" else astro.moon_position


def _nearest(candidates, reference):
    return min(candidates, key=lambda moment: abs((moment - reference).total_seconds()))


def _nearest_transit(body, reference, window, longitude):
    position_of = _position_of(body)
    crossings = astro._crossings(
        lambda jd: astro.hour_angle(position_of(jd), jd, longitude),
        astro.julian_day(window[0]),
        astro.julian_day(window[1]),
        10.0,
        rising=True,
    )
    return _nearest([astro.from_julian_day(jd) for jd in crossings], reference)


def _nearest_antitransit(body, reference, window, longitude):
    position_of = _position_of(body)

    def offset(jd):
        return (astro.hour_angle(position_of(jd), jd, longitude) + 360.0) % 360.0 - 180.0

    crossings = astro._crossings(
        offset,
        astro.julian_day(window[0]),
        astro.julian_day(window[1]),
        10.0,
        rising=True,
    )
    return _nearest([astro.from_julian_day(jd) for jd in crossings], reference)


if __name__ == "__main__":
    unittest.main()
