"""The built-in energy planner: one plan for the battery, the EV charger and
the heat pump together.

Instead of deciding each device on its own, the planner looks at the coming
hours as a whole: the import and feed-in prices, the solar forecast, the
house's own use, the battery's room, power, losses and wear, the energy the
car still needs before it has to be ready, and what the heat pump uses to
keep the house at its target or at the comfort floor.

How it searches:

1. The battery is planned by dynamic programming over its stored energy:
   for every hour and every charge level, the cheapest way on to the end of
   the plan, counting import, feed-in, the losses of charging and
   discharging, wear on every kWh discharged, the user's grid-charge and
   export choices and the site's import limit. Energy left at the end is
   worth what it will displace later.
2. From that plan comes the marginal price of every hour: what one more kWh
   of use would cost there, by the cheapest way to supply it (the grid, the
   battery's stored energy, or solar that would otherwise be sold).
3. The car's charge goes into the hours before its ready time where it is
   cheapest: solar the battery plan would still sell, then the lowest
   import prices, within the import limit beside the heat pump. The battery
   is then planned again with the car in it, and the heat pump heats to the
   target in the hours the comfort setting allows by marginal price (always
   in free hours, preheating there).
4. Steps 1-3 repeat with the new loads until they settle, so the battery,
   the car and the heat pump end up on hours that suit them together.

The result is an ai_plan.Plan (battery and heating action per hour, the
car's charging hours as load windows), carried out with the same safety
checks as an AI plan, plus the figures per hour for the dashboard card.

No Home Assistant imports: ai_planner.py gathers the inputs and passes them in.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import ai_plan
from .ai_plan import (
    BatteryAction,
    HeatingAction,
    LoadSource,
    LoadWindow,
    Plan,
    PlanSlot,
)

# Stored-energy steps between soc_min and soc_max the battery is planned in.
BATTERY_STEPS = 40
# EUR per kWh imported above the site's import limit: a penalty, not a
# price, so the plan stays under the limit wherever it can.
OVER_LIMIT_PENALTY = 5.0
# Rounds of planning the loads against the battery.
ROUNDS = 4
# Below this many watts a battery flow counts as none.
IDLE_W = 50.0
# Discharging at least this share of the house's net use counts as covering
# it (self-consume); less is a capped discharge.
COVER_SHARE = 0.9


@dataclass(frozen=True)
class Hour:
    """One hour of the plan (the first can be part of an hour).

    Energies are Wh over the hour; heat_floor_wh is what the heat pump uses
    to keep the house at the comfort floor, heat_target_wh at the target and
    heat_preheat_wh at the target plus the preheat offset.
    """

    start: datetime
    end: datetime
    import_price: float
    export_price: float
    solar_wh: float = 0.0
    base_wh: float = 0.0
    heat_floor_wh: float = 0.0
    heat_target_wh: float = 0.0
    heat_preheat_wh: float = 0.0

    @property
    def hours(self) -> float:
        """The hour's length in hours."""
        return (self.end - self.start).total_seconds() / 3600


@dataclass(frozen=True)
class BatterySpec:
    """The battery as the planner sees it."""

    capacity_wh: float
    soc: float
    soc_min: float
    soc_max: float
    max_charge_w: float
    max_discharge_w: float
    # Round-trip efficiency, 0..1; charging and discharging each lose its
    # square root.
    efficiency: float = 0.85
    # EUR per kWh discharged.
    wear_cost: float = 0.0
    grid_charge: bool = False
    export: bool = False


@dataclass(frozen=True)
class CarSpec:
    """The car's charge the planner places.

    need_wh is what the charger still has to take from the grid or solar
    (the car's need with the charging losses); it gets it in the hours
    before ready_index (an index into the plan's hours; all hours when it
    is past the end).
    """

    entity_id: str
    need_wh: float
    top_w: float
    min_w: float
    ready_index: int


@dataclass(frozen=True)
class ThermalSpec:
    """The house as a heat battery: its temperature now, the comfort band
    and a first-order model of it.

    The house loses loss_base_w + loss_w_per_c x (indoor - outdoor) W of
    heat and stores capacity_wh_per_c Wh per degree. The heat pump gives up
    to max_heat_w W of heat for heat / cop W of electricity. outdoor and
    cop hold a value per hour of the plan. The temperature may move between
    floor and top (the target plus the preheat offset); hours below the
    target cost comfort, the more the higher the comfort level.
    """

    indoor: float
    target: float
    floor: float
    top: float
    loss_base_w: float
    loss_w_per_c: float
    capacity_wh_per_c: float
    max_heat_w: float
    outdoor: tuple[float, ...]
    cop: tuple[float, ...]

    def loss_w(self, indoor: float, index: int) -> float:
        """The heat the house loses at an indoor temperature in an hour."""
        return max(
            self.loss_base_w + self.loss_w_per_c * (indoor - self.outdoor[index]), 0.0
        )


@dataclass(frozen=True)
class HeatSpec:
    """The heat pump's comfort setting: the internal comfort level (10 =
    comfort first), whether preheating is possible, and the house's thermal
    model when there is one (the house as a heat battery)."""

    comfort: float
    preheat: bool = True
    thermal: ThermalSpec | None = None


@dataclass(frozen=True)
class PlanInputs:
    """Everything a plan is made from."""

    hours: tuple[Hour, ...]
    battery: BatterySpec
    car: CarSpec | None = None
    heat: HeatSpec | None = None
    # The most the site may import, W; None for no limit.
    import_limit_w: float | None = None


@dataclass(frozen=True)
class HourPlan:
    """What the plan does in one hour, and the figures behind it."""

    start: datetime
    end: datetime
    battery: BatteryAction
    # Battery power on the house side: positive charging, negative
    # discharging.
    battery_w: float
    soc_end: float
    grid_wh: float
    car_wh: float
    heating: HeatingAction | None
    heat_wh: float
    marginal_price: float
    cost: float
    # The thermostat setpoint and the indoor temperature the house reaches
    # by the end of the hour, with a thermal model.
    setpoint: float | None = None
    indoor: float | None = None
    # The house's own use and the solar forecast the hour was planned with.
    house_wh: float = 0.0
    solar_wh: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        """The hour for an entity attribute."""
        return {
            "start": self.start.isoformat(),
            "battery": self.battery.value,
            "battery_w": round(self.battery_w),
            "soc": round(self.soc_end, 1),
            "grid_kwh": round(self.grid_wh / 1000, 2),
            "car_kwh": round(self.car_wh / 1000, 2),
            "heating": self.heating.value if self.heating else None,
            "heat_kwh": round(self.heat_wh / 1000, 2),
            "marginal_price": round(self.marginal_price, 4),
            "cost": round(self.cost, 3),
            "setpoint": self.setpoint,
            "indoor": None if self.indoor is None else round(self.indoor, 1),
            "house_kwh": round(self.house_wh / 1000, 2),
            "solar_kwh": round(self.solar_wh / 1000, 2),
        }


@dataclass(frozen=True)
class JointPlan:
    """A plan for every device together, with its cost and the cost of the
    same hours without steering."""

    hours: tuple[HourPlan, ...]
    cost: float
    unmanaged_cost: float
    car_planned_wh: float = 0.0
    car_short_wh: float = 0.0
    loads: tuple[LoadWindow, ...] = field(default_factory=tuple)

    @property
    def saving(self) -> float:
        """What the plan saves against no steering."""
        return self.unmanaged_cost - self.cost

    def summary(self) -> str:
        """One or two sentences on the plan."""
        charge = sum(1 for h in self.hours if h.battery is BatteryAction.CHARGE)
        sell = sum(1 for h in self.hours if h.battery is BatteryAction.DISCHARGE)
        car = sum(1 for h in self.hours if h.car_wh > 0)
        parts = [
            f"Expected cost {self.cost:.2f} EUR, "
            f"{self.saving:.2f} EUR less than without steering."
        ]
        details = []
        if charge:
            details.append(f"battery charges in {charge} h")
        if sell:
            details.append(f"sells in {sell} h")
        if car:
            details.append(f"car charges in {car} h")
        if details:
            parts.append(", ".join(details).capitalize() + ".")
        return " ".join(parts)

    def as_plan(self, created: datetime) -> Plan:
        """The plan as an ai_plan.Plan, for the engine and the sensors."""
        slots = tuple(
            PlanSlot(
                start=h.start,
                end=h.end,
                battery=h.battery,
                power_w=(
                    round(abs(h.battery_w))
                    if abs(h.battery_w) >= IDLE_W
                    and h.battery is not BatteryAction.SELF_CONSUME
                    else None
                ),
                heating=h.heating,
                setpoint_c=h.setpoint,
                discharge_cap_w=(
                    round(-h.battery_w)
                    if h.battery is BatteryAction.SELF_CONSUME and h.battery_w < 0
                    else None
                ),
                note=f"marginal {h.marginal_price:.3f} EUR/kWh",
            )
            for h in self.hours
        )
        return Plan(
            created=created,
            slots=slots,
            loads=self.loads,
            summary=self.summary(),
            expected_cost=round(self.cost, 2),
        )


# ── The battery ──────────────────────────────────────────────────────────


@dataclass
class _Grid:
    """The battery's stored-energy levels and the per-step factors."""

    low_wh: float
    step_wh: float
    levels: int
    start: int
    eta: float
    spec: BatterySpec

    @classmethod
    def of(cls, spec: BatterySpec) -> _Grid:
        low = spec.capacity_wh * min(spec.soc_min, spec.soc_max) / 100
        high = spec.capacity_wh * spec.soc_max / 100
        step = max((high - low) / BATTERY_STEPS, 1e-6)
        levels = BATTERY_STEPS + 1 if high > low else 1
        now = spec.capacity_wh * spec.soc / 100
        start = min(max(round((now - low) / step), 0), levels - 1)
        return cls(
            low, step, levels, start, math.sqrt(max(spec.efficiency, 0.01)), spec
        )

    def soc(self, level: int) -> float:
        return (self.low_wh + level * self.step_wh) / self.spec.capacity_wh * 100

    def ac_wh(self, delta: int) -> float:
        """Energy on the house side for a change of delta levels: drawn
        when charging (positive), delivered when discharging (negative)."""
        stored = delta * self.step_wh
        return stored / self.eta if stored > 0 else stored * self.eta


@dataclass(frozen=True)
class _Step:
    """One hour of the battery's path: its level after the hour, its flow
    and the grid's."""

    level: int
    battery_wh: float
    grid_wh: float
    cost: float


def _hour_cost(
    hour: Hour, grid_wh: float, battery_wh: float, wear: float, limit_w: float | None
) -> float:
    cost = (
        grid_wh * hour.import_price if grid_wh > 0 else grid_wh * hour.export_price
    ) / 1000
    if limit_w is not None:
        over = grid_wh - limit_w * hour.hours
        if over > 0:
            cost += over / 1000 * OVER_LIMIT_PENALTY
    if battery_wh < 0:
        cost += -battery_wh / 1000 * wear
    return cost


def _moves(grid: _Grid, hour: Hour, net_wh: float, level: int) -> range:
    """The levels the battery can reach from level in this hour."""
    spec = grid.spec
    up = int(spec.max_charge_w * hour.hours * grid.eta // grid.step_wh)
    down = int(spec.max_discharge_w * hour.hours / grid.eta // grid.step_wh)
    if not spec.grid_charge:
        # Only the surplus may charge it.
        up = min(up, int(max(-net_wh, 0.0) * grid.eta // grid.step_wh))
    if not spec.export:
        # It may not discharge more than the house uses.
        down = min(down, int(max(net_wh, 0.0) / grid.eta // grid.step_wh))
    return range(max(level - down, 0), min(level + up, grid.levels - 1) + 1)


def _plan_battery(
    inputs: PlanInputs, loads: Sequence[float], end_value: float
) -> tuple[list[list[float]], list[_Step]]:
    """The cheapest battery path for the hours' loads (Wh): the cost to go
    from every level of every hour, and the path from the battery's level
    now."""
    grid = _Grid.of(inputs.battery)
    hours = inputs.hours
    wear = inputs.battery.wear_cost
    size = len(hours)
    value: list[list[float]] = [[0.0] * grid.levels for _ in range(size + 1)]
    value[size] = [
        -level * grid.step_wh / 1000 * end_value for level in range(grid.levels)
    ]
    choice: list[list[int]] = [[0] * grid.levels for _ in range(size)]
    for index in range(size - 1, -1, -1):
        hour = hours[index]
        net = loads[index] - hour.solar_wh
        after = value[index + 1]
        row = value[index]
        for level in range(grid.levels):
            best = math.inf
            best_next = level
            for nxt in _moves(grid, hour, net, level):
                battery_wh = grid.ac_wh(nxt - level)
                total = (
                    _hour_cost(
                        hour, net + battery_wh, battery_wh, wear, inputs.import_limit_w
                    )
                    + after[nxt]
                )
                if total < best:
                    best, best_next = total, nxt
            row[level] = best
            choice[index][level] = best_next
    path: list[_Step] = []
    level = grid.start
    for index, hour in enumerate(hours):
        nxt = choice[index][level]
        battery_wh = grid.ac_wh(nxt - level)
        net = loads[index] - hour.solar_wh
        path.append(
            _Step(
                nxt,
                battery_wh,
                net + battery_wh,
                _hour_cost(
                    hour, net + battery_wh, battery_wh, wear, inputs.import_limit_w
                ),
            )
        )
        level = nxt
    return value, path


def _marginal_prices(
    inputs: PlanInputs, value: list[list[float]], path: list[_Step]
) -> list[float]:
    """What one more kWh of use would cost in each hour of the path (EUR/kWh):
    the grid's price at the margin, or the stored energy's worth (with the
    losses and wear) when the battery could supply it."""
    grid = _Grid.of(inputs.battery)
    spec = inputs.battery
    prices: list[float] = []
    for index, (hour, step) in enumerate(zip(inputs.hours, path, strict=True)):
        if step.grid_wh < 0:
            options = [hour.export_price]
        else:
            options = [hour.import_price]
            if (
                inputs.import_limit_w is not None
                and step.grid_wh >= inputs.import_limit_w * hour.hours
            ):
                options = [hour.import_price + OVER_LIMIT_PENALTY]
        after = value[index + 1]
        if step.level > 0:
            # One step less in the battery after this hour.
            worth = (after[step.level - 1] - after[step.level]) / grid.step_wh * 1000
            discharge_room = spec.max_discharge_w * hour.hours + min(step.battery_wh, 0)
            if step.battery_wh > 0:
                options.append(worth * grid.eta)
            elif discharge_room > 0:
                options.append(worth / grid.eta + spec.wear_cost)
        prices.append(min(options))
    return prices


def end_value(inputs: PlanInputs) -> float:
    """What a kWh left in the battery at the end is worth: the average import
    price it will displace, after the discharge losses and wear, and never
    less than the average feed-in price."""
    hours = inputs.hours
    if not hours:
        return 0.0
    eta = math.sqrt(max(inputs.battery.efficiency, 0.01))
    imports = sum(h.import_price for h in hours) / len(hours)
    exports = sum(h.export_price for h in hours) / len(hours)
    return max(imports * eta - inputs.battery.wear_cost, exports, 0.0)


# ── The loads ────────────────────────────────────────────────────────────


def _car_hours(
    inputs: PlanInputs, path: list[_Step], other_wh: Sequence[float]
) -> tuple[list[float], float]:
    """The car's charge per hour and what didn't fit.

    The charger never draws on the battery by itself, so an hour's charge
    costs the feed-in price for the solar the battery plan still sells in
    it and the import price for the rest. The hours before the car's ready
    time are filled cheapest first at the charger's top power, within the
    import limit beside the house's other use (other_wh).
    """
    car = inputs.car
    energy = [0.0] * len(inputs.hours)
    if car is None or car.need_wh <= 0:
        return energy, 0.0
    ready = min(max(car.ready_index, 0), len(inputs.hours)) or len(inputs.hours)
    tops: list[float] = []
    for index, hour in enumerate(inputs.hours):
        top_w = car.top_w
        if inputs.import_limit_w is not None:
            room = (
                inputs.import_limit_w + (hour.solar_wh - other_wh[index]) / hour.hours
            )
            top_w = min(top_w, room)
        tops.append(top_w if top_w >= max(car.min_w, 1.0) else 0.0)

    def price(index: int) -> float:
        hour = inputs.hours[index]
        wh = tops[index] * hour.hours
        sold = min(max(-path[index].grid_wh, 0.0), wh)
        return (sold * hour.export_price + (wh - sold) * hour.import_price) / wh

    order = sorted(
        (i for i in range(ready) if tops[i] > 0), key=lambda i: (price(i), i)
    )
    left = car.need_wh
    for index in order:
        if left <= 0:
            break
        hours = inputs.hours[index].hours
        wh = min(tops[index] * hours, max(left, car.min_w * hours))
        energy[index] = wh
        left -= wh
    return energy, max(left, 0.0)


@dataclass(frozen=True)
class _HeatPlan:
    """The heat pump's use (Wh), action, setpoint and the indoor
    temperature at the end of each hour."""

    energy: list[float]
    actions: list[HeatingAction | None]
    setpoints: list[float | None]
    indoor: list[float | None]


# Degrees per step of the indoor temperature the house is planned in.
THERMAL_STEP_C = 0.25
# How much an hour a degree below the target weighs against the energy to
# keep that degree, per step of the comfort setting's level / (10.5 - level).
COMFORT_WEIGHT = 3.0
# A setpoint this close to the target counts as the target.
SETPOINT_TOLERANCE_C = 0.05


def _heat_hours(
    inputs: PlanInputs, prices: Sequence[float], path: list[_Step]
) -> _HeatPlan:
    """The heat pump's plan: with a thermal model the house as a heat
    battery (_thermal_plan); without one, per hour at the target in free
    hours (solar being sold, or a marginal price of zero or less),
    preheating there, and in the hours the comfort setting allows by
    marginal price, at the comfort floor in the others."""
    hours = inputs.hours
    heat = inputs.heat
    none: list[float | None] = [None] * len(hours)
    if heat is None:
        return _HeatPlan(
            [h.heat_floor_wh for h in hours], [None] * len(hours), none, none
        )
    if heat.thermal is not None:
        return _thermal_plan(inputs, heat, heat.thermal, prices)
    limit = ai_plan.max_heating_price(prices, heat.comfort)
    energy: list[float] = []
    actions: list[HeatingAction | None] = []
    for hour, price, step in zip(hours, prices, path, strict=True):
        free = price <= 0 or step.grid_wh < 0
        if free and heat.preheat and heat.comfort > ai_plan.COMFORT_MIN:
            energy.append(max(hour.heat_preheat_wh, hour.heat_target_wh))
            actions.append(HeatingAction.PREHEAT)
        elif ai_plan.heating_affordable(price, limit, free):
            energy.append(hour.heat_target_wh)
            actions.append(HeatingAction.NORMAL)
        else:
            energy.append(hour.heat_floor_wh)
            actions.append(HeatingAction.ECO)
    return _HeatPlan(energy, actions, none, none)


def comfort_penalty(
    heat: HeatSpec, thermal: ThermalSpec, prices: Sequence[float]
) -> float:
    """What an hour one degree below the target costs in comfort, EUR: from
    nothing at comfort level 0 to many times the energy it would take to
    keep that degree at 10, about three times that energy at 5 (so with
    steady prices the house stays at the target)."""
    level = ai_plan.clamp_comfort(heat.comfort)
    price = max(sum(prices) / len(prices), 0.01)
    cop = sum(thermal.cop) / len(thermal.cop)
    energy_kwh = thermal.loss_w_per_c / max(cop, 0.1) / 1000
    weight = COMFORT_WEIGHT * level / (ai_plan.COMFORT_MAX + 0.5 - level)
    return weight * price * energy_kwh


def _thermal_plan(
    inputs: PlanInputs, heat: HeatSpec, thermal: ThermalSpec, prices: Sequence[float]
) -> _HeatPlan:
    """The house as a heat battery: the cheapest indoor temperature path
    between the comfort floor and the top of the band, by dynamic
    programming over the temperature, weighing the heat pump's electricity
    at each hour's marginal price and its COP against the comfort penalty
    for hours below the target. Heat put in early when it is cheap or free
    is stored in the house and spends itself in the dear hours."""
    hours = inputs.hours
    low = min(thermal.floor, thermal.indoor)
    high = max(thermal.top if heat.preheat else thermal.target, thermal.indoor)
    levels = max(round((high - low) / THERMAL_STEP_C), 0) + 1
    temps = [low + i * THERMAL_STEP_C for i in range(levels)]
    start = min(range(levels), key=lambda i: abs(temps[i] - thermal.indoor))
    floor_level = min(range(levels), key=lambda i: abs(temps[i] - thermal.floor))
    penalty = comfort_penalty(heat, thermal, prices)
    average_cop = sum(thermal.cop) / len(thermal.cop)
    worth = max(sum(prices) / len(prices), 0.0) / max(average_cop, 0.1) / 1000
    size = len(hours)
    value = [[-(t - thermal.target) * thermal.capacity_wh_per_c * worth for t in temps]]
    choice: list[list[tuple[int, float]]] = []
    for index in range(size - 1, -1, -1):
        hour = hours[index]
        after = value[0]
        row: list[float] = []
        picks: list[tuple[int, float]] = []
        for level, temp in enumerate(temps):
            best, pick = math.inf, (level, 0.0)
            for nxt, end in enumerate(temps):
                if nxt < floor_level and nxt < level:
                    # Below the floor only by staying where it already is.
                    continue
                stored = (end - temp) * thermal.capacity_wh_per_c
                lost = thermal.loss_w(temp / 2 + end / 2, index) * hour.hours
                heat_wh = stored + lost
                if heat_wh < -THERMAL_STEP_C / 2 * thermal.capacity_wh_per_c:
                    continue  # it can't cool faster than it loses heat
                heat_wh = max(heat_wh, 0.0)
                if heat_wh > thermal.max_heat_w * hour.hours:
                    continue
                electric = heat_wh / max(thermal.cop[index], 0.1)
                below = max(thermal.target - end, 0.0) * hour.hours
                total = electric / 1000 * prices[index] + below * penalty + after[nxt]
                if total < best:
                    best, pick = total, (nxt, electric)
            if best == math.inf:
                # Too cold to hold even at full power: heat flat out.
                electric = (
                    thermal.max_heat_w * hour.hours / max(thermal.cop[index], 0.1)
                )
                best, pick = (
                    electric / 1000 * prices[index] + after[level],
                    (level, electric),
                )
            row.append(best)
            picks.append(pick)
        value.insert(0, row)
        choice.insert(0, picks)
    energy: list[float] = []
    actions: list[HeatingAction | None] = []
    setpoints: list[float | None] = []
    indoor: list[float | None] = []
    level = start
    for index in range(size):
        nxt, electric = choice[index][level]
        end = temps[nxt]
        energy.append(electric)
        setpoints.append(round(end * 2) / 2)
        indoor.append(end)
        if end < temps[level] - SETPOINT_TOLERANCE_C:
            # Spending stored heat: the house cools with the heat pump
            # resting (but for what the temperature steps round off).
            actions.append(HeatingAction.OFF)
        elif end > thermal.target + SETPOINT_TOLERANCE_C:
            actions.append(HeatingAction.PREHEAT)
        elif end >= thermal.target - SETPOINT_TOLERANCE_C:
            actions.append(HeatingAction.NORMAL)
        else:
            actions.append(HeatingAction.ECO)
        level = nxt
    return _HeatPlan(energy, actions, setpoints, indoor)


# ── The plan ─────────────────────────────────────────────────────────────


def _battery_action(
    step: _Step, net_wh: float, full: bool, step_wh: float, hours: float
) -> BatteryAction:
    """The action that makes the inverter follow the battery's planned flow.

    The plan moves the battery in whole steps (step_wh on the house side),
    so a charge within a step of the solar surplus is the inverter storing
    the surplus by itself.
    """
    flow = step.battery_wh
    idle_wh = IDLE_W * hours
    if flow > idle_wh:
        surplus = max(-net_wh, 0.0)
        if flow > surplus + idle_wh:
            return BatteryAction.CHARGE
        return (
            BatteryAction.SELF_CONSUME
            if flow >= surplus - step_wh
            else BatteryAction.CHARGE
        )
    if flow < -idle_wh:
        if -flow > max(net_wh, 0.0) + idle_wh:
            return BatteryAction.DISCHARGE
        return BatteryAction.SELF_CONSUME
    if net_wh <= 0 and full:
        return BatteryAction.SELF_CONSUME
    return BatteryAction.HOLD


def _battery_power(
    action: BatteryAction, step: _Step, net_wh: float, hours: float
) -> float:
    """The battery power for the slot: the planned flow, except a
    self-consume that stores the surplus or covers the house's use, which
    follows them (0)."""
    if action is BatteryAction.SELF_CONSUME and (
        step.battery_wh >= 0 or -step.battery_wh >= max(net_wh, 0.0) * COVER_SHARE
    ):
        return 0.0
    if action is BatteryAction.HOLD:
        return 0.0
    return step.battery_wh / hours


def unmanaged_cost(inputs: PlanInputs) -> float:
    """The cost of the same hours without steering: the car charging at its
    top power from now until it has what it needs, the heat pump at the
    target every hour, and the battery covering the house and storing
    surplus solar by itself."""
    spec = inputs.battery
    grid = _Grid.of(spec)
    stored = grid.start * grid.step_wh
    top = (grid.levels - 1) * grid.step_wh
    left = inputs.car.need_wh if inputs.car else 0.0
    cost = 0.0
    for hour in inputs.hours:
        car = 0.0
        if inputs.car and left > 0:
            car = min(inputs.car.top_w * hour.hours, left)
            left -= car
        heat = hour.heat_target_wh if inputs.heat else hour.heat_floor_wh
        net = hour.base_wh + heat + car - hour.solar_wh
        if net < 0:
            charge = min(
                -net, spec.max_charge_w * hour.hours, (top - stored) / grid.eta
            )
            stored += charge * grid.eta
            battery = charge
        else:
            discharge = min(net, spec.max_discharge_w * hour.hours, stored * grid.eta)
            stored -= discharge / grid.eta
            battery = -discharge
        cost += _hour_cost(hour, net + battery, battery, spec.wear_cost, None)
    return cost - stored / 1000 * end_value(inputs)


def solve(inputs: PlanInputs) -> JointPlan:
    """The cheapest plan found for the battery, the car and the heat pump
    together (see the module's description)."""
    hours = inputs.hours
    if not hours:
        return JointPlan((), 0.0, 0.0)
    worth = end_value(inputs)
    base = [h.base_wh for h in hours]
    none: list[float | None] = [None] * len(hours)
    heating = _HeatPlan(
        [h.heat_floor_wh for h in hours], [None] * len(hours), none, none
    )
    heat = heating.energy
    car = [0.0] * len(hours)
    for _ in range(ROUNDS):
        _, path = _plan_battery(inputs, _sum(base, heat), worth)
        new_car, _short = _car_hours(inputs, path, _sum(base, heat))
        value, path = _plan_battery(inputs, _sum(base, heat, new_car), worth)
        heating = _heat_hours(inputs, _marginal_prices(inputs, value, path), path)
        settled = new_car == car and heating.energy == heat
        car, heat = new_car, heating.energy
        if settled:
            break
    value, path = _plan_battery(inputs, _sum(base, heat, car), worth)
    return _result(inputs, value, path, car, heating)


def _sum(*rows: Sequence[float]) -> list[float]:
    return [sum(values) for values in zip(*rows, strict=True)]


def _result(
    inputs: PlanInputs,
    value: list[list[float]],
    path: list[_Step],
    car: list[float],
    heating: _HeatPlan,
) -> JointPlan:
    grid = _Grid.of(inputs.battery)
    prices = _marginal_prices(inputs, value, path)
    rows: list[HourPlan] = []
    windows: list[LoadWindow] = []
    for index, (hour, step) in enumerate(zip(inputs.hours, path, strict=True)):
        net = hour.base_wh + car[index] + heating.energy[index] - hour.solar_wh
        action = _battery_action(
            step, net, step.level >= grid.levels - 1, grid.ac_wh(1), hour.hours
        )
        rows.append(
            HourPlan(
                start=hour.start,
                end=hour.end,
                battery=action,
                battery_w=_battery_power(action, step, net, hour.hours),
                soc_end=grid.soc(step.level),
                grid_wh=step.grid_wh,
                car_wh=car[index],
                heating=heating.actions[index],
                heat_wh=heating.energy[index],
                marginal_price=prices[index],
                cost=step.cost,
                setpoint=heating.setpoints[index],
                indoor=heating.indoor[index],
                house_wh=hour.base_wh,
                solar_wh=hour.solar_wh,
            )
        )
        if car[index] > 0 and inputs.car is not None:
            source = LoadSource.SOLAR if step.grid_wh < 0 else LoadSource.GRID
            windows.append(
                LoadWindow(inputs.car.entity_id, hour.start, hour.end, source)
            )
    planned = sum(car)
    need = inputs.car.need_wh if inputs.car else 0.0
    cost = sum(step.cost for step in path) - path[
        -1
    ].level * grid.step_wh / 1000 * end_value(inputs)
    return JointPlan(
        hours=tuple(rows),
        cost=cost,
        unmanaged_cost=unmanaged_cost(inputs),
        car_planned_wh=planned,
        car_short_wh=max(need - planned, 0.0),
        loads=tuple(_merge(windows)),
    )


def _merge(windows: list[LoadWindow]) -> list[LoadWindow]:
    """Back-to-back windows of the same load and source joined."""
    merged: list[LoadWindow] = []
    for window in windows:
        last = merged[-1] if merged else None
        if (
            last is not None
            and last.entity_id == window.entity_id
            and last.end == window.start
            and last.source == window.source
        ):
            merged[-1] = LoadWindow(last.entity_id, last.start, window.end, last.source)
        else:
            merged.append(window)
    return merged
