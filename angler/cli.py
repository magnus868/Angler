"""Command line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from .conditions import ForecastUnavailable, load_conditions
from .forecast import build_forecast, to_dict
from .report import render_html, render_terminal
from .spots import DEFAULT_SPOT, SPOTS, Spot


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="angler",
        description=(
            "Sea trout forecast for beach fishing: solunar periods, barometric "
            "pressure, sea temperature, wind and cloud cover."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "examples:\n"
            "  angler                      three days at Norðragøta\n"
            "  angler --days 5 --explain   longer view, with the maths shown\n"
            "  angler --spot sandur        another mark\n"
            "  angler --lat 62.10 --lon -6.74 --shore-facing 290\n"
            "  angler --html forecast.html\n"
            "  angler --simulate           invented weather, for a look around\n"
        ),
    )
    parser.add_argument(
        "--spot",
        choices=sorted(SPOTS),
        default=DEFAULT_SPOT.key,
        help="named mark to forecast for (default: %(default)s)",
    )
    parser.add_argument("--lat", type=float, help="latitude, overrides --spot")
    parser.add_argument("--lon", type=float, help="longitude, overrides --spot")
    parser.add_argument(
        "--shore-facing",
        type=float,
        help=(
            "compass bearing you face when looking out to sea from the beach; "
            "this is what makes a wind onshore or offshore"
        ),
    )
    parser.add_argument("--timezone", help="IANA timezone for a custom location")
    parser.add_argument("--name", help="label for a custom location")
    parser.add_argument(
        "--days", type=int, default=3, help="days to forecast, 1-7 (default: %(default)s)"
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="just the day ratings and best windows, no hourly table",
    )
    parser.add_argument(
        "--explain",
        action="store_true",
        help="show the factor breakdown behind the best hour",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")
    parser.add_argument(
        "--html", metavar="FILE", help="also write a self-contained HTML page"
    )
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="score invented weather instead of a real forecast (offline demo)",
    )
    parser.add_argument(
        "--offline", action="store_true", help="use the cache only, never the network"
    )
    parser.add_argument(
        "--no-cache", action="store_true", help="always re-fetch, ignoring the cache"
    )
    parser.add_argument(
        "--all-hours",
        action="store_true",
        help="include hours earlier today that have already passed",
    )
    parser.add_argument(
        "--colour",
        choices=("auto", "always", "never"),
        default="auto",
        help="colourise terminal output (default: %(default)s)",
    )
    return parser


def resolve_spot(args: argparse.Namespace) -> Spot:
    base = SPOTS[args.spot]
    if args.lat is None and args.lon is None:
        if args.shore_facing is None:
            return base
        return Spot(
            key=base.key,
            name=base.name,
            latitude=base.latitude,
            longitude=base.longitude,
            timezone=base.timezone,
            shore_facing=args.shore_facing,
            note=base.note,
        )
    if args.lat is None or args.lon is None:
        raise SystemExit("error: --lat and --lon must be given together")
    return Spot(
        key="custom",
        name=args.name or f"{args.lat:.4f}, {args.lon:.4f}",
        latitude=args.lat,
        longitude=args.lon,
        timezone=args.timezone or base.timezone,
        shore_facing=(
            args.shore_facing if args.shore_facing is not None else base.shore_facing
        ),
        note="custom location",
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    days = max(1, min(7, args.days))
    spot = resolve_spot(args)

    try:
        series = load_conditions(
            spot,
            days=days,
            use_cache=not args.no_cache,
            offline=args.offline,
            simulate=args.simulate,
        )
    except ForecastUnavailable as error:
        print(f"angler: {error}", file=sys.stderr)
        print(
            "angler: try --offline to use the last cached forecast, "
            "or --simulate for a demo run.",
            file=sys.stderr,
        )
        return 2

    forecast = build_forecast(series, from_now=not args.all_hours, days=days)

    if args.html:
        path = Path(args.html)
        path.write_text(render_html(forecast), "utf-8")
        if not args.json:
            print(f"wrote {path}", file=sys.stderr)

    if args.json:
        json.dump(to_dict(forecast), sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
        return 0

    colour = {"auto": None, "always": True, "never": False}[args.colour]
    sys.stdout.write(
        render_terminal(
            forecast,
            colour=colour,
            show_hours=not args.summary,
            explain=args.explain,
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
