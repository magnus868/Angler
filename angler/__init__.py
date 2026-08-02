"""Angler — a sea trout forecast for beach fishing.

Scores every hour of the coming days on solunar periods, barometric pressure,
sea temperature, wind against the shore, and cloud cover / light.
"""

from .conditions import ConditionSeries, HourConditions, load_conditions
from .forecast import Forecast, build_forecast, to_dict
from .scoring import DayForecast, HourScore, Window, score_hour
from .spots import DEFAULT_SPOT, SPOTS, Spot

__version__ = "1.0.0"

__all__ = [
    "ConditionSeries",
    "DayForecast",
    "DEFAULT_SPOT",
    "Forecast",
    "HourConditions",
    "HourScore",
    "SPOTS",
    "Spot",
    "Window",
    "build_forecast",
    "load_conditions",
    "score_hour",
    "to_dict",
]
