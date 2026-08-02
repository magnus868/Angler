# Angler

A sea trout forecast for beach fishing, built around Norðragøta.

It scores every hour of the next few days from 0 to 100 on the five things that
decide whether it is worth walking down to the beach:

| Factor | Weight | What it rewards |
| --- | ---: | --- |
| Solunar | 22 | Moon overhead or underfoot; moonrise and moonset; springs over neaps |
| Wind | 22 | A ripple rather than flat calm or a gale, blowing onshore rather than off |
| Light & cloud | 20 | Low light at dawn and dusk; cloud cover taking the glare off a bright day |
| Barometric pressure | 18 | A falling glass ahead of a front; not the bright rising spell behind it |
| Water temperature | 18 | 9–13 °C; sea trout go off the feed cold and go deep when it is warm |

Then it tells you the best windows to fish, and why.

```
$ angler

SEA TROUT FORECAST — Norðragøta
62.1975, -6.7439 · beach faces SE (135°) · Open-Meteo (live) · generated Sun 02 Aug 23:45 WEST

Mon 03 Aug  ██████████▌░  88.4 PRIME
  ◕ Waning gibbous 77%  ·  moon rise 22:14 set 11:47  ·  overhead 04:49 underfoot 17:11  ·  sun 04:56–22:07
  Best windows
    04:00–06:00  peak 100 at 05:00  · light & cloud — twilight — prime low light, 75% cloud, overcast cover
    22:00–23:00  peak 97 at 22:00  · wind — ENE 8 m/s (side-onshore), good ripple
    17:00–19:00  peak 95 at 17:00  · solunar — major period at peak (moon underfoot)

   time                 score         wind        cloud     hPa     3h     sea  solunar
   00:00  █████████░░░     76  GOOD    NE  4 m/s    72%    1011      –   11.2°
   01:00  ████████▊░░░     73  GOOD    NE  5 m/s    80%    1010      –   11.2°
   ...
   04:00  ██████████▍░     87  PRIME   NE  5 m/s    61%    1009   -1.2   11.2°  ◆ moon overhead
   05:00  ████████████    100  PRIME   NE  6 m/s    89%    1010   -0.6   11.2°  ◆ moon overhead
```

## Install

No dependencies beyond the Python standard library. Python 3.9 or newer.

```sh
git clone https://github.com/magnus868/Angler.git
cd Angler
pip install -e .        # gives you the `angler` command
```

Or just run it out of the checkout: `python3 -m angler`.

## Use

```sh
angler                                  # three days at Norðragøta
angler --days 5 --explain               # longer view, and the maths behind the best hour
angler --summary                        # just the ratings and the windows
angler --spot leirvik                   # another mark
angler --lat 62.10 --lon -6.74 --shore-facing 290 --name "My beach"
angler --html forecast.html             # a self-contained page for your phone
angler --json                           # everything, for something else to consume
angler --simulate                       # invented weather, to see how it behaves
angler --offline                        # last cached forecast, no network
```

Forecasts are cached for 30 minutes under `~/.cache/angler`, so running it
repeatedly costs nothing.

### Setting up your own mark

The one number worth getting right is `--shore-facing`: the compass bearing you
look along when you stand on the beach and face the water. It is what turns a
raw wind direction into "onshore" or "offshore", and it is the difference
between the wind score helping you and misleading you.

Norðragøta ships as 135° — the beach at the head of Gøtuvík, with the bay
opening south-east. If you fish a different corner of the bay, pass your own
bearing or add a `Spot` to `angler/spots.py`.

## How the score is built

Each factor is scored 0–1 from a piecewise curve, weighted, and averaged. Then
two things happen to it:

**Fishability.** Gusts and swell scale the whole score down — a perfect solunar
window in a 25 m/s gust with a 3 m sea is still not a session. These are smooth
ramps, not thresholds, so two adjacent hours never jump because one of them
crossed a line.

**Stretching.** The weighted average of five factors sits in a narrow band in
practice — something is always half-decent, and something is always wrong. Left
raw, a dead flat bright noon scores 0.50 and a perfect falling-barometer dusk
scores 0.83, and every hour of every day reads "good". So the working band
(0.32–0.92) is stretched across the full 0–100 scale, which is what makes the
ratings mean anything:

| Score | Rating |
| ---: | --- |
| 82–100 | PRIME |
| 66–81 | GOOD |
| 48–65 | FAIR |
| 30–47 | SLOW |
| 0–29 | POOR |

A day's headline number is its best three consecutive hours — how good the best
session looks, not how good the average hour is.

The calibration is pinned by tests: a flat calm bright day under a rising 1026
mb cannot climb above SLOW no matter what else lines up, and a post-frontal gale
stays POOR. If a change to the curves breaks that, the suite says so.

## Solunar

Major periods are the two hours centred on the Moon's upper and lower
culmination — overhead and underfoot. Minor periods are the ninety minutes
centred on moonrise and moonset. Both are weighted by phase: new and full moon
score highest and the quarters lowest, and there is a small bonus near perigee.

The honest reason to include any of this on a beach is tide. A lunar transit and
the tidal bulge that follows it are the same clock, so the solunar periods are a
rough proxy for moving water. **A rough proxy is not a tide table** — see below.

## Accuracy and limits

- **No tide model.** This is the biggest single gap. Moving water matters
  enormously for beach sea trout, and nothing here knows the state of the tide
  at Gøtuvík. Check a tide table alongside this; where a solunar period lands on
  a running tide, that is your session.
- **Sun and Moon positions** use the low-precision series from the Astronomical
  Almanac: the Sun to about 0.01°, the Moon to about 0.3°. That puts moonrise,
  moonset and the culminations within a couple of minutes — far finer than the
  hour-wide windows built on them. The maths is checked against the obliquity of
  the ecliptic, the equation of time, the length of the synodic month, the
  Moon's distance range, and the fact that a full moon crosses the meridian at
  local midnight.
- **The weights are opinions**, not a fitted model. They encode how sea trout
  are usually said to behave on a Faroese beach; they are not derived from catch
  records. Treat the number as a way of ranking hours against each other, not as
  a probability of catching.
- **Sea surface temperature** comes from a marine model on a coarse grid, and
  for some coastal points there is none. When it is missing the factor drops out
  and the other four are renormalised — the forecast still works, and says so.
- **Weather forecasts get less right the further out they go.** Day 5 is a hint;
  day 1 is a plan.

## Data

[Open-Meteo](https://open-meteo.com) — no API key, no account, free for
non-commercial use.

- Forecast API: pressure at mean sea level, 10 m wind speed/gusts/direction,
  cloud cover, air temperature, precipitation.
- Marine API: sea surface temperature, wave height.

Sun and Moon positions are computed locally; nothing about the astronomy needs
the network.

## Tests

```sh
python3 -m unittest discover -s tests -t .
```

149 tests, no dependencies, no network. Run on Python 3.11.
