"""EV charger steering: the Energy Manager's managed EV charger.

Steers any EV charger Home Assistant can switch, through standard entities
only: a switch or input_boolean that turns charging on and off, a power
sensor, and optionally a number or input_number that sets the most
current, in amps, the charger may draw. No charger brand is assumed.

Once per Energy Manager decision the controller reads the charger and the
site, lets the load allocator (loads.py) decide, and turns its decision
into service calls. The EV charge level, 0 to 10, sets how much the
charger may take from the grid, linearly:

  - 0: solar surplus only. The battery gets the surplus first, up to its
    maximum charge power, while its SOC is below the battery-first SOC; the
    charger starts once the surplus covers its minimum current for long
    enough, follows the surplus in whole amps, and stops after a sustained
    shortfall once its minimum on-time is up.
  - 1 to 9: the surplus plus level/10 of the charger's top power from the
    grid, whatever it costs; 5 is half its top power.
  - 10, or the fast charge switch on: charge at the top current, whatever
    the surplus.

While the Energy Manager follows a plan that places the car's charge (the
built-in planner, joint_plan.py), levels 1 to 9 follow the plan instead:
the top current, as at level 10, in the plan's charging hours, and solar
surplus only, as at level 0, in the others.

With "Charge by ready time" on, the car has to reach the EV target charge
level by the EV ready-by hour, at every level below 10 (level 0 too: the
ready time wins over solar only). The followed plan places that charge;
without one the controller picks the cheapest hours before the ready time
itself (ev_schedule.py) and charges at the top current there. Either way,
once the time left is no more than the charge takes, it charges now. Once
the car is at its target, the level applies as usual.

With a car connected entity, nothing charges while no car is plugged in:
the charger is switched off and the planner leaves the car out.

All levels respect the main fuse when phase current sensors are set. The
battery doesn't discharge into the charger: its power counts as a large
load.

The controller leaves the charger alone while EV steering is off, while
the Energy Manager is switched off, and when the charger's entities are
unavailable. When the Energy Manager can't decide (stale data or a failed
decision) or the grid meter is unavailable, it stops charging below
level 10.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, NamedTuple, TypeIs

from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.util import dt as dt_util

from . import comfort_preview, ev_schedule, grid_limits
from .const import (
    CONF_EM_EV_CAR_CAPACITY,
    CONF_EM_EV_CAR_SOC_ENTITY,
    CONF_EM_EV_CONNECTED_ENTITY,
    CONF_EM_EV_CONNECTED_STATES,
    CONF_EM_EV_CURRENT_ENTITY,
    CONF_EM_EV_MAIN_FUSE,
    CONF_EM_EV_MAX_CURRENT,
    CONF_EM_EV_MIN_CURRENT,
    CONF_EM_EV_PHASE_CURRENT_ENTITIES,
    CONF_EM_EV_PHASES,
    CONF_EM_EV_POWER_ENTITY,
    CONF_EM_EV_SWITCH_ENTITY,
    CONF_EM_EV_VOLTAGE,
    CONF_EM_LOOP_INTERVAL,
    EM_EV_DEFAULT_CONNECTED_STATES,
    EM_EV_DEFAULT_MAX_CURRENT,
    EM_EV_DEFAULT_MIN_CURRENT,
    EM_EV_DEFAULT_PHASES,
    EM_EV_DEFAULT_VOLTAGE,
    EM_LOOP_INTERVAL,
    ev_charger_configured,
)
from .loads import (
    Allocation,
    LoadAction,
    LoadMode,
    LoadPolicy,
    LoadRuntime,
    LoadState,
    ManagedLoad,
    SiteLimits,
    TickInput,
    allocate,
    battery_share_w,
    commit,
)

if TYPE_CHECKING:
    from .engine import DecisionState, EnergyManagerEngine

_LOGGER = logging.getLogger(__name__)

# The charge level that charges whatever the cost.
MAX_CHARGE_LEVEL = 10

# The charger's key in the load allocator.
EV_LOAD_KEY = "ev_charger"

# How long the charger runs at least once started, and stays off at least
# once stopped: cars and chargers wear on frequent switching.
EV_MIN_ON_S = 600.0
EV_MIN_OFF_S = 300.0
EV_MAX_STARTS_PER_HOUR = 4

# A current setting this close to the target is left as it is, A.
CURRENT_TOLERANCE_A = 0.5


# The attributes of the charger's trace.
EV_TRACE_KEYS = (
    "state",
    "reason",
    "charge_level",
    "fast_charge",
    "grid_allowance_w",
    "charger_on",
    "measured_power_w",
    "target_on",
    "target_current_a",
    "surplus_w",
    "battery_keeps_w",
    "battery_first_soc",
    "phase_current_a",
    "phase_limit_a",
    "commands",
    "dry_run",
    "plan",
    "connected",
    "ready_by",
)

# Entity domains whose on state means a car is plugged in.
ON_OFF_DOMAINS = frozenset({"binary_sensor", "input_boolean", "switch"})


class EVStatus(StrEnum):
    """Charger states beyond the allocator's own (LoadState)."""

    STEERING_OFF = "steering_off"
    UNAVAILABLE = "unavailable"
    PAUSED = "paused"
    FAIL_SAFE = "fail_safe"
    ERROR = "error"
    DISCONNECTED = "disconnected"


# Why the charger is in each state, filled in from the tick's figures.
_REASONS: dict[str, str] = {
    EVStatus.STEERING_OFF: (
        "EV steering is off: the Energy Manager leaves the charger alone"
    ),
    EVStatus.UNAVAILABLE: (
        "{entity} is unavailable: the Energy Manager leaves the charger alone"
    ),
    EVStatus.PAUSED: (
        "The Energy Manager is switched off: it leaves the charger alone"
    ),
    EVStatus.FAIL_SAFE: "{why}: {outcome}",
    EVStatus.ERROR: "Steering the charger failed; the log has the details",
    EVStatus.DISCONNECTED: "No car is connected ({entity} is {state}): not charging",
    LoadState.RUNNING: (
        "Charging at {target_a} A ({power_w} W): the surplus is {budget_w} W, "
        "the battery keeps {battery_w} W of it, and charge level {level} adds "
        "up to {allowance_w} W from the grid"
    ),
    LoadState.FORCED: "{forced_by}: charging at {target_a} A whatever the cost",
    LoadState.MIN_ON: (
        "The power for the charger, {available_w} W, is short of the {min_w} W "
        "it needs at {min_a} A, but it keeps its minimum on-time: charging at "
        "{target_a} A"
    ),
    LoadState.WAITING_SURPLUS: (
        "The power for the charger, {available_w} W, is short of the {min_w} W "
        "it needs at {min_a} A (surplus {budget_w} W, the battery keeps "
        "{battery_w} W, charge level {level} adds {allowance_w} W from the "
        "grid): not charging"
    ),
    LoadState.WAITING_START: (
        "Enough power ({available_w} W): starting once it has lasted "
        "{ticks_needed} checks (now {surplus_ticks})"
    ),
    LoadState.MIN_OFF: (
        "The charger stopped less than {min_off_s} s ago: it waits before "
        "starting again"
    ),
    LoadState.STARTS_CAPPED: (
        "The charger started {max_starts} times in the last hour: it waits"
    ),
    LoadState.SHED_SAFETY: ("SOC {soc}% is at or below the minimum: the charger stops"),
    LoadState.LIMITED_PHASE: (
        "A phase is at the main fuse limit ({phase_limit_a} A): the charger is "
        "held back"
    ),
}


@dataclass(frozen=True)
class EVChargerConfig:
    """The charger's entities and electrical settings."""

    switch_entity: str
    power_entity: str
    current_entity: str | None = None
    min_current_a: float = EM_EV_DEFAULT_MIN_CURRENT
    max_current_a: float = EM_EV_DEFAULT_MAX_CURRENT
    phases: int = EM_EV_DEFAULT_PHASES
    voltage: float = EM_EV_DEFAULT_VOLTAGE
    main_fuse_a: float | None = None
    phase_current_entities: tuple[str, ...] = ()
    car_soc_entity: str | None = None
    car_capacity_kwh: float | None = None
    connected_entity: str | None = None
    connected_states: tuple[str, ...] = ()

    @classmethod
    def from_options(cls, options: Mapping[str, Any]) -> EVChargerConfig | None:
        """The charger in the Energy Manager's options, or None without one."""
        if not ev_charger_configured(options):
            return None
        fuse = options.get(CONF_EM_EV_MAIN_FUSE)
        capacity = options.get(CONF_EM_EV_CAR_CAPACITY)
        min_a = float(options.get(CONF_EM_EV_MIN_CURRENT, EM_EV_DEFAULT_MIN_CURRENT))
        max_a = float(options.get(CONF_EM_EV_MAX_CURRENT, EM_EV_DEFAULT_MAX_CURRENT))
        return cls(
            switch_entity=options[CONF_EM_EV_SWITCH_ENTITY],
            current_entity=options.get(CONF_EM_EV_CURRENT_ENTITY) or None,
            power_entity=options[CONF_EM_EV_POWER_ENTITY],
            min_current_a=min_a,
            max_current_a=max(max_a, min_a),
            phases=3 if int(options.get(CONF_EM_EV_PHASES, 3)) == 3 else 1,
            voltage=float(options.get(CONF_EM_EV_VOLTAGE, EM_EV_DEFAULT_VOLTAGE)),
            main_fuse_a=float(fuse) if fuse else None,
            phase_current_entities=tuple(
                options.get(CONF_EM_EV_PHASE_CURRENT_ENTITIES, ())
            )[:3],
            car_soc_entity=options.get(CONF_EM_EV_CAR_SOC_ENTITY) or None,
            car_capacity_kwh=float(capacity) if capacity else None,
            connected_entity=options.get(CONF_EM_EV_CONNECTED_ENTITY) or None,
            connected_states=tuple(
                _state_key(part)
                for part in str(options.get(CONF_EM_EV_CONNECTED_STATES) or "").split(
                    ","
                )
                if _state_key(part)
            )
            or tuple(_state_key(part) for part in EM_EV_DEFAULT_CONNECTED_STATES),
        )

    @property
    def top_current_a(self) -> float:
        """The most current the charger is given: its maximum, and with a
        main fuse no more than one phase may carry."""
        if self.main_fuse_a is None:
            return self.max_current_a
        fuse_a = math.floor(grid_limits.phase_limit_a(self.main_fuse_a))
        return max(min(self.max_current_a, fuse_a), self.min_current_a)

    def watts(self, amps: float) -> float:
        """The charger's power at amps per phase."""
        return amps * self.voltage * self.phases

    def amps(self, watts: float) -> int:
        """The whole amps per phase that fit in watts, within the charger's
        minimum and top current."""
        amps = math.floor(watts / (self.voltage * self.phases) + 1e-9)
        return int(min(max(amps, self.min_current_a), self.top_current_a))

    def load(self, mode: LoadMode) -> ManagedLoad:
        """The charger as the load allocator sees it. Without a current
        entity it runs at its minimum current only. A single-phase charger
        is taken to be on the first phase."""
        modulating = self.current_entity is not None
        return ManagedLoad(
            key=EV_LOAD_KEY,
            min_power_w=self.watts(self.min_current_a),
            max_power_w=self.watts(self.top_current_a) if modulating else None,
            step_w=self.watts(1) if modulating else 0.0,
            mode=mode,
            phases=(1, 2, 3) if self.phases == 3 else (1,),
            min_on_s=EV_MIN_ON_S,
            min_off_s=EV_MIN_OFF_S,
            max_starts_per_hour=EV_MAX_STARTS_PER_HOUR,
        )


class _Step(NamedTuple):
    """One step's load, its runtime before the step, the allocator's input,
    its decision and the charge level; what the followed plan says, what
    forces charging (when something does) and the ready-by charge."""

    load: ManagedLoad
    runtime: LoadRuntime
    tick: TickInput
    allocation: Allocation
    level: int
    plan: str | None = None
    forced_by: str | None = None
    ready: ev_schedule.ReadySchedule | None = None


def _state_key(text: str) -> str:
    """A state as the connected states are compared: lower case, without
    spaces, hyphens or underscores."""
    return "".join(ch for ch in text.lower() if ch not in " -_\t")


def _usable(state: State | None) -> TypeIs[State]:
    """Whether an entity has a state to go by."""
    return state is not None and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)


def _float(state: State | None) -> float | None:
    """An entity's finite numeric state, or None."""
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


class EVChargerController:
    """Steers one EV charger for one Energy Manager engine."""

    # Reads the engine's own state helpers, as the EM entities do.
    # pylint: disable=protected-access

    def __init__(
        self, hass: HomeAssistant, engine: EnergyManagerEngine, config: EVChargerConfig
    ) -> None:
        """Bind to the engine whose readings and switches are used."""
        self._hass = hass
        self._engine = engine
        self.config = config
        self._runtime = LoadRuntime()
        self.status: str = EVStatus.STEERING_OFF
        self._trace: dict[str, Any] = {"reason": _REASONS[EVStatus.STEERING_OFF]}

    # ── What the engine and the entities read ───────────────────────────

    @property
    def steering(self) -> bool:
        """Whether the EV steering switch is on."""
        return bool(self._engine._get_param("ev_steering"))

    @property
    def fast_charge(self) -> bool:
        """Whether the fast charge switch is on."""
        return bool(self._engine._get_param("ev_fast_charge"))

    @property
    def charge_level(self) -> int:
        """The EV charge level: 0 solar surplus only, 10 whatever the cost.
        Fast charge counts as 10, whatever the slider says."""
        if self.fast_charge:
            return MAX_CHARGE_LEVEL
        level = round(self._engine._get_param("ev_charge_level"))
        return int(min(max(level, 0), MAX_CHARGE_LEVEL))

    def car(self) -> comfort_preview.CarBattery | None:
        """The car's battery, from its charge level sensor, its capacity and
        the target charge level; None without them."""
        config = self.config
        capacity = config.car_capacity_kwh
        state = (
            self._hass.states.get(config.car_soc_entity)
            if config.car_soc_entity and capacity
            else None
        )
        if state is None or capacity is None:
            return None
        level = comfort_preview.car_level_kwh(
            state.state, state.attributes.get("unit_of_measurement"), capacity
        )
        if level is None:
            return None
        target = float(self._engine._get_param("ev_target_soc"))
        return comfort_preview.CarBattery(capacity, level, target)

    @property
    def ready_by_enabled(self) -> bool:
        """Whether the Charge by ready time switch is on."""
        return bool(self._engine._get_param("ev_ready_by_enabled"))

    def connected(self) -> bool | None:
        """Whether a car is plugged in, by the car connected entity: on for
        an on/off entity, else one of the connected states. None without
        that entity or while it has no state: the charger is then steered
        as if a car is plugged in."""
        state = self._connected_state()
        if state is None:
            return None
        if state.domain in ON_OFF_DOMAINS:
            return state.state == STATE_ON
        return _state_key(state.state) in self.config.connected_states

    def _connected_state(self) -> State | None:
        """The car connected entity's state, when it has one."""
        entity_id = self.config.connected_entity
        state = self._hass.states.get(entity_id) if entity_id else None
        return state if _usable(state) else None

    def ready_time(self, now: datetime) -> datetime:
        """The next time the local clock reaches the EV ready-by hour."""
        hour = int(self._engine._get_param("ev_ready_by"))
        return ev_schedule.next_ready(dt_util.as_local(now), hour)

    def ready_schedule(self, now: datetime) -> ev_schedule.ReadySchedule | None:
        """When the car charges to reach its target by the ready time, from
        the import prices: while Charge by ready time is on, the car's need
        is known and no car connected entity says it is unplugged."""
        if not self.ready_by_enabled or self.connected() is False:
            return None
        car = self.car()
        if car is None:
            return None
        tariff = getattr(self._engine._coordinator, "tariff", None)
        slots = tariff.import_slots if tariff is not None else []
        prices = [
            ev_schedule.PriceHour(slot.start, slot.end, slot.price)
            for slot in slots
            if slot.end > now
        ]
        return ev_schedule.schedule(
            prices,
            now,
            self.ready_time(now),
            car.need_kwh / comfort_preview.EV_CHARGE_EFFICIENCY * 1000,
            self.config.watts(self.config.top_current_a),
        )

    def plan_level(self, level: int) -> tuple[int, str | None]:
        """The charge level a followed plan gives for now: at levels 1 to 9,
        10 in one of its charging hours for the car and 0 outside them, when
        the plan places the car's charge. Also what the plan says, for the
        trace; None when no plan steers the charger. With Charge by ready
        time on, level 0 follows the plan too."""
        if level >= MAX_CHARGE_LEVEL or (level == 0 and not self.ready_by_enabled):
            return level, None
        engine = self._engine
        planner = getattr(engine._coordinator, "ai_planner", None)
        plan = planner.plan if planner is not None else None
        if planner is None or plan is None or not engine._get_param("ai_follow_plan"):
            return level, None
        switch = self.config.switch_entity
        windows = [w for w in plan.loads if w.entity_id == switch]
        if not windows and not planner.plans_car:
            return level, None
        now = dt_util.utcnow()
        if any(w.start <= now < w.end for w in windows):
            return MAX_CHARGE_LEVEL, "charging hour"
        return 0, "solar only until the next charging hour"

    def grid_allowance_w(self, level: int) -> float:
        """The grid power the charger may take on top of the surplus at
        level: linear from nothing at 0 to its top power at 10."""
        top_w = self.config.watts(self.config.top_current_a)
        return top_w * level / MAX_CHARGE_LEVEL

    def trace(self) -> dict[str, Any]:
        """The last step's state, reason and figures."""
        return dict(self._trace)

    # ── The step ────────────────────────────────────────────────────────

    def _set(self, status: str, **values: Any) -> None:
        self.status = status
        reason = _REASONS.get(status, status).format(**values)
        self._trace = {"state": status, "reason": reason}

    def note_error(self) -> None:
        """A step failed."""
        self._set(EVStatus.ERROR)

    async def async_pause(self) -> None:
        """The Energy Manager is switched off: leave the charger alone."""
        self._runtime = LoadRuntime()
        self._set(EVStatus.PAUSED if self.steering else EVStatus.STEERING_OFF)

    async def async_fail_safe(self, why: str) -> None:
        """The Energy Manager can't decide: stop charging below level 10,
        leave charging at level 10 and an unsteered charger alone."""
        if not self.steering:
            await self.async_pause()
            return
        if self.charge_level >= MAX_CHARGE_LEVEL:
            self._set(EVStatus.FAIL_SAFE, why=why, outcome="charging goes on")
            return
        switch = self._hass.states.get(self.config.switch_entity)
        if switch is not None and switch.state == STATE_ON:
            await self._call(self.config.switch_entity, SERVICE_TURN_OFF)
        self._runtime = replace(
            self._runtime, on=False, power_w=0.0, last_off=time.monotonic()
        )
        self._set(EVStatus.FAIL_SAFE, why=why, outcome="charging stops")

    async def async_step(self, s: DecisionState) -> None:
        """Decide the charger's state and current for this decision, and
        apply it."""
        if not self.steering:
            await self.async_pause()
            return
        config = self.config
        switch = self._hass.states.get(config.switch_entity)
        current_state = (
            self._hass.states.get(config.current_entity)
            if config.current_entity
            else None
        )
        if not _usable(switch):
            self._set(EVStatus.UNAVAILABLE, entity=config.switch_entity)
            return
        if config.current_entity and not _usable(current_state):
            self._set(EVStatus.UNAVAILABLE, entity=config.current_entity)
            return
        plug = self._connected_state()
        if plug is not None and self.connected() is False:
            await self._stop_unplugged(switch, plug)
            return
        level, plan = self.plan_level(self.charge_level)
        forced_by = "The plan's charging hour" if plan else None
        ready = (
            self.ready_schedule(dt_util.utcnow())
            if self.charge_level < MAX_CHARGE_LEVEL
            else None
        )
        if ready is not None and not ready.done:
            when = dt_util.as_local(ready.ready).strftime("%H:%M")
            if ready.must_charge_now:
                level = MAX_CHARGE_LEVEL
                forced_by = f"Ready by {when}: the time left needs charging now"
            elif plan is None:
                charging = ready.charging_at(dt_util.utcnow())
                level = MAX_CHARGE_LEVEL if charging else 0
                forced_by = f"Ready by {when}: one of the cheapest hours before it"
        full = level >= MAX_CHARGE_LEVEL
        if not full and not _usable(self._hass.states.get(self._engine._p1_entity)):
            await self.async_fail_safe("The grid meter is unavailable")
            return

        now = time.monotonic()
        runtime = self._sync_runtime(switch, current_state)
        # Level 10 asks for the top power straight away, within the fuse
        # and the charger's timers.
        load = config.load(LoadMode.EXTERNAL if full else LoadMode.SOLAR)
        if full:
            runtime = replace(runtime, external_target_w=load.top_power_w)
        tick = self._tick(s, now, level)
        allocation = allocate([load], {EV_LOAD_KEY: runtime}, tick)
        commands = await self._apply(
            allocation.actions[EV_LOAD_KEY], runtime, current_state
        )
        self._runtime = commit({EV_LOAD_KEY: runtime}, allocation, now)[EV_LOAD_KEY]
        self._record(
            s,
            _Step(load, runtime, tick, allocation, level, plan, forced_by, ready),
            commands,
        )

    async def _stop_unplugged(self, switch: State, state: State) -> None:
        """No car is plugged in (state, the car connected entity's): switch
        the charger off."""
        if switch.state == STATE_ON:
            await self._call(self.config.switch_entity, SERVICE_TURN_OFF)
        self._runtime = LoadRuntime()
        self._set(EVStatus.DISCONNECTED, entity=state.entity_id, state=state.state)
        self._trace.update({"connected": False, "dry_run": self._engine.dry_run})

    def _sync_runtime(self, switch: State, current_state: State | None) -> LoadRuntime:
        """The runtime with the charger's actual state; in dry run the
        state the controller gave it."""
        config = self.config
        runtime = replace(self._runtime, external_target_w=None)
        # Without a reading the power it was given counts instead.
        measured = _float(self._hass.states.get(config.power_entity))
        runtime = replace(
            runtime, measured_w=abs(measured) if measured is not None else None
        )
        if self._engine.dry_run:
            return runtime
        on = switch.state == STATE_ON
        amps = _float(current_state)
        if amps is None:
            amps = config.min_current_a
        amps = min(max(amps, config.min_current_a), config.top_current_a)
        return replace(runtime, on=on, power_w=config.watts(amps) if on else 0.0)

    def _phase_currents(self) -> tuple[float, float, float] | None:
        """The grid's current per phase. A phase without a reading counts as
        at the fuse limit, so nothing more is put on it."""
        config = self.config
        if config.main_fuse_a is None or not config.phase_current_entities:
            return None
        currents = [
            _float(self._hass.states.get(entity_id))
            for entity_id in config.phase_current_entities
        ]
        limit = grid_limits.phase_limit_a(config.main_fuse_a)
        values = [limit if amps is None else abs(amps) for amps in currents]
        values += [0.0] * (3 - len(values))
        return (values[0], values[1], values[2])

    def _tick(self, s: DecisionState, now: float, level: int) -> TickInput:
        """The allocator's input: the grid power with any battery discharge
        counted as import, so the battery never feeds the charger, and the
        charge level's grid allowance. Only at level 0 does a battery at its
        minimum SOC stop the charger: above it the grid pays."""
        engine = self._engine
        param = engine._get_param
        battery_w = engine._get_coordinator_metric("bat_charging", 0)
        battery_w -= engine._get_coordinator_metric("bat_discharging", 0)
        p1_w = engine.p1_avg if engine.has_p1_samples else s.p1
        interval = float(
            engine._coordinator.entry.options.get(
                CONF_EM_LOOP_INTERVAL, EM_LOOP_INTERVAL
            )
        )
        delay = max(param("surplus_on_delay"), param("surplus_off_delay"))
        phase_currents = self._phase_currents()
        return TickInput(
            now=now,
            p1_w=p1_w + max(-battery_w, 0.0),
            battery_w=max(battery_w, 0.0),
            soc=s.soc,
            max_charge_w=s.max_charge,
            policy=LoadPolicy.BATTERY_FIRST,
            battery_first_soc=param("ev_battery_first_soc"),
            night_soc_target=s.night_soc_target,
            safety_stop=level == 0 and s.soc <= s.soc_min,
            stop_margin_w=max(-param("surplus_off_threshold"), 100.0),
            ticks_needed=max(2, math.ceil(delay / max(interval, 1.0))),
            grid_allowance_w=self.grid_allowance_w(level),
            limits=SiteLimits(
                voltage=self.config.voltage,
                phase_limit_a=(
                    grid_limits.phase_limit_a(self.config.main_fuse_a)
                    if phase_currents is not None and self.config.main_fuse_a
                    else None
                ),
                phase_current_a=phase_currents,
            ),
        )

    async def _apply(
        self, action: LoadAction, runtime: LoadRuntime, current_state: State | None
    ) -> list[str]:
        """Send the action to the charger: the current first, then on or
        off. Returns what was sent."""
        config = self.config
        commands: list[str] = []
        if action.on:
            target = config.amps(action.power_w)
            if config.current_entity and current_state is not None:
                amps = _float(current_state)
                if amps is None or abs(amps - target) >= CURRENT_TOLERANCE_A:
                    await self._set_current(current_state, target)
                    commands.append(f"current {target} A")
            if not runtime.on:
                await self._call(config.switch_entity, SERVICE_TURN_ON)
                commands.append("turn on")
        elif runtime.on:
            await self._call(config.switch_entity, SERVICE_TURN_OFF)
            commands.append("turn off")
        return commands

    async def _set_current(self, state: State, amps: int) -> None:
        """Set the charger's current, within its entity's own range."""
        value: float = amps
        low = state.attributes.get("min")
        high = state.attributes.get("max")
        if isinstance(low, int | float):
            value = max(value, low)
        if isinstance(high, int | float):
            value = min(value, high)
        await self._call(state.entity_id, "set_value", {"value": value})

    async def _call(
        self, entity_id: str, service: str, data: dict[str, Any] | None = None
    ) -> None:
        """Call service on entity_id in its own domain; in dry run only log."""
        domain = entity_id.split(".", 1)[0]
        if self._engine.dry_run:
            _LOGGER.info(
                "EM EV charger [DRY RUN]: would call %s.%s on %s %s",
                domain,
                service,
                entity_id,
                data or {},
            )
            return
        await self._hass.services.async_call(
            domain,
            service,
            {ATTR_ENTITY_ID: entity_id, **(data or {})},
            blocking=True,
        )

    def _record(
        self,
        s: DecisionState,
        step: _Step,
        commands: list[str],
    ) -> None:
        """Keep the step's state, reason and figures for the trace."""
        config = self.config
        load, runtime, tick, allocation, level, plan, forced_by, ready = step
        action = allocation.actions[EV_LOAD_KEY]
        battery = min(
            battery_share_w(tick, allocation.budget_w), max(allocation.budget_w, 0.0)
        )
        state: str = action.state
        if load.mode is LoadMode.EXTERNAL and action.state is LoadState.RUNNING:
            state = LoadState.FORCED
        target_a = config.amps(action.power_w) if action.on else None
        left = allocation.budget_w - battery
        values = {
            "forced_by": "Fast charge is on"
            if self.fast_charge
            else forced_by or "Charge level 10",
            "level": level,
            "allowance_w": round(tick.grid_allowance_w),
            "target_a": target_a,
            "power_w": round(action.power_w),
            "budget_w": round(allocation.budget_w),
            "battery_w": round(battery),
            "available_w": round(
                max(left, 0.0) + tick.grid_allowance_w
                if tick.grid_allowance_w
                else left
            ),
            "min_w": round(load.min_power_w),
            "min_a": round(config.min_current_a),
            "min_off_s": round(EV_MIN_OFF_S),
            "max_starts": EV_MAX_STARTS_PER_HOUR,
            "ticks_needed": tick.ticks_needed,
            "surplus_ticks": action.surplus_ticks,
            "soc": round(s.soc),
            "phase_limit_a": tick.limits.phase_limit_a,
        }
        self._set(state, **values)
        self._trace.update(
            {
                "charge_level": level,
                "fast_charge": self.fast_charge,
                "grid_allowance_w": values["allowance_w"],
                "charger_on": runtime.on,
                "measured_power_w": (
                    round(runtime.measured_w)
                    if runtime.measured_w is not None
                    else None
                ),
                "target_on": action.on,
                "target_current_a": target_a,
                "surplus_w": values["budget_w"],
                "battery_keeps_w": values["battery_w"],
                "battery_first_soc": tick.battery_first_soc,
                "phase_current_a": tick.limits.phase_current_a,
                "phase_limit_a": tick.limits.phase_limit_a,
                "commands": commands,
                "dry_run": self._engine.dry_run,
                "plan": plan,
                "connected": self.connected(),
                "ready_by": ready.as_dict() if ready is not None else None,
            }
        )
        _LOGGER.debug("EM EV charger: %s %s", state, self._trace)
