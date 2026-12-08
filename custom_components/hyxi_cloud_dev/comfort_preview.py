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
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from . import ai_plan

SETTINGS = range(ai_plan.COMFORT_MIN, ai_plan.COMFORT_MAX + 1)
# The longest EV charge the best start time is worked out for.
EV_MAX_HOURS = 8
# The fewest hours of history the temperature model is fitted on, and the
# least spread (°C, standard deviation) of temperatures it needs to tell the
# heat pump's response from noise.
MODEL_MIN_HOURS = 24
MODEL_MIN_SPREAD = 0.5
# Hours the heat pump used less than this (mean W) or reported a COP below
# COP_MIN weren't heating, so they say nothing about its COP.
RUNNING_W = 50
COP_MIN = 1.0


@dataclass(frozen=True)
class Line:
    """A least-squares straight line y = base + slope * x, and how much of
    y's spread it explains (r2, 0 to 1)."""

    base: float
    slope: float
    r2: float

    def at(self, x: float) -> float:
        """y at x."""
        return self.base + self.slope * x


def fit_line(points: Sequence[tuple[float, float]]) -> Line | None:
    """The least-squares line through (x, y) points; None with fewer than
    MODEL_MIN_HOURS points or x spread less than MODEL_MIN_SPREAD."""
    count = len(points)
    if count < MODEL_MIN_HOURS:
        return None
    mean_x = sum(x for x, _ in points) / count
    mean_y = sum(y for _, y in points) / count
    sxx = sum((x - mean_x) ** 2 for x, _ in points)
    if sxx < count * MODEL_MIN_SPREAD**2:
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in points) / sxx
    base = mean_y - slope * mean_x
    total = sum((y - mean_y) ** 2 for _, y in points)
    residual = sum((y - base - slope * x) ** 2 for x, y in points)
    return Line(base, slope, 1 - residual / total if total else 0.0)


@dataclass(frozen=True)
class UsageModel:
    """How much the heat pump uses at an indoor and outdoor temperature,
    fitted on its history (fit_usage).

    demand is a line in the gap between indoor and outdoor temperature: the
    house's heat demand (W of heat) when there is a COP line, else the heat
    pump's electric power straight away. With a COP line, the electric power
    is that demand divided by the COP at the outdoor temperature.
    """

    demand: Line
    hours: int
    cop: Line | None = None

    def cop_at(self, outdoor: float) -> float | None:
        """The COP at an outdoor temperature, never below COP_MIN."""
        return max(self.cop.at(outdoor), COP_MIN) if self.cop is not None else None

    def kwh(self, indoor: float, outdoor: float) -> float:
        """The guessed use in an hour at these temperatures, never below 0."""
        watts = max(self.demand.at(indoor - outdoor), 0.0)
        cop = self.cop_at(outdoor)
        return (watts / cop if cop is not None else watts) / 1000

    def as_dict(self) -> dict[str, Any]:
        """The model as the card shows it."""
        cop = self.cop
        return {
            "basis": "heat" if cop is not None else "electric",
            "base_w": round(self.demand.base),
            "w_per_degree": round(self.demand.slope, 1),
            "hours": self.hours,
            "r2": round(self.demand.r2, 2),
            "cop": None
            if cop is None
            else {
                "at_0": round(max(cop.at(0), COP_MIN), 2),
                "at_7": round(max(cop.at(7), COP_MIN), 2),
                "per_degree": round(cop.slope, 3),
                "r2": round(cop.r2, 2),
            },
        }


def fit_usage(
    samples: Iterable[tuple[float, float, float, float | None]],
) -> UsageModel | None:
    """Fit the heat pump's use on its history: (electric power W, indoor °C,
    outdoor °C, COP or None) per hour.

    With a COP in enough hours it ran, the heat it delivered (power x COP)
    is fitted on the indoor-outdoor gap, and the COP on the outdoor
    temperature (a constant when the outdoor temperature hardly moved), so
    a colder hour costs more both for the house's demand and the heat
    pump's lower COP. Otherwise the electric power is fitted on the gap.
    None when no fit shows a colder outside taking more.
    """
    rows = list(samples)
    running = [
        (power, indoor, outdoor, cop)
        for power, indoor, outdoor, cop in rows
        if cop is not None and cop >= COP_MIN and power >= RUNNING_W
    ]
    if len(running) >= MODEL_MIN_HOURS:
        heat = fit_line(
            [(indoor - outdoor, power * cop) for power, indoor, outdoor, cop in running]
        )
        cops = [(outdoor, cop) for _, _, outdoor, cop in running]
        cop_line = fit_line(cops) or Line(sum(c for _, c in cops) / len(cops), 0, 0)
        if heat is not None and heat.slope > 0:
            return UsageModel(heat, len(running), cop_line)
    electric = fit_line(
        [(indoor - outdoor, power) for power, indoor, outdoor, _ in rows]
    )
    if electric is None or electric.slope <= 0:
        return None
    return UsageModel(electric, len(rows))


@dataclass(frozen=True)
class HeatingInputs:
    """What the heating preview is worked out from: the target and minimum
    temperature, the heat pump's rated power, and its guessed use, as a use
    per coming hour (guessed_usage) or as a model with the outdoor
    temperature of every coming hour."""

    target: float
    minimum: float
    rated_w: float
    usage: Sequence[float] | None = None
    model: UsageModel | None = None
    outdoor: Sequence[float] | None = None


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
    prices: Sequence[float], heating: HeatingInputs
) -> list[dict[str, Any]]:
    """Per slider setting: the hours worth heating to the target in (1) or
    not (0), the comfort floor for the other hours, the price limit, and
    the energy and cost.

    With a model and the outdoor temperature of every coming hour, the
    energy is the model's guess for every hour (heating to the target in
    hours worth it, keeping the floor in the others), per hour in "usage".
    Otherwise it is that of the hours worth heating in only: the guessed use
    per hour when there is one, else the heat pump at its rated power the
    whole hour (the most it can use).

    An hour at a price of zero or less is free; solar surplus hours aren't
    known ahead, so they only show up as they come.
    """
    target, minimum = heating.target, heating.minimum
    model, outdoor = heating.model, heating.outdoor
    if model is not None and outdoor is not None and len(outdoor) == len(prices):
        return _modelled_levels(prices, target, minimum, model, outdoor)
    kwh = (
        list(heating.usage)
        if heating.usage is not None
        else [heating.rated_w / 1000] * len(prices)
    )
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


def _modelled_levels(
    prices: Sequence[float],
    target: float,
    minimum: float,
    model: UsageModel,
    outdoor: Sequence[float],
) -> list[dict[str, Any]]:
    levels = []
    for setting in SETTINGS:
        comfort = ai_plan.comfort_level(setting)
        limit = ai_plan.max_heating_price(prices, comfort)
        floor = ai_plan.comfort_floor(target, minimum, comfort)
        heat = [
            int(ai_plan.heating_affordable(price, limit, price <= 0))
            for price in prices
        ]
        usage = [
            round(model.kwh(target if on else floor, temp), 3)
            for on, temp in zip(heat, outdoor, strict=True)
        ]
        levels.append(
            {
                "setting": setting,
                "floor": round(floor, 1),
                "max_price": None if limit is None else round(limit, 4),
                "heat": heat,
                "hours": sum(heat),
                "usage": usage,
                "kwh": round(sum(usage), 1),
                "cost": _euros(
                    sum(p * kwh for p, kwh in zip(prices, usage, strict=True))
                ),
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
