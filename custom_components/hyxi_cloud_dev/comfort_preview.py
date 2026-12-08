"""What every position of the Comfort vs cost and EV charge level sliders
would do over the coming hours, for the Energy Manager's dashboard card.

The card moves its slider locally and shows the matching level from this
preview straight away, so it never works anything out itself: the hours
worth heating in, the comfort floor and the costs all come from the same
functions the Energy Manager steers by (ai_plan for heating, the EV
charger's grid allowance for the car).

No Home Assistant imports: card.py gathers the inputs and passes them in.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from . import ai_plan

SETTINGS = range(ai_plan.COMFORT_MIN, ai_plan.COMFORT_MAX + 1)


def _euros(value: float) -> float:
    return round(value, 2)


def heating_levels(
    prices: Sequence[float], target: float, minimum: float, rated_w: float
) -> list[dict[str, Any]]:
    """Per slider setting: the hours worth heating to the target in (1) or
    not (0), the comfort floor for the other hours, the price limit, and
    what heating in those hours costs at most (the heat pump at its rated
    power the whole hour).

    An hour at a price of zero or less is free; solar surplus hours aren't
    known ahead, so they only show up as they come.
    """
    kw = rated_w / 1000
    levels = []
    for setting in SETTINGS:
        comfort = ai_plan.comfort_level(setting)
        limit = ai_plan.max_heating_price(prices, comfort)
        heat = [
            int(ai_plan.heating_affordable(price, limit, price <= 0))
            for price in prices
        ]
        cost = sum(kw * price for price, on in zip(prices, heat, strict=True) if on)
        levels.append(
            {
                "setting": setting,
                "floor": round(ai_plan.comfort_floor(target, minimum, comfort), 1),
                "max_price": None if limit is None else round(limit, 4),
                "heat": heat,
                "hours": sum(heat),
                "kwh": round(kw * sum(heat), 1),
                "cost": _euros(cost),
            }
        )
    return levels


def ev_levels(
    prices: Sequence[float],
    top_w: float,
    allowance_w: Callable[[int], float],
) -> list[dict[str, Any]]:
    """Per EV charge level: the grid power the charger may take on top of
    the solar surplus (none at 0: surplus only; the same every hour, as the
    level doesn't follow the price), its share of the charger's top power,
    and what an hour of that costs at the average and the highest price of
    the coming hours."""
    average = sum(prices) / len(prices) if prices else 0.0
    highest = max(prices, default=0.0)
    levels = []
    for level in SETTINGS:
        watts = allowance_w(level)
        kw = watts / 1000
        levels.append(
            {
                "setting": level,
                "allowance_w": round(watts),
                "share": round(watts / top_w, 2) if top_w else 0.0,
                "cost_per_hour": _euros(kw * average),
                "max_cost_per_hour": _euros(kw * highest),
            }
        )
    return levels


def hours(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The coming hours as the card draws them: start and import price."""
    return [{"start": row["start"], "price": row["import"]} for row in rows]
