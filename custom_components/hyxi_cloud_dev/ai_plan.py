"""The energy plan's building blocks: its slots, and carrying them out.

The built-in planner (joint_plan.py) plans per hour what the battery does
(charge, discharge, hold or self-consume) and what the heat pump does (off,
eco, normal or preheat). This module holds that plan's shape, the price,
solar and weather rows the planner works from, and reading the JSON an AI
helper answers with (explain.py, wishes.py).

Carrying out a slot goes through the same checks every time: battery_command
keeps the battery within soc_min/soc_max, the power limits, the grid-charge
and export choices and the grid import limit, and heating_setpoint weighs
comfort against cost: it heats to the target only when the energy is free or
cheap enough for the comfort setting, and otherwise only keeps the house at
the comfort floor.

No Home Assistant imports: ai_planner.py gathers the data and passes it in.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from enum import StrEnum
from typing import Any

from .tariff import PriceSlot, to_datetime, to_float

SLOT = timedelta(hours=1)
COMFORT_MIN = 0
COMFORT_MAX = 10
# Which end of the Comfort vs cost slider puts comfort first. Everything
# below works on the comfort level (10 = comfort first); comfort_level turns
# the slider's value into it, so flipping this flips the slider.
SLIDER_COMFORT_END = COMFORT_MIN
# Below this many watts a charge or discharge isn't worth a mode change.
MIN_COMMAND_W = 100


class Backend(StrEnum):
    """The AI helper that explains the built-in planner's plan and turns
    wishes into its settings. The plan itself always comes from the
    built-in planner (joint_plan.py)."""

    # No AI helper: the built-in planner alone, explained without a model.
    OPTIMIZER = "optimizer"
    # A Home Assistant AI Task entity (OpenAI, Google Gemini, Anthropic
    # Claude, Ollama, OpenRouter, ... configured in Home Assistant).
    AI_TASK = "ai_task"
    # Any OpenAI-compatible chat completions endpoint (llama.cpp server,
    # Ollama, LM Studio, vLLM, LocalAI, or a hosted one).
    OPENAI = "openai"


class BatteryAction(StrEnum):
    """What the plan has the battery do in a slot."""

    CHARGE = "charge"
    DISCHARGE = "discharge"
    HOLD = "hold"
    SELF_CONSUME = "self_consume"


class HeatingAction(StrEnum):
    """What the plan has the heat pump do in a slot."""

    OFF = "off"
    ECO = "eco"
    NORMAL = "normal"
    PREHEAT = "preheat"


class LoadSource(StrEnum):
    """Where a planned load's energy comes from."""

    SOLAR = "solar"
    BATTERY = "battery"
    GRID = "grid"


class PlanError(ValueError):
    """No plan can be made, or a model's answer can't be read."""


@dataclass(frozen=True)
class PlanSlot:
    """One slot of the plan."""

    start: datetime
    end: datetime
    battery: BatteryAction
    power_w: float | None = None
    heating: HeatingAction | None = None
    note: str = ""
    # Self-consume, but discharging at most this many watts, and the
    # thermostat setpoint for the hour (the built-in planner's; a model's
    # plan never sets them).
    discharge_cap_w: float | None = None
    setpoint_c: float | None = None

    def contains(self, moment: datetime) -> bool:
        """Whether moment falls in this slot."""
        return self.start <= moment < self.end

    def as_dict(self) -> dict[str, Any]:
        """The slot for an entity attribute."""
        return (
            {
                "start": self.start.isoformat(),
                "end": self.end.isoformat(),
                "battery": self.battery.value,
                "power_w": None if self.power_w is None else round(self.power_w),
                "heating": self.heating.value if self.heating else None,
                "note": self.note,
            }
            | (
                {"discharge_cap_w": round(self.discharge_cap_w)}
                if self.discharge_cap_w is not None
                else {}
            )
            | ({"setpoint": self.setpoint_c} if self.setpoint_c is not None else {})
        )


@dataclass(frozen=True)
class LoadWindow:
    """When the plan has one of the user's big loads run."""

    entity_id: str
    start: datetime
    end: datetime
    source: LoadSource | None = None

    def as_dict(self) -> dict[str, Any]:
        """The window for an entity attribute."""
        return {
            "entity_id": self.entity_id,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "source": self.source.value if self.source else None,
        }


@dataclass(frozen=True)
class Plan:
    """A checked plan."""

    created: datetime
    slots: tuple[PlanSlot, ...]
    loads: tuple[LoadWindow, ...] = ()
    summary: str = ""
    expected_cost: float | None = None

    def slot_at(self, moment: datetime) -> PlanSlot | None:
        """The slot moment falls in, if any."""
        return next((slot for slot in self.slots if slot.contains(moment)), None)

    @property
    def end(self) -> datetime:
        """When the plan's last slot ends."""
        return self.slots[-1].end


# ── Settings and data ────────────────────────────────────────────────


def comfort_level(setting: float) -> float:
    """The comfort level (0 cost first, 10 comfort first) for the Comfort vs
    cost slider's value, by which end of the slider is comfort."""
    setting = clamp_comfort(setting)
    if SLIDER_COMFORT_END == COMFORT_MIN:
        return COMFORT_MAX - setting
    return setting


def clamp_comfort(level: float) -> float:
    """The comfort setting within 0..10."""
    if not math.isfinite(level):
        return 5.0
    return min(max(level, COMFORT_MIN), COMFORT_MAX)


def hour_start(moment: datetime) -> datetime:
    """The start of moment's hour."""
    return moment.replace(minute=0, second=0, microsecond=0)


def hourly_prices(
    imports: Iterable[PriceSlot],
    exports: Iterable[PriceSlot],
    now: datetime,
    horizon: timedelta,
    tz: tzinfo | None = None,
) -> list[dict[str, Any]]:
    """The import and feed-in prices per hour from the current hour on, as
    each hour's average, for the request; starts in tz when given, the
    time zone the request's other times are in."""
    start = hour_start(now)
    end = start + horizon

    def averages(slots: Iterable[PriceSlot]) -> dict[datetime, float]:
        sums: dict[datetime, list[float]] = {}
        for slot in slots:
            if slot.end <= start or slot.start >= end:
                continue
            sums.setdefault(hour_start(slot.start), []).append(slot.price)
        return {hour: sum(p) / len(p) for hour, p in sums.items()}

    imp = averages(imports)
    exp = averages(exports)
    return [
        {
            "start": (hour.astimezone(tz) if tz else hour).isoformat(),
            "import": round(imp[hour], 4),
            "export": round(exp[hour], 4) if hour in exp else None,
        }
        for hour in sorted(imp)
    ]


_FORECAST_START_KEYS = ("period_start", "start", "datetime", "time", "from")
_FORECAST_VALUE_KEYS = (
    ("pv_estimate", 1000.0),  # Solcast, kW
    ("watts", 1.0),
    ("power", 1.0),
    ("value", 1.0),
)


def parse_solar_forecast(
    attributes: Mapping[str, Any], tz: tzinfo, now: datetime, horizon: timedelta
) -> list[dict[str, Any]]:
    """Expected solar power per hour (W) from a forecast entity's attributes.

    Reads lists of entries with a start and a power (Solcast's detailedHourly
    and detailedForecast, kW) and mappings of start time to watts
    (Forecast.Solar's watts). Hours are averaged; nothing found gives [].
    """
    start = hour_start(now)
    end = start + horizon
    values: dict[datetime, list[float]] = {}

    def add(moment: Any, watts: float | None) -> None:
        when = to_datetime(moment, tz)
        if when is None or watts is None or not start <= when < end:
            return
        values.setdefault(hour_start(when), []).append(watts)

    for value in attributes.values():
        if isinstance(value, Mapping):
            for moment, watts in value.items():
                add(moment, to_float(watts))
        elif isinstance(value, list | tuple):
            for item in value:
                if not isinstance(item, Mapping):
                    continue
                moment = next(
                    (item[k] for k in _FORECAST_START_KEYS if k in item), None
                )
                for key, scale in _FORECAST_VALUE_KEYS:
                    number = to_float(item.get(key))
                    if number is not None:
                        add(moment, number * scale)
                        break
    return [
        {"start": hour.isoformat(), "solar_w": round(sum(v) / len(v))}
        for hour, v in sorted(values.items())
    ]


def hourly_temperatures(
    forecast: Iterable[Any], tz: tzinfo, now: datetime, horizon: timedelta
) -> list[dict[str, Any]]:
    """Outdoor temperature per hour from a weather entity's hourly forecast."""
    start = hour_start(now)
    end = start + horizon
    hours: list[dict[str, Any]] = []
    for item in forecast:
        if not isinstance(item, Mapping):
            continue
        when = to_datetime(item.get("datetime"), tz)
        temperature = to_float(item.get("temperature"))
        if when is None or temperature is None or not start <= when < end:
            continue
        hours.append({"start": hour_start(when).isoformat(), "temp_c": temperature})
    return hours


# ── Answer ───────────────────────────────────────────────────────────────

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)
# Reasoning models (DeepSeek R1, Qwen3, ...) put their thinking, braces
# included, before the answer.
_THINKING = re.compile(
    r"<(think|thinking|reasoning)>.*?</\1>", re.DOTALL | re.IGNORECASE
)


def extract_json(answer: Any) -> dict[str, Any]:
    """The JSON object in a model's answer: a mapping as is, or the object in
    a text, inside a code fence or between its outer braces, after any
    thinking block."""
    if isinstance(answer, Mapping):
        return dict(answer)
    if not isinstance(answer, str):
        raise PlanError("answer is not text")
    text = _THINKING.sub("", answer).strip()
    if fenced := _FENCE.search(text):
        text = fenced.group(1).strip()
    first, last = text.find("{"), text.rfind("}")
    if first < 0 or last < first:
        raise PlanError("no JSON object in the answer")
    try:
        value = json.loads(text[first : last + 1])
    except json.JSONDecodeError as err:
        raise PlanError("the answer's JSON doesn't parse") from err
    # Sliced between braces, a value that parses is an object.
    return dict(value)


# ── Carrying out a slot ──────────────────────────────────────────────────


@dataclass(frozen=True)
class SiteNow:
    """The live values and the user's limits that a battery command is
    checked against."""

    soc: float
    soc_min: float
    soc_max: float
    max_charge_w: float
    max_discharge_w: float
    solar_w: float
    home_load_w: float
    grid_charge_allowed: bool
    export_allowed: bool
    # The most the site may import while charging the battery; None for no
    # limit beyond the charge power.
    import_limit_w: float | None = None


@dataclass(frozen=True)
class BatteryCommand:
    """The Energy Manager mode, power and why, for a plan slot."""

    mode: str
    power_w: int | None
    decision: str


def battery_command(slot: PlanSlot, site: SiteNow) -> BatteryCommand:
    """The safe command for the slot's battery action right now."""
    action = slot.battery
    if action is BatteryAction.HOLD:
        return BatteryCommand("idle", None, "ai_plan_hold")
    if action is BatteryAction.CHARGE:
        return _charge_command(slot, site)
    if action is BatteryAction.DISCHARGE:
        if not site.export_allowed:
            return BatteryCommand("self_consume", None, "ai_plan_export_not_allowed")
        if site.soc <= site.soc_min:
            return BatteryCommand("idle", None, "ai_plan_discharge_at_soc_min")
        power = min(slot.power_w or site.max_discharge_w, site.max_discharge_w)
        if power < MIN_COMMAND_W:
            return BatteryCommand("self_consume", None, "ai_plan_self_consume")
        return BatteryCommand("discharge", int(power), "ai_plan_discharge")
    cap = slot.discharge_cap_w
    if cap is not None and site.soc > site.soc_min:
        # A capped discharge: the battery covers only part of the house's
        # use, so a big load doesn't drain it. Never more than the use, so
        # it never exports.
        use = site.home_load_w - site.solar_w
        if use > cap + MIN_COMMAND_W:
            power = min(cap, site.max_discharge_w)
            if power < MIN_COMMAND_W:
                return BatteryCommand("idle", None, "ai_plan_hold")
            return BatteryCommand("discharge", int(power), "ai_plan_partial_discharge")
    return BatteryCommand("self_consume", None, "ai_plan_self_consume")


def _charge_command(slot: PlanSlot, site: SiteNow) -> BatteryCommand:
    if site.soc >= site.soc_max:
        return BatteryCommand("self_consume", None, "ai_plan_battery_full")
    surplus = max(site.solar_w - site.home_load_w, 0.0)
    wanted = min(slot.power_w or site.max_charge_w, site.max_charge_w)
    if site.grid_charge_allowed:
        power = wanted
        if site.import_limit_w is not None:
            power = min(power, site.import_limit_w - site.home_load_w + site.solar_w)
        decision = "ai_plan_grid_charge" if power > surplus else "ai_plan_charge"
    else:
        power = min(wanted, surplus)
        decision = "ai_plan_charge"
    if power < MIN_COMMAND_W:
        return BatteryCommand("self_consume", None, "ai_plan_no_charge_power")
    return BatteryCommand("charge", int(power), decision)


def comfort_floor(target: float, minimum: float, comfort: float) -> float:
    """How far the house may cool in hours not worth heating in: at comfort
    10 not below the target, at 0 down to the minimum, linear in between."""
    comfort = clamp_comfort(comfort)
    minimum = min(minimum, target)
    return target - (target - minimum) * (COMFORT_MAX - comfort) / COMFORT_MAX


def max_heating_price(prices: Iterable[float], comfort: float) -> float | None:
    """The highest import price still worth heating to the target at.

    The comfort setting picks the share of the coming hours, cheapest first:
    at 10 every hour (None, no limit), at 0 none (0.0: only free energy), at
    5 the cheapest half. Without prices there's nothing to rank, so no limit
    above 0.
    """
    comfort = clamp_comfort(comfort)
    if comfort >= COMFORT_MAX:
        return None
    if comfort <= COMFORT_MIN:
        return 0.0
    ranked = sorted(prices)
    if not ranked:
        return None
    count = max(math.ceil(len(ranked) * comfort / COMFORT_MAX), 1)
    return ranked[count - 1]


def heating_affordable(
    price: float | None, max_price: float | None, free: bool
) -> bool:
    """Whether now is worth heating to the target in: the energy is free
    (solar surplus, price at or below zero), or the price is within the
    comfort setting's limit."""
    if free or max_price is None:
        return True
    return price is not None and price <= max_price


@dataclass(frozen=True)
class HeatingSettings:
    """The user's heating settings a setpoint is worked out from."""

    target: float
    minimum: float
    comfort: float
    preheat_offset: float

    @property
    def floor(self) -> float:
        """The comfort floor (comfort_floor)."""
        return comfort_floor(self.target, self.minimum, self.comfort)


def heating_setpoint(
    action: HeatingAction, settings: HeatingSettings, affordable: bool = True
) -> float:
    """The thermostat setpoint for a heating action.

    In an hour worth heating in (heating_affordable) the action's setpoint,
    never below the comfort floor; in any other hour the comfort floor, so
    the heat pump only keeps the house from cooling further.
    """
    floor = settings.floor
    if not affordable:
        return round(floor, 1)
    target, offset = settings.target, settings.preheat_offset
    raw = {
        HeatingAction.PREHEAT: target + offset,
        HeatingAction.NORMAL: target,
        HeatingAction.ECO: target - offset,
        HeatingAction.OFF: min(settings.minimum, target),
    }[action]
    return round(max(raw, floor), 1)
