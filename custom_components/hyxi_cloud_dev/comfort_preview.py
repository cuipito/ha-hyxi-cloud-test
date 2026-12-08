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

from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from . import ai_plan

SETTINGS = range(ai_plan.COMFORT_MIN, ai_plan.COMFORT_MAX + 1)
# The longest EV charge the best start time is worked out for.
EV_MAX_HOURS = 8


def _euros(value: float) -> float:
    return round(value, 2)


def usage_profile(rows: Iterable[tuple[datetime, float]]) -> dict[int, float]:
    """The heat pump's typical use per hour of the day, kWh: the average of
    its hourly mean power (W) for each local hour in the rows."""
    sums: dict[int, list[float]] = {}
    for start, mean_w in rows:
        sums.setdefault(start.hour, []).append(mean_w / 1000)
    return {hour: round(sum(kwh) / len(kwh), 3) for hour, kwh in sums.items()}


def guessed_usage(
    starts: Sequence[datetime], profile: Mapping[int, float]
) -> list[float] | None:
    """The heat pump's guessed use (kWh) in each coming hour, from its
    typical use at that hour of the day; None without a complete profile."""
    if not starts or any(start.hour not in profile for start in starts):
        return None
    return [profile[start.hour] for start in starts]


def heating_levels(
    prices: Sequence[float],
    target: float,
    minimum: float,
    rated_w: float,
    usage: Sequence[float] | None = None,
) -> list[dict[str, Any]]:
    """Per slider setting: the hours worth heating to the target in (1) or
    not (0), the comfort floor for the other hours, the price limit, and
    the energy and cost of heating in those hours: the guessed use per hour
    when there is one (guessed_usage), else the heat pump at its rated power
    the whole hour (the most it can use).

    An hour at a price of zero or less is free; solar surplus hours aren't
    known ahead, so they only show up as they come.
    """
    kwh = list(usage) if usage is not None else [rated_w / 1000] * len(prices)
    levels = []
    for setting in SETTINGS:
        comfort = ai_plan.comfort_level(setting)
        limit = ai_plan.max_heating_price(prices, comfort)
        heat = [
            int(ai_plan.heating_affordable(price, limit, price <= 0))
            for price in prices
        ]
        hours = list(zip(prices, kwh, heat, strict=True))
        levels.append(
            {
                "setting": setting,
                "floor": round(ai_plan.comfort_floor(target, minimum, comfort), 1),
                "max_price": None if limit is None else round(limit, 4),
                "heat": heat,
                "hours": sum(heat),
                "kwh": round(sum(energy for _, energy, on in hours if on), 1),
                "cost": _euros(sum(p * energy for p, energy, on in hours if on)),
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


def best_windows(prices: Sequence[float], top_w: float) -> list[dict[str, Any]]:
    """For a charge of 1 to EV_MAX_HOURS hours: the coming hour to start in
    for the lowest average price (the earliest of equals), that average and
    what the charge costs at the charger's top power."""
    windows = []
    for length in range(1, min(EV_MAX_HOURS, len(prices)) + 1):
        totals = [
            sum(prices[start : start + length])
            for start in range(len(prices) - length + 1)
        ]
        best = min(range(len(totals)), key=totals.__getitem__)
        windows.append(
            {
                "hours": length,
                "start": best,
                "average": round(totals[best] / length, 4),
                "kwh": round(top_w / 1000 * length, 1),
                "cost": _euros(top_w / 1000 * totals[best]),
            }
        )
    return windows


def hours(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The coming hours as the card draws them: start and import price."""
    return [{"start": row["start"], "price": row["import"]} for row in rows]
