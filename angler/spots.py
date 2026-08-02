"""Fishing marks the forecast can be run for."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Spot:
    """A beach or shoreline mark.

    ``shore_facing`` is the compass bearing you look along when you stand on
    the beach facing the water -- 135 means the beach opens to the south-east.
    It is what turns a raw wind direction into "onshore" or "offshore", so it
    is worth getting right for your own marks; everything else is just
    geography.
    """

    key: str
    name: str
    latitude: float
    longitude: float
    timezone: str
    shore_facing: float
    note: str = ""

    @property
    def label(self) -> str:
        return f"{self.name} ({self.latitude:.4f}, {self.longitude:.4f})"


NORDRAGOTA = Spot(
    key="nordragota",
    name="Norðragøta",
    latitude=62.1975,
    longitude=-6.7439,
    timezone="Atlantic/Faroe",
    shore_facing=135.0,
    note=(
        "Beach at the head of Gøtuvík, Eysturoy. The bay opens to the "
        "south-east, so SE winds push in onshore and NW winds blow off the land."
    ),
)

SPOTS: dict[str, Spot] = {
    spot.key: spot
    for spot in (
        NORDRAGOTA,
        Spot(
            key="leirvik",
            name="Leirvík",
            latitude=62.2986,
            longitude=-6.7333,
            timezone="Atlantic/Faroe",
            shore_facing=70.0,
            note="Sandy bay on north-east Eysturoy, open to the east-north-east.",
        ),
        Spot(
            key="sandur",
            name="Sandur",
            latitude=61.8375,
            longitude=-6.8125,
            timezone="Atlantic/Faroe",
            shore_facing=200.0,
            note="Wide sand beach on Sandoy, facing south-south-west.",
        ),
        Spot(
            key="toftir",
            name="Toftir",
            latitude=62.1017,
            longitude=-6.7392,
            timezone="Atlantic/Faroe",
            shore_facing=290.0,
            note="Skálafjørður shoreline, facing west-north-west across the fjord.",
        ),
    )
}

DEFAULT_SPOT = NORDRAGOTA
