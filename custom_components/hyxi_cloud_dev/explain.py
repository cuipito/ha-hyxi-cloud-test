"""Explaining the built-in planner's plan in plain language.

The plan (joint_plan.py) is worked out by calculation; this module says why
it does what it does. Every hour gets its reasons (HourReason) from the
plan's own figures: charging from the grid because power is cheap now and
dearer later, selling because the feed-in price beats keeping the energy,
holding the charge for a dearer hour, charging the car in a cheap hour
before its ready time, preheating the house in a cheap hour or letting it
cool in a dear one. The overview adds the cheapest and dearest hours and
the totals. Both need no model.

An AI helper can turn those facts into a short summary in the user's own
language (summary_request); it only words the facts, it never changes the
plan.

No Home Assistant imports: ai_planner.py passes the plan and its inputs in.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, tzinfo
from enum import StrEnum
from typing import Any

from .ai_plan import BatteryAction, HeatingAction, Plan
from .joint_plan import JointPlan, PlanInputs

# A setpoint this close to the target counts as the target.
SETPOINT_MARGIN_C = 0.05
# A later hour has to be at least this much dearer (EUR/kWh) to name it as
# the reason for charging or keeping the charge.
PRICE_MARGIN = 0.005
# The longest summary kept from a model's answer, in characters.
SUMMARY_LIMIT = 1200


class Reason(StrEnum):
    """Why the plan does something in an hour."""

    GRID_CHARGE = "grid_charge"
    SOLAR_CHARGE = "solar_charge"
    SELL = "sell"
    HOLD = "hold"
    COVER = "cover"
    CAR_CHEAP = "car_cheap"
    CAR_SOLAR = "car_solar"
    PREHEAT = "preheat"
    LET_COOL = "let_cool"


@dataclass(frozen=True)
class HourReason:
    """One reason, with the figures it names: the hour's price (EUR/kWh),
    a later price and when that hour starts (the dearer hour charging or
    holding saves for, or the cheaper hour selling buys back in), or a
    setpoint (°C)."""

    reason: Reason
    price: float | None = None
    later_price: float | None = None
    later: datetime | None = None
    setpoint: float | None = None

    def as_dict(self, tz: tzinfo) -> dict[str, Any]:
        """The reason for an entity attribute: its code and figures, so the
        card can word it in the user's language."""
        values: dict[str, Any] = {"reason": self.reason.value}
        if self.price is not None:
            values["price"] = round(self.price, 4)
        if self.later_price is not None:
            values["later_price"] = round(self.later_price, 4)
        if self.later is not None:
            values["later"] = _clock(self.later, tz)
        if self.setpoint is not None:
            values["setpoint"] = round(self.setpoint, 1)
        return values

    def text(self, tz: tzinfo) -> str:
        """The reason in English."""
        price = _euro(self.price)
        later = _euro(self.later_price)
        at = _clock(self.later, tz) if self.later else ""
        setpoint = f"{self.setpoint:.1f} °C" if self.setpoint is not None else ""
        reason = self.reason
        if reason is Reason.GRID_CHARGE:
            text = f"Battery charges from the grid at {price}/kWh"
            if self.later_price is not None:
                text += f"; power costs up to {later} later"
            return text
        if reason is Reason.SOLAR_CHARGE:
            return "Battery stores the solar surplus"
        if reason is Reason.SELL:
            text = f"Battery sells at {price}/kWh"
            if self.later_price is not None:
                text += f"; power costs {later}/kWh at {at}"
            return text
        if reason is Reason.HOLD:
            return f"Battery keeps its charge for {at}, when power costs {later}"
        if reason is Reason.COVER:
            return f"Battery covers the house instead of buying at {price}/kWh"
        if reason is Reason.CAR_CHEAP:
            text = f"Car charges at {price}/kWh"
            if at:
                text += f", one of the cheapest hours before {at}"
            return text
        if reason is Reason.CAR_SOLAR:
            return "Car charges on solar power"
        if reason is Reason.PREHEAT:
            return (
                f"House preheats{' to ' + setpoint if setpoint else ''} at {price}/kWh"
            )
        if setpoint:
            return f"House may cool to {setpoint}: power costs {price}/kWh"
        return f"Heat pump heats less: power costs {price}/kWh"


@dataclass(frozen=True)
class Overview:
    """The plan in a few figures."""

    cost: float
    saving: float
    cheapest: datetime | None = None
    cheapest_price: float | None = None
    dearest: datetime | None = None
    dearest_price: float | None = None
    grid_charge_kwh: float = 0.0
    grid_charge_price: float | None = None
    sold_kwh: float = 0.0
    sold_price: float | None = None
    car_kwh: float = 0.0
    preheat_hours: int = 0
    cool_hours: int = 0

    def as_dict(self, tz: tzinfo) -> dict[str, Any]:
        """The overview for an entity attribute and the AI's facts."""
        return {
            "cost_eur": round(self.cost, 2),
            "saving_eur": round(self.saving, 2),
            "cheapest": _clock(self.cheapest, tz) if self.cheapest else None,
            "cheapest_price": _round(self.cheapest_price),
            "dearest": _clock(self.dearest, tz) if self.dearest else None,
            "dearest_price": _round(self.dearest_price),
            "grid_charge_kwh": round(self.grid_charge_kwh, 1),
            "grid_charge_price": _round(self.grid_charge_price),
            "sold_kwh": round(self.sold_kwh, 1),
            "sold_price": _round(self.sold_price),
            "car_kwh": round(self.car_kwh, 1),
            "preheat_hours": self.preheat_hours,
            "cool_hours": self.cool_hours,
        }

    def text(self, tz: tzinfo) -> str:
        """The overview in a few English sentences."""
        parts = [
            f"Expected cost {self.cost:.2f} EUR, "
            f"{self.saving:.2f} EUR less than without steering."
        ]
        if self.cheapest and self.dearest:
            parts.append(
                f"Cheapest power at {_clock(self.cheapest, tz)} "
                f"({_euro(self.cheapest_price)}/kWh), dearest at "
                f"{_clock(self.dearest, tz)} ({_euro(self.dearest_price)}/kWh)."
            )
        battery = []
        if self.grid_charge_kwh:
            battery.append(
                f"charges {self.grid_charge_kwh:.1f} kWh from the grid at "
                f"{_euro(self.grid_charge_price)}/kWh on average"
            )
        if self.sold_kwh:
            battery.append(
                f"sells {self.sold_kwh:.1f} kWh at "
                f"{_euro(self.sold_price)}/kWh on average"
            )
        if battery:
            parts.append("The battery " + " and ".join(battery) + ".")
        if self.car_kwh:
            parts.append(f"The car gets {self.car_kwh:.1f} kWh.")
        heating = []
        if self.preheat_hours:
            heating.append(f"preheats the house in {self.preheat_hours} h")
        if self.cool_hours:
            heating.append(f"lets it cool in {self.cool_hours} h")
        if heating:
            parts.append("The heat pump " + " and ".join(heating) + ".")
        return " ".join(parts)


@dataclass(frozen=True)
class Explanation:
    """A plan's reasons per hour and its overview."""

    hours: tuple[tuple[HourReason, ...], ...]
    overview: Overview
    starts: tuple[datetime, ...] = field(default_factory=tuple)

    def text(self, tz: tzinfo) -> str:
        """The overview in English."""
        return self.overview.text(tz)

    def annotate(self, plan: Plan, tz: tzinfo) -> Plan:
        """The plan with the overview as its summary and each slot's reasons
        as its note."""
        notes = {
            start: describe(reasons, tz)
            for start, reasons in zip(self.starts, self.hours, strict=True)
        }
        slots = tuple(
            replace(slot, note=notes.get(slot.start, "")) for slot in plan.slots
        )
        return replace(plan, slots=slots, summary=self.text(tz))


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 4)


def _euro(value: float | None) -> str:
    return "?" if value is None else f"{value:.3f} EUR"


def _clock(moment: datetime, tz: tzinfo) -> str:
    return moment.astimezone(tz).strftime("%H:%M")


def explain(inputs: PlanInputs, plan: JointPlan) -> Explanation:
    """Why the plan does what it does in every hour, and its overview."""
    hours = inputs.hours
    reasons: list[tuple[HourReason, ...]] = []
    soc = inputs.battery.soc
    target = (
        inputs.heat.thermal.target
        if inputs.heat is not None and inputs.heat.thermal is not None
        else None
    )
    ready = (
        hours[inputs.car.ready_index].start
        if inputs.car is not None and inputs.car.ready_index < len(hours)
        else None
    )
    grid_charge_wh = grid_charge_cost = sold_wh = sold_value = 0.0
    preheat = cool = 0
    for index, (hour, step) in enumerate(zip(hours, plan.hours, strict=True)):
        later = hours[index + 1 :]
        dearest = max(later, key=lambda h: h.import_price, default=None)
        cheapest = min(later, key=lambda h: h.import_price, default=None)
        dearer = (
            dearest.import_price
            if dearest and dearest.import_price > hour.import_price + PRICE_MARGIN
            else None
        )
        found: list[HourReason] = []
        if step.battery is BatteryAction.CHARGE:
            if step.grid_wh > 0:
                found.append(
                    HourReason(
                        Reason.GRID_CHARGE, price=hour.import_price, later_price=dearer
                    )
                )
                kwh = min(step.grid_wh, max(step.battery_w, 0.0) * hour.hours)
                grid_charge_wh += kwh
                grid_charge_cost += kwh * hour.import_price
            else:
                found.append(HourReason(Reason.SOLAR_CHARGE))
        elif step.battery is BatteryAction.DISCHARGE:
            found.append(
                HourReason(
                    Reason.SELL,
                    price=hour.export_price,
                    later_price=(
                        cheapest.import_price
                        if cheapest and cheapest.import_price < hour.export_price
                        else None
                    ),
                    later=(
                        cheapest.start
                        if cheapest and cheapest.import_price < hour.export_price
                        else None
                    ),
                )
            )
            sold = max(-step.grid_wh, 0.0)
            sold_wh += sold
            sold_value += sold * hour.export_price
        elif step.battery is BatteryAction.HOLD:
            if dearest is not None and dearer is not None:
                found.append(
                    HourReason(Reason.HOLD, later_price=dearer, later=dearest.start)
                )
        elif step.soc_end < soc - 0.05:
            found.append(HourReason(Reason.COVER, price=hour.import_price))
        soc = step.soc_end
        if step.car_wh > 0:
            if step.grid_wh > 0:
                found.append(
                    HourReason(Reason.CAR_CHEAP, price=hour.import_price, later=ready)
                )
            else:
                found.append(HourReason(Reason.CAR_SOLAR))
        heat = _heat_reason(step, hour.import_price, target)
        if heat is not None:
            found.append(heat)
            if heat.reason is Reason.PREHEAT:
                preheat += 1
            else:
                cool += 1
        reasons.append(tuple(found))
    cheapest = min(hours, key=lambda h: h.import_price, default=None)
    dearest_hour = max(hours, key=lambda h: h.import_price, default=None)
    return Explanation(
        hours=tuple(reasons),
        starts=tuple(h.start for h in hours),
        overview=Overview(
            cost=plan.cost,
            saving=plan.saving,
            cheapest=cheapest.start if cheapest else None,
            cheapest_price=cheapest.import_price if cheapest else None,
            dearest=dearest_hour.start if dearest_hour else None,
            dearest_price=dearest_hour.import_price if dearest_hour else None,
            grid_charge_kwh=grid_charge_wh / 1000,
            grid_charge_price=(
                grid_charge_cost / grid_charge_wh if grid_charge_wh else None
            ),
            sold_kwh=sold_wh / 1000,
            sold_price=sold_value / sold_wh if sold_wh else None,
            car_kwh=plan.car_planned_wh / 1000,
            preheat_hours=preheat,
            cool_hours=cool,
        ),
    )


def _heat_reason(step: Any, price: float, target: float | None) -> HourReason | None:
    """Preheating or letting the house cool: by the setpoint against the
    target with a thermal model, else by the heating action."""
    if step.setpoint is not None and target is not None:
        if step.setpoint > target + SETPOINT_MARGIN_C:
            return HourReason(Reason.PREHEAT, price=price, setpoint=step.setpoint)
        if step.setpoint < target - SETPOINT_MARGIN_C:
            return HourReason(Reason.LET_COOL, price=price, setpoint=step.setpoint)
        return None
    if step.heating is HeatingAction.PREHEAT:
        return HourReason(Reason.PREHEAT, price=price, setpoint=step.setpoint)
    if step.heating in (HeatingAction.ECO, HeatingAction.OFF):
        return HourReason(Reason.LET_COOL, price=price, setpoint=step.setpoint)
    return None


# ── The AI helper's summary ──────────────────────────────────────────────


SUMMARY_SYSTEM = """You explain a home's energy plan to its owner. A \
calculation made the plan; you only explain it and never change it.

Write in the language with code "{language}". Use plain text: at most five \
short sentences, no lists, no headings, no markdown. Say what the battery, \
the car and the heat pump do in the coming hours and why, with clock times \
(HH:MM) and prices in euro cents per kWh, and what the plan saves. Use only \
the facts given; leave out what they don't mention."""


def facts(explanation: Explanation, plan: JointPlan, tz: tzinfo) -> dict[str, Any]:
    """What the AI helper explains: the overview and the hours with a
    reason, with the battery's charge level and the hour's plan."""
    hours = [
        {
            "start": _clock(step.start, tz),
            "battery": step.battery.value,
            "soc": round(step.soc_end),
            "reasons": [reason.as_dict(tz) for reason in reasons],
        }
        for step, reasons in zip(plan.hours, explanation.hours, strict=True)
        if reasons
    ]
    return {"overview": explanation.overview.as_dict(tz), "hours": hours}


def summary_request(
    plan_facts: dict[str, Any], language: str, notes: str = ""
) -> tuple[str, str]:
    """The instructions and the message for the AI helper's summary."""
    parts = []
    if notes.strip():
        parts.append(f"Notes from the home owner:\n{notes.strip()}")
    parts.append(
        "The plan (JSON, prices in EUR/kWh):\n"
        + json.dumps(plan_facts, separators=(",", ":"))
    )
    return SUMMARY_SYSTEM.format(language=language or "en"), "\n\n".join(parts)


_THINKING = re.compile(
    r"<(think|thinking|reasoning)>.*?</\1>", re.DOTALL | re.IGNORECASE
)
_MARKUP = re.compile(r"^[#>*\-\s]+|[*_`]", re.MULTILINE)


def plain_text(answer: Any, limit: int = SUMMARY_LIMIT) -> str:
    """A model's answer as plain text: thinking blocks and markdown marks
    removed, whitespace joined, cut at limit characters."""
    if isinstance(answer, dict):
        answer = next((v for v in answer.values() if isinstance(v, str)), "")
    text = _THINKING.sub("", str(answer or ""))
    text = " ".join(_MARKUP.sub("", text).split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def hour_attributes(explanation: Explanation, tz: tzinfo) -> list[list[dict[str, Any]]]:
    """Each hour's reasons for an entity attribute, in the plan's order."""
    return [[reason.as_dict(tz) for reason in reasons] for reasons in explanation.hours]


def describe(reasons: Sequence[HourReason], tz: tzinfo) -> str:
    """An hour's reasons in English, joined."""
    return "; ".join(reason.text(tz) for reason in reasons)
