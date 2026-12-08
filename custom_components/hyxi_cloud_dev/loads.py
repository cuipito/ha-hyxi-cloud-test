"""Managed loads: the Energy Manager's load allocator.

Decides, once per Energy Manager tick, which managed loads (EV chargers, heat
pumps, boilers, smart plugs, ...) run and at what power. It is brand-agnostic:
a load is described only by its power limits, phases, timings and mode, and
the caller turns each decision into a Home Assistant service call.

This module has no Home Assistant imports. The caller gathers the readings,
hands them in as a TickInput, applies the returned Allocation to the devices
and then records it with commit(), which is the only function here that
changes state.

Battery safety stays with the engine: it passes safety_stop when its own chain
ended in a protective decision, and battery_feed_w as the power the battery
may give to loads under its stored-energy rules.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum

# How long a start counts towards a load's starts-per-hour cap.
STARTS_WINDOW_S = 3600.0


class LoadMode(StrEnum):
    """What the Energy Manager may do with a load."""

    OFF = "off"
    SOLAR = "solar"
    SOLAR_BATTERY = "solar_battery"
    SOLAR_CHEAP_GRID = "solar_cheap_grid"
    FORCE_ON = "force_on"
    EXTERNAL = "external"


class LoadPolicy(StrEnum):
    """Who gets solar surplus first: the battery or the loads."""

    BATTERY_FIRST = "battery_first"
    LOAD_FIRST = "load_first"
    BALANCED = "balanced"


class LoadState(StrEnum):
    """Why a load is in the state the allocator chose."""

    OFF = "off"
    FORCED = "forced"
    RUNNING = "running"
    MIN_ON = "min_on"
    WAITING_SURPLUS = "waiting_surplus"
    WAITING_START = "waiting_start"
    MIN_OFF = "min_off"
    STARTS_CAPPED = "starts_capped"
    NOT_READY = "not_ready"
    SHED_SAFETY = "shed_safety"
    LIMITED_PHASE = "limited_phase"
    LIMITED_PEAK = "limited_peak"
    EXTERNAL_OFF = "external_off"


# Modes in which a load may also draw from the battery.
_BATTERY_MODES = frozenset({LoadMode.SOLAR_BATTERY, LoadMode.SOLAR_CHEAP_GRID})


@dataclass(frozen=True)
class ManagedLoad:
    """A load's configuration.

    min_power_w is the smallest useful draw; an on/off load leaves
    max_power_w unset and always runs at min_power_w. A modulating load
    (EV charger, variable boiler) runs anywhere from min_power_w to
    max_power_w in steps of step_w; the caller converts amps to watts.
    phases lists the grid phases (1, 2, 3) the load draws from, spread
    evenly over them.
    """

    key: str
    min_power_w: float
    max_power_w: float | None = None
    step_w: float = 0.0
    priority: int = 5
    mode: LoadMode = LoadMode.SOLAR
    phases: tuple[int, ...] = (1,)
    min_on_s: float = 600.0
    min_off_s: float = 300.0
    max_starts_per_hour: int = 4

    @property
    def modulating(self) -> bool:
        """Whether the load can run at more than one power level."""
        return self.max_power_w is not None and self.max_power_w > self.min_power_w

    @property
    def top_power_w(self) -> float:
        """The most the load can draw."""
        if self.max_power_w is not None and self.max_power_w > self.min_power_w:
            return self.max_power_w
        return self.min_power_w

    def fit_power(self, available_w: float) -> float:
        """The highest power the load can run at within available_w,
        or its minimum when even that does not fit."""
        if not self.modulating:
            return self.min_power_w
        power = min(max(available_w, self.min_power_w), self.top_power_w)
        if self.step_w > 0:
            steps = math.floor((power - self.min_power_w) / self.step_w)
            power = self.min_power_w + steps * self.step_w
        return power


@dataclass
class LoadRuntime:
    """What the Energy Manager remembers about a load between ticks.

    ready is the load's ready condition (car plugged in, boiler below its
    top temperature). grid_allowed is set by the caller during slots the
    tariff planner reserved for the load or below its price ceiling.
    external_target_w is an external optimizer's request in Follow external
    mode: None when there is none, 0 for off.
    """

    on: bool = False
    power_w: float = 0.0
    measured_w: float | None = None
    last_on: float | None = None
    last_off: float | None = None
    starts: tuple[float, ...] = ()
    surplus_ticks: int = 0
    deficit_ticks: int = 0
    ready: bool = True
    grid_allowed: bool = False
    external_target_w: float | None = None

    @property
    def draw_w(self) -> float:
        """The load's present draw: measured when a sensor is set, else the
        power it was last given."""
        if self.measured_w is not None:
            return max(self.measured_w, 0.0)
        return self.power_w if self.on else 0.0


@dataclass(frozen=True)
class SiteLimits:
    """Grid connection limits, all optional.

    phase_limit_a is the main fuse per phase minus its safety margin;
    phase_current_a the live import current per phase (L1, L2, L3).
    import_limit_w caps total grid import for loads using the grid; without
    it no load is fed from the grid. peak_limit_w and peak_projected_w come
    from a PeakWindow for tariffs that charge for the highest window average.
    """

    voltage: float = 230.0
    phase_limit_a: float | None = None
    phase_current_a: tuple[float, float, float] | None = None
    import_limit_w: float | None = None
    peak_limit_w: float | None = None
    peak_projected_w: float | None = None


@dataclass(frozen=True)
class TickInput:
    """Readings and settings for one tick.

    p1_w is the smoothed grid power (positive import). battery_w is the
    battery's power, positive while charging. night_soc_target is the SOC
    below which the Balanced policy puts the battery first.
    grid_allowance_w is grid power the loads may take on top of the
    surplus, whatever it costs and whatever the house draws; it isn't
    shared with the battery.
    """

    now: float
    p1_w: float
    battery_w: float
    soc: float
    max_charge_w: float
    policy: LoadPolicy = LoadPolicy.BATTERY_FIRST
    battery_first_soc: float = 80.0
    night_soc_target: float = 0.0
    safety_stop: bool = False
    battery_feed_w: float = 0.0
    margin_w: float = 150.0
    start_margin_w: float = 200.0
    stop_margin_w: float = 100.0
    ticks_needed: int = 2
    grid_allowance_w: float = 0.0
    limits: SiteLimits = field(default_factory=SiteLimits)


@dataclass(frozen=True)
class LoadAction:
    """What one load should do this tick."""

    key: str
    on: bool
    power_w: float
    state: LoadState
    surplus_ticks: int = 0
    deficit_ticks: int = 0


@dataclass(frozen=True)
class Allocation:
    """The outcome of one tick.

    budget_w is the solar surplus available to battery and loads together;
    battery_target_w the charge power left for the battery's solar tuner.
    """

    budget_w: float
    battery_target_w: float
    actions: dict[str, LoadAction]


def managed_draw_w(
    loads: Iterable[ManagedLoad], runtime: Mapping[str, LoadRuntime]
) -> float:
    """Power drawn by loads the Energy Manager controls (Force on loads count
    as ordinary house load)."""
    return sum(
        runtime[load.key].draw_w
        for load in loads
        if load.mode is not LoadMode.FORCE_ON and load.key in runtime
    )


def battery_share_w(tick: TickInput, budget_w: float) -> float:
    """The part of the surplus the policy reserves for the battery."""
    policy = tick.policy
    if policy is LoadPolicy.BALANCED:
        policy = (
            LoadPolicy.BATTERY_FIRST
            if tick.soc < tick.night_soc_target
            else LoadPolicy.LOAD_FIRST
        )
    if policy is LoadPolicy.BATTERY_FIRST and tick.soc < tick.battery_first_soc:
        return min(max(budget_w, 0.0), tick.max_charge_w)
    return 0.0


class _Grid:
    """Remaining phase, fuse and peak headroom while loads are granted."""

    def __init__(self, tick: TickInput) -> None:
        limits = tick.limits
        self.voltage = limits.voltage
        self.phase_headroom: dict[int, float] | None = None
        if limits.phase_limit_a is not None and limits.phase_current_a is not None:
            self.phase_headroom = {
                phase: limits.phase_limit_a - current
                for phase, current in enumerate(limits.phase_current_a, start=1)
            }
        self.over_peak_w = 0.0
        headroom: list[float] = []
        if limits.import_limit_w is not None:
            headroom.append(limits.import_limit_w - max(tick.p1_w, 0.0))
        if limits.peak_limit_w is not None and limits.peak_projected_w is not None:
            peak_room = limits.peak_limit_w - limits.peak_projected_w
            self.over_peak_w = max(-peak_room, 0.0)
            headroom.append(peak_room)
        # Grid feeding needs an import limit to stay under the main fuse.
        self.grid_w = (
            max(min(headroom), 0.0) if limits.import_limit_w is not None else 0.0
        )

    def _per_phase_a(self, load: ManagedLoad, power_w: float) -> float:
        return power_w / (self.voltage * len(load.phases))

    def phase_fit_w(self, load: ManagedLoad, extra_w: float) -> float:
        """How much of extra_w more draw the load's phases can take."""
        if self.phase_headroom is None or extra_w <= 0:
            return extra_w
        room_a = min(self.phase_headroom.get(p, math.inf) for p in load.phases)
        return max(min(extra_w, room_a * self.voltage * len(load.phases)), 0.0)

    def add(self, load: ManagedLoad, delta_w: float) -> None:
        """Record delta_w more (or, negative, less) draw on the load's phases."""
        if self.phase_headroom is None:
            return
        delta_a = self._per_phase_a(load, delta_w)
        for phase in load.phases:
            if phase in self.phase_headroom:
                self.phase_headroom[phase] -= delta_a

    def overloaded(self, load: ManagedLoad) -> bool:
        """Whether any of the load's phases is over its limit."""
        return self.phase_headroom is not None and any(
            self.phase_headroom.get(p, 0.0) < 0 for p in load.phases
        )


def _min_on_left(load: ManagedLoad, rt: LoadRuntime, now: float) -> bool:
    return rt.on and rt.last_on is not None and now - rt.last_on < load.min_on_s


def _min_off_left(load: ManagedLoad, rt: LoadRuntime, now: float) -> bool:
    return not rt.on and rt.last_off is not None and now - rt.last_off < load.min_off_s


def _starts_capped(load: ManagedLoad, rt: LoadRuntime, now: float) -> bool:
    recent = sum(1 for t in rt.starts if now - t < STARTS_WINDOW_S)
    return recent >= load.max_starts_per_hour


def _shed_for_phases(
    ordered: Sequence[ManagedLoad],
    runtime: Mapping[str, LoadRuntime],
    grid: _Grid,
) -> dict[str, LoadAction]:
    """Throttle or stop running loads, lowest priority first, until every
    phase is back under its limit. The fuse comes before minimum on-time."""
    actions: dict[str, LoadAction] = {}
    headroom = grid.phase_headroom
    if headroom is None:
        return actions
    for load in reversed(ordered):
        rt = runtime.get(load.key, LoadRuntime())
        if not rt.on or load.mode is LoadMode.FORCE_ON or not grid.overloaded(load):
            continue
        room_a = min(headroom.get(p, math.inf) for p in load.phases)
        wanted = rt.draw_w + room_a * grid.voltage * len(load.phases)
        if load.modulating and wanted >= load.min_power_w:
            power = load.fit_power(wanted)
            actions[load.key] = LoadAction(
                load.key, True, power, LoadState.LIMITED_PHASE
            )
            grid.add(load, power - rt.draw_w)
        else:
            actions[load.key] = LoadAction(
                load.key, False, 0.0, LoadState.LIMITED_PHASE
            )
            grid.add(load, -rt.draw_w)
    return actions


class _Pool:
    """What is left to hand out while one tick's loads are decided in turn:
    solar surplus, battery power and grid headroom, plus whether a load has
    already started this tick."""

    def __init__(self, tick: TickInput, grid: _Grid, solar: float) -> None:
        self.tick = tick
        self.grid = grid
        self.solar = solar
        self.battery = 0.0 if tick.safety_stop else max(tick.battery_feed_w, 0.0)
        self.started = False

    def available(self, load: ManagedLoad, rt: LoadRuntime) -> tuple[float, float]:
        """Power the load may use, and the battery part of it."""
        battery = self.battery if load.mode in _BATTERY_MODES else 0.0
        grid = (
            self.grid.grid_w
            if load.mode is LoadMode.SOLAR_CHEAP_GRID and rt.grid_allowed
            else 0.0
        )
        return max(self.solar, 0.0) + battery + grid, battery

    def take(
        self, load: ManagedLoad, rt: LoadRuntime, action: LoadAction, battery: float
    ) -> None:
        """Charge a granted action to solar first, then battery, then grid."""
        if action.on:
            self.grid.add(load, action.power_w - (rt.draw_w if rt.on else 0.0))
            if load.mode is not LoadMode.EXTERNAL or rt.external_target_w is None:
                from_solar = min(action.power_w, max(self.solar, 0.0))
                from_battery = min(action.power_w - from_solar, battery)
                self.solar -= from_solar
                self.battery -= from_battery
                self.grid.grid_w -= action.power_w - from_solar - from_battery
        if action.on and not rt.on:
            self.started = True


def allocate(
    loads: Sequence[ManagedLoad],
    runtime: Mapping[str, LoadRuntime],
    tick: TickInput,
) -> Allocation:
    """Decide every load's on/off state and power for this tick.

    Loads are served in priority order (lowest number first, then key), so
    when surplus shrinks the lowest-priority loads lose it first. At most
    one load starts per tick, so the next tick sees its real draw.
    """
    ordered = sorted(loads, key=lambda load: (load.priority, load.key))
    grid = _Grid(tick)

    budget = (
        -tick.p1_w
        + managed_draw_w(ordered, runtime)
        + max(tick.battery_w, 0.0)
        - tick.margin_w
    )
    battery_share = battery_share_w(tick, budget)
    # A projected peak overrun is taken off the loads' surplus, so the
    # lowest-priority loads are the ones that give way.
    # The grid allowance comes on top of whatever surplus there is; a
    # shortfall in the surplus doesn't eat into it.
    allowance = max(tick.grid_allowance_w, 0.0)
    solar = budget - battery_share - grid.over_peak_w
    pool = _Pool(tick, grid, max(solar, 0.0) + allowance if allowance else solar)

    actions = _shed_for_phases(ordered, runtime, grid)
    for load in ordered:
        if load.key in actions:
            continue
        rt = runtime.get(load.key, LoadRuntime())
        _, battery = pool.available(load, rt)
        action = _decide(load, rt, pool)
        actions[load.key] = action
        pool.take(load, rt, action, battery)

    battery_target = min(
        max(battery_share + max(pool.solar - allowance, 0.0), 0.0), tick.max_charge_w
    )
    return Allocation(budget, battery_target, actions)


def _off(load: ManagedLoad, state: LoadState, surplus_ticks: int = 0) -> LoadAction:
    return LoadAction(load.key, False, 0.0, state, surplus_ticks)


def _decide(load: ManagedLoad, rt: LoadRuntime, pool: _Pool) -> LoadAction:
    """One load's action for this tick."""
    if load.mode is LoadMode.OFF:
        return _off(load, LoadState.OFF)
    if load.mode is LoadMode.FORCE_ON:
        return LoadAction(load.key, True, load.top_power_w, LoadState.FORCED)
    if not rt.ready:
        return _off(load, LoadState.NOT_READY)
    if load.mode is LoadMode.EXTERNAL and rt.external_target_w is not None:
        return _decide_external(load, rt, pool)

    if pool.tick.safety_stop:
        return _off(load, LoadState.SHED_SAFETY)
    available, _ = pool.available(load, rt)
    if rt.on:
        return _keep_running(load, rt, pool, available)
    return _maybe_start(load, rt, pool, available)


def _keep_running(
    load: ManagedLoad, rt: LoadRuntime, pool: _Pool, available: float
) -> LoadAction:
    """A running load: keep it, adjust its power, or stop it after a
    sustained deficit once its minimum on-time is up."""
    tick = pool.tick
    deficit = available < load.min_power_w - tick.stop_margin_w
    deficit_ticks = rt.deficit_ticks + 1 if deficit else 0
    holding = _min_on_left(load, rt, tick.now)

    if deficit and not holding and deficit_ticks >= tick.ticks_needed:
        over_peak = pool.grid.over_peak_w > 0
        return _off(
            load, LoadState.LIMITED_PEAK if over_peak else LoadState.WAITING_SURPLUS
        )

    current = rt.draw_w
    power = load.fit_power(available) if not deficit else load.min_power_w
    if power > current:
        power = current + pool.grid.phase_fit_w(load, power - current)
        power = load.fit_power(power) if load.modulating else load.min_power_w
    state = LoadState.MIN_ON if holding and deficit else LoadState.RUNNING
    return LoadAction(load.key, True, power, state, 0, deficit_ticks)


def _maybe_start(
    load: ManagedLoad, rt: LoadRuntime, pool: _Pool, available: float
) -> LoadAction:
    """A stopped load: start it once surplus has covered its minimum power
    plus the start margin for enough ticks, if its timers allow."""
    tick = pool.tick
    if _min_off_left(load, rt, tick.now):
        return _off(load, LoadState.MIN_OFF)
    if _starts_capped(load, rt, tick.now):
        return _off(load, LoadState.STARTS_CAPPED)
    if available < load.min_power_w + tick.start_margin_w:
        over_peak = pool.grid.over_peak_w > 0
        return _off(
            load, LoadState.LIMITED_PEAK if over_peak else LoadState.WAITING_SURPLUS
        )

    surplus_ticks = rt.surplus_ticks + 1
    if surplus_ticks < tick.ticks_needed or pool.started:
        return _off(load, LoadState.WAITING_START, surplus_ticks)
    if pool.grid.phase_fit_w(load, load.min_power_w) < load.min_power_w:
        return _off(load, LoadState.LIMITED_PHASE, surplus_ticks)
    power = load.fit_power(available - tick.start_margin_w)
    if load.modulating:
        power = load.fit_power(pool.grid.phase_fit_w(load, power))
    return LoadAction(load.key, True, power, LoadState.RUNNING)


def _decide_external(load: ManagedLoad, rt: LoadRuntime, pool: _Pool) -> LoadAction:
    """Follow an external optimizer's request within the load's timers and
    the grid limits. Its power is not charged to the solar budget: the
    optimizer planned where it comes from."""
    target = rt.external_target_w or 0.0
    now = pool.tick.now
    if target <= 0:
        if rt.on and _min_on_left(load, rt, now):
            return LoadAction(
                load.key, True, rt.draw_w or load.min_power_w, LoadState.MIN_ON
            )
        return _off(load, LoadState.EXTERNAL_OFF)

    power = load.fit_power(target)
    current = rt.draw_w if rt.on else 0.0
    if power > current:
        fit = current + pool.grid.phase_fit_w(load, power - current)
        if fit < load.min_power_w:
            return _off(load, LoadState.LIMITED_PHASE)
        power = load.fit_power(fit) if load.modulating else load.min_power_w

    if rt.on:
        return LoadAction(load.key, True, power, LoadState.RUNNING)
    if _min_off_left(load, rt, now):
        return _off(load, LoadState.MIN_OFF)
    if _starts_capped(load, rt, now):
        return _off(load, LoadState.STARTS_CAPPED)
    if pool.started:
        return _off(load, LoadState.WAITING_START)
    return LoadAction(load.key, True, power, LoadState.RUNNING)


def commit(
    runtime: Mapping[str, LoadRuntime], allocation: Allocation, now: float
) -> dict[str, LoadRuntime]:
    """Record an applied allocation: on/off times, starts and the debounce
    counters. Returns the new runtime for every load in the allocation."""
    result: dict[str, LoadRuntime] = {}
    for key, action in allocation.actions.items():
        rt = runtime.get(key, LoadRuntime())
        starts = tuple(t for t in rt.starts if now - t < STARTS_WINDOW_S)
        last_on, last_off = rt.last_on, rt.last_off
        if action.on and not rt.on:
            last_on = now
            starts = (*starts, now)
        elif rt.on and not action.on:
            last_off = now
        result[key] = replace(
            rt,
            on=action.on,
            power_w=action.power_w if action.on else 0.0,
            last_on=last_on,
            last_off=last_off,
            starts=starts,
            surplus_ticks=action.surplus_ticks,
            deficit_ticks=action.deficit_ticks,
        )
    return result
