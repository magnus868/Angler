"""Rendering the forecast: terminal output and a self-contained HTML page."""

from __future__ import annotations

import html
import os
import sys
from datetime import datetime
from typing import Optional

from .conditions import summarise_wind
from .forecast import Forecast
from .scoring import DayForecast, HourScore

BLOCKS = "░▏▎▍▌▋▊▉█"

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
COLOURS = {
    "PRIME": "\033[38;5;48m",
    "GOOD": "\033[38;5;41m",
    "FAIR": "\033[38;5;220m",
    "SLOW": "\033[38;5;208m",
    "POOR": "\033[38;5;131m",
}


def use_colour(stream=sys.stdout) -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    return hasattr(stream, "isatty") and stream.isatty()


class Painter:
    """Applies ANSI colour, or doesn't."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def __call__(self, text: str, *codes: str) -> str:
        if not self.enabled or not codes:
            return text
        return "".join(codes) + text + RESET

    def rating(self, text: str, rating: str, bold: bool = False) -> str:
        codes = [COLOURS.get(rating, "")]
        if bold:
            codes.append(BOLD)
        return self(text, *[code for code in codes if code])


def bar(score: float, width: int = 12) -> str:
    """A fine-grained horizontal bar for a 0..100 score."""
    filled = max(0.0, min(1.0, score / 100.0)) * width
    whole = int(filled)
    remainder = filled - whole
    partial = BLOCKS[int(remainder * 8)] if whole < width else ""
    return ("█" * whole + partial).ljust(width, "░")


def _hhmm(moment: Optional[datetime]) -> str:
    return moment.strftime("%H:%M") if moment else "--:--"


def _moon_glyph(illumination: float, phase: str) -> str:
    if "New" in phase:
        return "○"
    if "Full" in phase:
        return "●"
    if "quarter" in phase:
        return "◑" if "First" in phase else "◐"
    return "◕" if illumination > 0.5 else "◔"


def render_terminal(
    forecast: Forecast,
    *,
    colour: Optional[bool] = None,
    show_hours: bool = True,
    explain: bool = False,
) -> str:
    paint = Painter(use_colour() if colour is None else colour)
    spot = forecast.spot
    lines: list[str] = []

    title = f"SEA TROUT FORECAST — {spot.name}"
    lines.append(paint(title, BOLD))
    lines.append(
        paint(
            f"{spot.latitude:.4f}, {spot.longitude:.4f} · beach faces "
            f"{summarise_wind(spot.shore_facing)} ({spot.shore_facing:.0f}°) · "
            f"{forecast.source} · generated "
            f"{forecast.generated_at.strftime('%a %d %b %H:%M %Z')}",
            DIM,
        )
    )
    for warning in forecast.warnings:
        lines.append(paint(f"! {warning}", COLOURS["SLOW"]))
    lines.append("")

    for day in forecast.days:
        lines.extend(_render_day(day, paint, show_hours=show_hours))
        lines.append("")

    if explain:
        lines.extend(_render_explanation(forecast, paint))

    return "\n".join(lines).rstrip() + "\n"


def _render_day(day: DayForecast, paint: Painter, *, show_hours: bool) -> list[str]:
    moon = day.moon
    remaining = (
        f"  (from {day.hours[0].time.strftime('%H:%M')})"
        if day.hours and day.hours[0].time.hour > 0
        else ""
    )
    header = (
        f"{day.date.strftime('%a %d %b')}  "
        + paint.rating(bar(day.day_score, 12), day.rating)
        + f" {day.day_score:5.1f} "
        + paint.rating(day.rating, day.rating, bold=True)
        + (paint(remaining, DIM) if remaining else "")
    )
    lines = [header]
    lines.append(
        paint(
            f"  {_moon_glyph(moon.illumination, moon.phase)} {moon.phase}"
            f" {moon.illumination * 100:.0f}%  ·  moon rise {_hhmm(moon.moonrise)}"
            f" set {_hhmm(moon.moonset)}  ·  overhead {_hhmm(moon.overhead)}"
            f" underfoot {_hhmm(moon.underfoot)}  ·  sun {_hhmm(day.sunrise)}"
            f"–{_hhmm(day.sunset)}",
            DIM,
        )
    )

    if day.windows:
        lines.append("  Best windows")
        for window in day.windows:
            lines.append(
                "    "
                + paint.rating(
                    f"{_hhmm(window.start)}–{_hhmm(window.end)}", window.rating, bold=True
                )
                + f"  peak {window.peak_score:.0f} at {_hhmm(window.peak)}"
                + paint(f"  · {window.reason}", DIM)
            )
    else:
        lines.append(paint("  No stand-out windows today.", DIM))

    if show_hours:
        lines.append("")
        lines.append(paint(_row(_HEADERS), DIM))
        for hour in day.hours:
            lines.append(_render_hour(hour, paint))
    return lines


# (label, width, right-aligned) for the hourly table.
_COLUMNS = (
    ("time", 5, False),
    ("", 12, False),  # score bar
    ("score", 5, True),
    ("", 5, False),  # rating word
    ("wind", 10, False),
    ("cloud", 5, True),
    ("hPa", 6, True),
    ("3h", 5, True),
    ("sea", 6, True),
    ("solunar", 0, False),
)
_HEADERS = [column[0] for column in _COLUMNS]


def _row(cells: list[str]) -> str:
    """Lay cells out in fixed columns, ignoring ANSI codes when padding."""
    parts = []
    for text, (_, width, right) in zip(cells, _COLUMNS):
        if not width:
            parts.append(text)
            continue
        padding = " " * max(0, width - _visible_len(text))
        parts.append(padding + text if right else text + padding)
    return ("   " + "  ".join(parts)).rstrip()


def _render_hour(hour: HourScore, paint: Painter) -> str:
    conditions = hour.hour
    wind = (
        f"{summarise_wind(conditions.wind_from_deg):>3} "
        f"{conditions.wind_speed_ms:2.0f} m/s"
        if conditions.wind_speed_ms is not None
        else "–"
    )
    marker = ""
    if hour.solunar_period is not None:
        marker = ("◆ " if hour.solunar_period.kind == "major" else "◇ ") + (
            hour.solunar_period.label
        )
    cells = [
        hour.time.strftime("%H:%M"),
        paint.rating(bar(hour.score, 12), hour.rating),
        f"{hour.score:.0f}",
        paint.rating(hour.rating, hour.rating),
        wind,
        _num(conditions.cloud_cover_pct, "{:.0f}%"),
        _num(conditions.pressure_hpa, "{:.0f}"),
        _num(conditions.pressure_trend_3h, "{:+.1f}"),
        _num(conditions.water_temp_c, "{:.1f}°"),
        paint(marker, DIM),
    ]
    return _row(cells)


def _visible_len(text: str) -> int:
    """Length of ``text`` ignoring ANSI escape sequences."""
    length, index = 0, 0
    while index < len(text):
        if text[index] == "\033":
            while index < len(text) and text[index] != "m":
                index += 1
            index += 1
        else:
            length += 1
            index += 1
    return length


def _render_explanation(forecast: Forecast, paint: Painter) -> list[str]:
    lines = [paint("Why the best hour scores what it does", BOLD)]
    hours = forecast.all_hours
    if not hours:
        return lines
    best = max(hours, key=lambda hour: hour.score)
    lines.append(
        f"  {best.time.strftime('%a %d %b %H:%M')} — "
        + paint.rating(f"{best.score:.1f} {best.rating}", best.rating, bold=True)
    )
    for factor in best.factors:
        if not factor.available:
            lines.append(paint(f"    {factor.name:<14} n/a    {factor.note}", DIM))
            continue
        lines.append(
            f"    {factor.name:<14} {bar((factor.value or 0) * 100, 10)} "
            f"{(factor.value or 0) * 100:5.1f}  "
            f"(weight {factor.weight:.0f})  {factor.note}"
        )
    if best.penalty_note:
        lines.append(
            paint(
                f"    fishability    ×{best.penalty:.2f}  {best.penalty_note}",
                COLOURS["SLOW"],
            )
        )
    return lines


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

HTML_STYLE = """
:root {
  --bg: #f6f7f5; --panel: #ffffff; --ink: #1a1c19; --muted: #5d6560;
  --line: #dce0da; --accent: #1f6f5c;
}
@media (prefers-color-scheme: dark) {
  :root { --bg: #101311; --panel: #181c19; --ink: #e8ebe6; --muted: #99a29b;
          --line: #262b27; --accent: #57c9a5; }
}
:root[data-theme="dark"] {
  --bg: #101311; --panel: #181c19; --ink: #e8ebe6; --muted: #99a29b;
  --line: #262b27; --accent: #57c9a5;
}
:root[data-theme="light"] {
  --bg: #f6f7f5; --panel: #ffffff; --ink: #1a1c19; --muted: #5d6560;
  --line: #dce0da; --accent: #1f6f5c;
}
body { margin: 0; padding: 2rem 1.25rem 4rem; background: var(--bg); color: var(--ink);
  font: 16px/1.55 ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif; }
.wrap { max-width: 60rem; margin: 0 auto; }
h1 { font-size: 1.55rem; margin: 0 0 .25rem; letter-spacing: -.01em; }
.sub { color: var(--muted); font-size: .9rem; margin-bottom: 1.5rem; }
.warn { background: #ffdf9e2e; border: 1px solid #d9a23f66; color: var(--ink);
  padding: .6rem .8rem; border-radius: .5rem; font-size: .88rem; margin-bottom: 1rem; }
.day { background: var(--panel); border: 1px solid var(--line); border-radius: .9rem;
  padding: 1.1rem 1.2rem; margin-bottom: 1.1rem; }
.day-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: .75rem; }
.day-head h2 { font-size: 1.1rem; margin: 0; }
.score { font-variant-numeric: tabular-nums; font-weight: 700; font-size: 1.35rem; }
.pill { font-size: .72rem; letter-spacing: .09em; font-weight: 700; padding: .18rem .5rem;
  border-radius: 99px; color: #08130f; }
.astro { color: var(--muted); font-size: .82rem; margin: .5rem 0 .9rem; }
.windows { list-style: none; padding: 0; margin: 0 0 1rem; }
.windows li { display: flex; flex-wrap: wrap; gap: .5rem; align-items: baseline;
  padding: .45rem .6rem; border-left: 3px solid var(--accent); background: #7f7f7f14;
  border-radius: .35rem; margin-bottom: .4rem; font-size: .92rem; }
.windows b { font-variant-numeric: tabular-nums; }
.windows .why { color: var(--muted); font-size: .85rem; }
.strip { display: grid; grid-template-columns: repeat(auto-fit, minmax(2.1rem, 1fr));
  gap: 2px; margin-top: .3rem; }
.slot { text-align: center; font-size: .6rem; color: var(--muted); }
.slot .col { height: 3.2rem; border-radius: 3px; display: block; margin-bottom: .2rem;
  position: relative; background: #7f7f7f1f; overflow: hidden; }
.slot .fill { position: absolute; bottom: 0; left: 0; right: 0; }
.legend { color: var(--muted); font-size: .78rem; margin-top: .6rem; }
table { width: 100%; border-collapse: collapse; font-size: .84rem; margin-top: .9rem; }
th, td { text-align: right; padding: .3rem .4rem; border-bottom: 1px solid var(--line);
  font-variant-numeric: tabular-nums; white-space: nowrap; }
th:first-child, td:first-child, th:last-child, td:last-child { text-align: left; }
th { color: var(--muted); font-weight: 600; font-size: .74rem; text-transform: uppercase;
  letter-spacing: .06em; }
.scroll { overflow-x: auto; }
footer { color: var(--muted); font-size: .8rem; margin-top: 2rem; }
"""

RATING_COLOURS = {
    "PRIME": "#2fbf8f",
    "GOOD": "#6cc24a",
    "FAIR": "#e9c341",
    "SLOW": "#e08a3c",
    "POOR": "#b06a6a",
}


def render_html(forecast: Forecast) -> str:
    spot = forecast.spot
    escape = html.escape
    parts: list[str] = []
    parts.append(f"<title>Sea trout forecast — {escape(spot.name)}</title>")
    parts.append(f"<style>{HTML_STYLE}</style>")
    parts.append('<div class="wrap">')
    parts.append(f"<h1>Sea trout — {escape(spot.name)}</h1>")
    parts.append(
        f'<p class="sub">{spot.latitude:.4f}, {spot.longitude:.4f} · beach faces '
        f"{summarise_wind(spot.shore_facing)} ({spot.shore_facing:.0f}°) · "
        f"{escape(forecast.source)} · generated "
        f"{forecast.generated_at.strftime('%a %d %b %Y %H:%M %Z')}</p>"
    )
    for warning in forecast.warnings:
        parts.append(f'<p class="warn">{escape(warning)}</p>')

    for day in forecast.days:
        parts.append(_html_day(day))

    parts.append(
        "<footer>Scored on solunar periods, barometric pressure, sea temperature, "
        "wind against the shore, and cloud &amp; light. No tide model — check a "
        "tide table before you go.</footer>"
    )
    parts.append("</div>")
    return "\n".join(parts)


def _html_day(day: DayForecast) -> str:
    escape = html.escape
    moon = day.moon
    colour = RATING_COLOURS.get(day.rating, "#888")
    rows = "\n".join(
        "<tr>"
        f"<td>{hour.time.strftime('%H:%M')}</td>"
        f"<td><b style='color:{RATING_COLOURS.get(hour.rating, '#888')}'>"
        f"{hour.score:.0f}</b></td>"
        f"<td>{summarise_wind(hour.hour.wind_from_deg)} "
        f"{_num(hour.hour.wind_speed_ms, '{:.0f}')} m/s</td>"
        f"<td>{_num(hour.hour.cloud_cover_pct, '{:.0f}')}%</td>"
        f"<td>{_num(hour.hour.pressure_hpa, '{:.0f}')}</td>"
        f"<td>{_num(hour.hour.pressure_trend_3h, '{:+.1f}')}</td>"
        f"<td>{_num(hour.hour.water_temp_c, '{:.1f}')}°</td>"
        f"<td>{escape(hour.solunar_period.label if hour.solunar_period else '')}</td>"
        "</tr>"
        for hour in day.hours
    )
    slots = "\n".join(
        f'<div class="slot"><span class="col"><span class="fill" '
        f'style="height:{max(4.0, hour.score):.0f}%;'
        f'background:{RATING_COLOURS.get(hour.rating, "#888")}"></span></span>'
        f'{hour.time.strftime("%H")}</div>'
        for hour in day.hours
    )
    windows = (
        "\n".join(
            f"<li><b>{window.start.strftime('%H:%M')}–{window.end.strftime('%H:%M')}</b>"
            f'<span class="pill" style="background:'
            f'{RATING_COLOURS.get(window.rating, "#888")}">{window.rating}</span>'
            f"<span>peak {window.peak_score:.0f} at "
            f"{window.peak.strftime('%H:%M')}</span>"
            f'<span class="why">{escape(window.reason)}</span></li>'
            for window in day.windows
        )
        or "<li>No stand-out windows.</li>"
    )
    return f"""<section class="day">
  <div class="day-head">
    <h2>{day.date.strftime('%A %d %B')}</h2>
    <span class="score" style="color:{colour}">{day.day_score:.0f}</span>
    <span class="pill" style="background:{colour}">{day.rating}</span>
  </div>
  <p class="astro">{_moon_glyph(moon.illumination, moon.phase)} {escape(moon.phase)}
    {moon.illumination * 100:.0f}% · moon {_hhmm(moon.moonrise)}–{_hhmm(moon.moonset)}
    · overhead {_hhmm(moon.overhead)} · underfoot {_hhmm(moon.underfoot)}
    · sun {_hhmm(day.sunrise)}–{_hhmm(day.sunset)}</p>
  <ul class="windows">{windows}</ul>
  <div class="strip">{slots}</div>
  <p class="legend">Hourly score, local time.</p>
  <div class="scroll"><table>
    <tr><th>Time</th><th>Score</th><th>Wind</th><th>Cloud</th><th>hPa</th>
        <th>3h</th><th>Sea</th><th>Solunar</th></tr>
    {rows}
  </table></div>
</section>"""


def _num(value: Optional[float], fmt: str) -> str:
    return fmt.format(value) if value is not None else "–"
