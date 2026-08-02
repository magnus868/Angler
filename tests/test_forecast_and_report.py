"""Forecast assembly, rendering, and the command line."""

from __future__ import annotations

import io
import json
import re
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from angler import report
from angler.cli import build_parser, main, resolve_spot
from angler.conditions import ConditionSeries, ForecastUnavailable, simulated_conditions
from angler.forecast import build_forecast, to_dict
from angler.report import _visible_len, bar, render_html, render_terminal
from angler.spots import SPOTS, NORDRAGOTA as SPOT

TZ = ZoneInfo(SPOT.timezone)
ANSI = re.compile(r"\033\[[0-9;]*m")


def a_forecast(days: int = 2, **kwargs):
    series = simulated_conditions(SPOT, days=days, seed=42)
    return build_forecast(series, from_now=False, **kwargs)


class BuildForecastTests(unittest.TestCase):
    def test_groups_hours_into_days(self):
        forecast = a_forecast(days=3)
        self.assertEqual(len(forecast.days), 3)
        for day in forecast.days:
            self.assertEqual(len(day.hours), 24)
            self.assertTrue(all(h.time.date() == day.date.date() for h in day.hours))

    def test_days_are_in_order(self):
        forecast = a_forecast(days=3)
        dates = [day.date for day in forecast.days]
        self.assertEqual(dates, sorted(dates))

    def test_day_score_is_the_best_three_hour_session(self):
        day = a_forecast(days=1).days[0]
        scores = [hour.score for hour in day.hours]
        best_run = max(
            sum(scores[index : index + 3]) / 3 for index in range(len(scores) - 2)
        )
        self.assertAlmostEqual(day.day_score, round(best_run, 1))
        self.assertLessEqual(day.day_score, day.peak_score)

    def test_sun_times_are_attached_and_local(self):
        day = a_forecast(days=1).days[0]
        self.assertIsNotNone(day.sunrise)
        self.assertIsNotNone(day.sunset)
        self.assertEqual(day.sunrise.tzinfo, TZ)
        self.assertLess(day.sunrise, day.sunset)

    def test_days_can_be_capped(self):
        forecast = build_forecast(
            simulated_conditions(SPOT, days=4, seed=1), from_now=False, days=2
        )
        self.assertEqual(len(forecast.days), 2)

    def test_from_now_drops_hours_already_past(self):
        forecast = build_forecast(simulated_conditions(SPOT, days=2, seed=1), from_now=True)
        now = datetime.now(TZ)
        self.assertTrue(all(h.time >= now - timedelta(hours=1) for h in forecast.all_hours))

    def test_an_empty_series_does_not_explode(self):
        forecast = build_forecast(
            ConditionSeries(spot=SPOT, hours=[], source="test"), from_now=False
        )
        self.assertEqual(forecast.days, [])
        self.assertEqual(forecast.all_hours, [])

    def test_solunar_windows_span_day_boundaries(self):
        """An hour just after midnight can still sit in yesterday's window."""
        forecast = a_forecast(days=3)
        labelled = [h for h in forecast.all_hours if h.in_solunar_period]
        self.assertGreater(len(labelled), 10)


class SerialisationTests(unittest.TestCase):
    def test_round_trips_through_json(self):
        payload = to_dict(a_forecast(days=2))
        restored = json.loads(json.dumps(payload, ensure_ascii=False))
        self.assertEqual(restored["spot"]["name"], SPOT.name)
        self.assertEqual(len(restored["days"]), 2)

    def test_carries_the_detail_a_consumer_needs(self):
        payload = to_dict(a_forecast(days=1))
        day = payload["days"][0]
        self.assertIn("moon", day)
        self.assertIn("windows", day)
        self.assertEqual(len(day["hours"]), 24)
        hour = day["hours"][12]
        self.assertIn("score", hour)
        self.assertIn("Solunar", hour["factors"])
        self.assertIn("pressure_hpa", hour["conditions"])
        self.assertIsNotNone(hour["factors"]["Wind"]["note"])

    def test_marks_simulated_data_as_simulated(self):
        payload = to_dict(a_forecast(days=1))
        self.assertTrue(payload["simulated"])
        self.assertTrue(payload["warnings"])


class TerminalRenderTests(unittest.TestCase):
    def setUp(self):
        self.forecast = a_forecast(days=2)
        self.text = render_terminal(self.forecast, colour=False)

    def test_contains_the_headline_sections(self):
        self.assertIn("SEA TROUT FORECAST", self.text)
        self.assertIn(SPOT.name, self.text)
        self.assertIn("Best windows", self.text)
        self.assertIn("solunar", self.text)

    def test_warns_loudly_about_simulated_data(self):
        self.assertIn("SIMULATED", self.text)

    def test_summary_mode_leaves_out_the_hourly_table(self):
        summary = render_terminal(self.forecast, colour=False, show_hours=False)
        self.assertIn("Best windows", summary)
        hourly_rows = [
            line for line in summary.splitlines() if re.match(r"^   \d\d:\d\d  ", line)
        ]
        self.assertEqual(hourly_rows, [])
        self.assertLess(len(summary.splitlines()), len(self.text.splitlines()))

    def test_explain_shows_the_factor_breakdown(self):
        explained = render_terminal(self.forecast, colour=False, explain=True)
        self.assertIn("Why the best hour scores what it does", explained)
        for name in ("Solunar", "Wind", "Light & cloud", "Pressure", "Water temp"):
            self.assertIn(name, explained)

    def test_colour_can_be_forced_on_and_off(self):
        self.assertNotIn("\033[", render_terminal(self.forecast, colour=False))
        self.assertIn("\033[", render_terminal(self.forecast, colour=True))

    def test_columns_line_up_with_and_without_colour(self):
        """Colour codes must not count towards the column widths."""
        for colour in (False, True):
            text = render_terminal(self.forecast, colour=colour)
            rows = [
                line
                for line in text.splitlines()
                if re.match(r"^   \d\d:\d\d  ", ANSI.sub("", line))
            ]
            self.assertGreater(len(rows), 20)
            # The score column ends at a fixed offset on every row.
            offsets = {
                _visible_len(line.split("m/s")[0]) for line in (ANSI.sub("", r) for r in rows)
            }
            self.assertEqual(len(offsets), 1, offsets)

    def test_every_hour_appears_once(self):
        rows = [
            line for line in self.text.splitlines() if re.match(r"^   \d\d:\d\d  ", line)
        ]
        self.assertEqual(len(rows), len(self.forecast.all_hours))

    def test_bar_is_always_the_requested_width(self):
        for score in (0, 0.4, 12.5, 50, 99.9, 100):
            self.assertEqual(_visible_len(bar(score, 12)), 12, score)
        self.assertEqual(bar(100, 12), "█" * 12)
        self.assertEqual(bar(0, 12).strip("░"), "")

    def test_bar_grows_with_the_score(self):
        filled = [bar(score, 12).count("█") for score in (0, 25, 50, 75, 100)]
        self.assertEqual(filled, sorted(filled))

    def test_a_day_starting_mid_afternoon_is_labelled(self):
        series = simulated_conditions(SPOT, days=1, seed=2)
        series.hours = [h for h in series.hours if h.time.hour >= 15]
        text = render_terminal(build_forecast(series, from_now=False), colour=False)
        self.assertIn("(from 15:00)", text)


class HtmlRenderTests(unittest.TestCase):
    def setUp(self):
        self.html = render_html(a_forecast(days=2))

    def test_is_a_self_contained_fragment(self):
        self.assertIn("<title>", self.html)
        self.assertIn("<style>", self.html)
        self.assertNotIn("http://", self.html.replace("http://www.w3.org", ""))
        self.assertNotIn("<script", self.html)

    def test_supports_both_colour_schemes(self):
        self.assertIn("prefers-color-scheme: dark", self.html)
        self.assertIn('data-theme="dark"', self.html)

    def test_wide_content_can_scroll(self):
        self.assertIn("overflow-x: auto", self.html)
        self.assertIn('class="scroll"', self.html)

    def test_shows_each_day_and_its_hours(self):
        self.assertEqual(self.html.count('<section class="day">'), 2)
        self.assertEqual(self.html.count("<tr>"), 2 * 24 + 2)  # rows plus headers

    def test_escapes_text_that_came_from_outside(self):
        forecast = a_forecast(days=1)
        forecast.warnings.append('<script>alert("x")</script>')
        rendered = render_html(forecast)
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;", rendered)


class SpotResolutionTests(unittest.TestCase):
    def parse(self, *args):
        return build_parser().parse_args(args)

    def test_defaults_to_nordragota(self):
        self.assertEqual(resolve_spot(self.parse()).key, "nordragota")

    def test_named_spots_work(self):
        self.assertEqual(resolve_spot(self.parse("--spot", "sandur")).name, "Sandur")

    def test_shore_facing_can_be_overridden_on_a_named_spot(self):
        spot = resolve_spot(self.parse("--shore-facing", "90"))
        self.assertEqual(spot.shore_facing, 90.0)
        self.assertEqual(spot.latitude, SPOT.latitude)

    def test_custom_coordinates(self):
        spot = resolve_spot(
            self.parse("--lat", "62.1", "--lon", "-6.7", "--name", "Home beach")
        )
        self.assertEqual(spot.name, "Home beach")
        self.assertEqual(spot.latitude, 62.1)
        self.assertEqual(spot.timezone, SPOT.timezone)

    def test_half_a_coordinate_is_rejected(self):
        with self.assertRaises(SystemExit):
            resolve_spot(self.parse("--lat", "62.1"))

    def test_every_listed_spot_is_usable(self):
        for key in SPOTS:
            spot = resolve_spot(self.parse("--spot", key))
            self.assertTrue(0 <= spot.shore_facing < 360)
            self.assertTrue(-90 <= spot.latitude <= 90)
            self.assertTrue(spot.note)


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_simulated_run_prints_a_forecast(self):
        code, out, _ = self.run_cli("--simulate", "--days", "2", "--colour", "never")
        self.assertEqual(code, 0)
        self.assertIn("SEA TROUT FORECAST", out)

    def test_json_output_parses(self):
        code, out, _ = self.run_cli("--simulate", "--days", "1", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["spot"]["key"], "nordragota")
        self.assertTrue(payload["days"])

    def test_html_is_written_to_the_requested_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "forecast.html"
            code, _, err = self.run_cli(
                "--simulate", "--days", "1", "--html", str(target), "--colour", "never"
            )
            self.assertEqual(code, 0)
            self.assertIn("<title>", target.read_text("utf-8"))
            self.assertIn("wrote", err)

    def test_days_are_clamped_to_something_sensible(self):
        code, out, _ = self.run_cli("--simulate", "--days", "99", "--json")
        self.assertEqual(code, 0)
        self.assertLessEqual(len(json.loads(out)["days"]), 7)

    def test_a_failed_fetch_exits_with_advice_not_a_traceback(self):
        with mock.patch(
            "angler.cli.load_conditions",
            side_effect=ForecastUnavailable("could not reach api.open-meteo.com"),
        ):
            code, out, err = self.run_cli("--days", "1")
        self.assertEqual(code, 2)
        self.assertIn("could not reach", err)
        self.assertIn("--offline", err)
        self.assertEqual(out, "")

    def test_summary_mode(self):
        code, out, _ = self.run_cli("--simulate", "--summary", "--colour", "never")
        self.assertEqual(code, 0)
        self.assertNotIn("◆", out)

    def test_custom_spot_reaches_the_report(self):
        code, out, _ = self.run_cli(
            "--simulate", "--lat", "62.1", "--lon", "-6.7", "--name", "Test bay",
            "--shore-facing", "90", "--days", "1", "--colour", "never",
        )
        self.assertEqual(code, 0)
        self.assertIn("Test bay", out)
        self.assertIn("beach faces E (90°)", out)


class ColourDetectionTests(unittest.TestCase):
    def test_no_color_env_var_is_respected(self):
        with mock.patch.dict("os.environ", {"NO_COLOR": "1"}):
            self.assertFalse(report.use_colour(io.StringIO()))

    def test_force_color_env_var_is_respected(self):
        with mock.patch.dict("os.environ", {"FORCE_COLOR": "1"}, clear=True):
            self.assertTrue(report.use_colour(io.StringIO()))

    def test_a_pipe_gets_no_colour(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertFalse(report.use_colour(io.StringIO()))


if __name__ == "__main__":
    unittest.main()
