"""Integration tests for the Energy Manager's EV charger steering."""

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant import data_entry_flow
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er

from custom_components.hyxi_cloud_dev import em_debug
from custom_components.hyxi_cloud_dev.const import (
    CONF_EM_BIG_LOAD_ENTITIES,
    CONF_EM_DRY_RUN,
    CONF_EM_ENABLED,
    CONF_EM_EV_CAR_CAPACITY,
    CONF_EM_EV_CAR_SOC_ENTITY,
    CONF_EM_EV_CONNECTED_ENTITY,
    CONF_EM_EV_CONNECTED_STATES,
    CONF_EM_EV_CURRENT_ENTITY,
    CONF_EM_EV_ENABLED,
    CONF_EM_EV_MAIN_FUSE,
    CONF_EM_EV_MAX_CURRENT,
    CONF_EM_EV_MIN_CURRENT,
    CONF_EM_EV_PHASE_CURRENT_ENTITIES,
    CONF_EM_EV_PHASES,
    CONF_EM_EV_POWER_ENTITY,
    CONF_EM_EV_SWITCH_ENTITY,
    CONF_EM_EV_VOLTAGE,
    CONF_EM_INVERTER_SN,
    CONF_EM_P1_ENTITY,
    DOMAIN,
    EM_EV_OPTION_KEYS,
    device_unique_id,
    large_load_entities,
)
from custom_components.hyxi_cloud_dev.engine import (
    DecisionState,
    EMEntityConfig,
    EnergyManagerEngine,
)
from custom_components.hyxi_cloud_dev.ev_charger import (
    EVChargerConfig,
    EVStatus,
)
from custom_components.hyxi_cloud_dev.loads import LoadMode, LoadState
from tests.integration.entries import cloud_entry, lookup_entity_id, serve_devices

SN = "SN123"
SWITCH = "switch.wallbox"
CURRENT = "number.wallbox_max_current"
POWER = "sensor.wallbox_power"
P1 = "sensor.p1_meter"

EV_OPTIONS = {
    CONF_EM_EV_ENABLED: True,
    CONF_EM_EV_SWITCH_ENTITY: SWITCH,
    CONF_EM_EV_POWER_ENTITY: POWER,
    CONF_EM_EV_CURRENT_ENTITY: CURRENT,
    CONF_EM_EV_MIN_CURRENT: 6,
    CONF_EM_EV_MAX_CURRENT: 16,
    CONF_EM_EV_PHASES: 3,
    CONF_EM_EV_VOLTAGE: 230,
}


class Calls:
    """The service calls made to the charger's entities. The charger's power
    sensor follows them, as if a car charged at the current it was given."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.ev = None
        self._hass = hass
        for domain, service in (
            ("switch", "turn_on"),
            ("switch", "turn_off"),
            ("input_boolean", "turn_on"),
            ("input_boolean", "turn_off"),
            ("number", "set_value"),
            ("input_number", "set_value"),
        ):
            hass.services.async_register(domain, service, self._handle)

    async def _handle(self, call: ServiceCall) -> None:
        data = dict(call.data)
        entity_id = data.pop("entity_id")
        if isinstance(entity_id, list):
            entity_id = entity_id[0]
        self.calls.append((f"{call.domain}.{call.service}", entity_id, data))
        state = self._hass.states.get(entity_id)
        attributes = dict(state.attributes) if state else {}
        if call.service == "set_value":
            self._hass.states.async_set(entity_id, str(data["value"]), attributes)
        else:
            new = "on" if call.service == "turn_on" else "off"
            self._hass.states.async_set(entity_id, new, attributes)
        if self.ev is not None:
            config = self.ev.config
            amps = config.min_current_a
            if config.current_entity:
                amps = float(self._hass.states.get(config.current_entity).state)
            on = self._hass.states.get(config.switch_entity).state == "on"
            power = config.watts(amps) if on else 0
            self._hass.states.async_set(POWER, str(power), {"unit_of_measurement": "W"})

    def take(self) -> list[tuple[str, str, dict]]:
        calls, self.calls = self.calls, []
        return calls


def _engine(hass: HomeAssistant, options=None, metrics=None, key="ak"):
    """A real engine with an EV charger on a minimal coordinator."""
    entry = cloud_entry(hass, key)
    options = {
        CONF_EM_ENABLED: True,
        CONF_EM_INVERTER_SN: SN,
        CONF_EM_P1_ENTITY: P1,
        **EV_OPTIONS,
        **(options or {}),
    }
    hass.config_entries.async_update_entry(entry, options=options)
    coordinator = MagicMock()
    coordinator.entry = entry
    coordinator.protection_controllers = {}
    coordinator.tariff = None
    coordinator.ai_planner = None
    coordinator.data = {SN: {"model": "H10K-HT", "metrics": dict(metrics or {})}}
    engine = EnergyManagerEngine(
        hass,
        coordinator,
        EMEntityConfig(
            sn=SN,
            p1_entity=P1,
            big_load_entities=tuple(large_load_entities(options)),
            ev_charger=EVChargerConfig.from_options(options),
        ),
    )
    # Start and stop at once, with no wait for the surplus.
    _set(hass, entry, "number", "em_surplus_on_delay", "0")
    _set(hass, entry, "number", "em_surplus_off_delay", "0")
    _set(hass, entry, "switch", "em_ev_steering", "on")
    hass.states.async_set(P1, "-6000", {"unit_of_measurement": "W"})
    hass.states.async_set(SWITCH, "off")
    hass.states.async_set(CURRENT, "16", {"min": 6, "max": 32})
    hass.states.async_set(POWER, "0", {"unit_of_measurement": "W"})
    return engine, coordinator


def _set(hass: HomeAssistant, entry, domain: str, key: str, value: str) -> None:
    """Register the Energy Manager's `key` entity with the given state."""
    entity = er.async_get(hass).async_get_or_create(
        domain, DOMAIN, device_unique_id(entry, SN, key), suggested_object_id=key
    )
    hass.states.async_set(entity.entity_id, value)


def _state(soc: float = 90, p1: float = -6000, soc_min: float = 20) -> DecisionState:
    return DecisionState(
        soc=soc,
        solar=8000,
        p1=p1,
        home_load=2000,
        soc_min=soc_min,
        soc_max=95,
        max_charge=5000,
        max_discharge=5000,
        is_night=False,
        solar_producing=True,
        night_soc_target=50,
    )


async def _steps(engine, s: DecisionState, count: int) -> None:
    assert engine.ev is not None
    for _ in range(count):
        await engine.ev.async_step(s)


@pytest.mark.asyncio
async def test_the_charger_starts_on_surplus_at_the_current_it_fits(
    hass: HomeAssistant,
):
    """With the battery above its battery-first SOC, the export goes to the
    charger: it waits one check, then gets the whole amps the surplus pays
    for and is switched on, the current first."""
    calls = Calls(hass)
    engine, _ = _engine(hass)
    calls.ev = engine.ev
    ev = engine.ev

    await ev.async_step(_state())
    assert ev.status == LoadState.WAITING_START
    assert "starting once it has lasted 2 checks (now 1)" in ev.trace()["reason"]
    assert not calls.take()

    await ev.async_step(_state())
    # 6000 W export less the 150 W margin and the 200 W start margin:
    # 5650 W, 8 A on three phases at 230 V.
    assert calls.take() == [
        ("number.set_value", CURRENT, {"value": 8}),
        ("switch.turn_on", SWITCH, {}),
    ]
    trace = ev.trace()
    assert ev.status == LoadState.RUNNING
    assert trace["target_current_a"] == 8
    assert trace["commands"] == ["current 8 A", "turn on"]
    assert trace["charge_level"] == 0
    assert trace["grid_allowance_w"] == 0
    assert trace["reason"] == (
        "Charging at 8 A (5520 W): the surplus is 5850 W, the battery keeps 0 W "
        "of it, and charge level 0 adds up to 0 W from the grid"
    )

    # Running, the charger's own draw counts back in: the surplus stays,
    # the current is left as it is.
    hass.states.async_set(P1, "-480", {"unit_of_measurement": "W"})
    await ev.async_step(_state(p1=-480))
    assert not calls.take()
    assert ev.status == LoadState.RUNNING

    # More export: the current follows it up.
    await ev.async_step(_state(p1=-1900))
    assert calls.take() == [("number.set_value", CURRENT, {"value": 10})]


@pytest.mark.asyncio
async def test_the_battery_gets_the_surplus_first_below_its_soc(hass: HomeAssistant):
    """Below the battery-first SOC the battery keeps up to its maximum
    charge power; what's left doesn't pay for the charger's 6 A."""
    calls = Calls(hass)
    engine, coordinator = _engine(hass, metrics={"bat_charging": "1000"})
    calls.ev = engine.ev

    await _steps(engine, _state(soc=60), 3)

    trace = engine.ev.trace()
    assert engine.ev.status == LoadState.WAITING_SURPLUS
    assert trace["battery_keeps_w"] == 5000
    assert trace["surplus_w"] == 6850
    assert "short of the 4140 W it needs at 6 A" in trace["reason"]
    assert not calls.take()

    # The battery-first SOC is a number the user sets.
    _set(hass, coordinator.entry, "number", "em_ev_battery_first_soc", "50")
    await _steps(engine, _state(soc=60), 2)
    assert engine.ev.status == LoadState.RUNNING
    assert engine.ev.trace()["battery_first_soc"] == 50


@pytest.mark.asyncio
async def test_battery_discharge_counts_as_import(hass: HomeAssistant):
    """A battery discharging into the house doesn't look like surplus: a
    running charger stops once the shortfall lasts and its minimum on-time
    is up."""
    calls = Calls(hass)
    engine, coordinator = _engine(hass)
    calls.ev = engine.ev
    await _steps(engine, _state(), 2)
    calls.take()

    hass.states.async_set(P1, "0", {"unit_of_measurement": "W"})
    coordinator.data[SN]["metrics"]["bat_discharging"] = "3000"
    await engine.ev.async_step(_state(p1=0))
    assert engine.ev.status == LoadState.MIN_ON
    assert calls.take() == [("number.set_value", CURRENT, {"value": 6})]

    # The minimum on-time is up.
    engine.ev._runtime.last_on -= 3600
    await engine.ev.async_step(_state(p1=0))
    assert engine.ev.status == LoadState.WAITING_SURPLUS
    assert calls.take() == [("switch.turn_off", SWITCH, {})]

    # Stopped, it waits its minimum off-time before starting again.
    hass.states.async_set(P1, "-6000", {"unit_of_measurement": "W"})
    coordinator.data[SN]["metrics"]["bat_discharging"] = "0"
    await _steps(engine, _state(), 2)
    assert engine.ev.status == LoadState.MIN_OFF
    assert "stopped less than 300 s ago" in engine.ev.trace()["reason"]


@pytest.mark.asyncio
async def test_low_soc_stops_the_charger(hass: HomeAssistant):
    """At or below the minimum SOC the charger stops at once."""
    calls = Calls(hass)
    engine, _ = _engine(hass)
    calls.ev = engine.ev
    hass.states.async_set(SWITCH, "on")

    await engine.ev.async_step(_state(soc=20))

    assert engine.ev.status == LoadState.SHED_SAFETY
    assert engine.ev.trace()["reason"] == (
        "SOC 20% is at or below the minimum: the charger stops"
    )
    assert calls.take() == [("switch.turn_off", SWITCH, {})]


@pytest.mark.asyncio
async def test_fast_charge_charges_at_the_maximum(hass: HomeAssistant):
    """Fast charge charges at the maximum current whatever the surplus."""
    calls = Calls(hass)
    engine, coordinator = _engine(hass)
    calls.ev = engine.ev
    _set(hass, coordinator.entry, "switch", "em_ev_fast_charge", "on")
    hass.states.async_set(CURRENT, "10", {"min": 6, "max": 32})
    hass.states.async_set(P1, "unavailable")

    await engine.ev.async_step(_state(soc=40, p1=2000))

    assert engine.ev.status == LoadState.FORCED
    assert engine.ev.trace()["reason"] == (
        "Fast charge is on: charging at 16 A whatever the cost"
    )
    assert engine.ev.trace()["charge_level"] == 10
    assert engine.ev.trace()["fast_charge"] is True
    assert calls.take() == [
        ("number.set_value", CURRENT, {"value": 16}),
        ("switch.turn_on", SWITCH, {}),
    ]


@pytest.mark.asyncio
async def test_the_main_fuse_holds_the_charger_back(hass: HomeAssistant):
    """With a main fuse and grid current sensors, the charger is held to
    90% of the fuse on its busiest phase; a phase without a reading counts
    as full. Without the sensors the maximum current stays under it."""
    calls = Calls(hass)
    engine, coordinator = _engine(
        hass,
        options={
            CONF_EM_EV_MAIN_FUSE: 20,
            CONF_EM_EV_PHASE_CURRENT_ENTITIES: ["sensor.l1", "sensor.l2"],
        },
    )
    calls.ev = engine.ev
    hass.states.async_set("sensor.l1", "-4")
    hass.states.async_set("sensor.l2", "12")
    _set(hass, coordinator.entry, "switch", "em_ev_fast_charge", "on")

    await engine.ev.async_step(_state())
    # 18 A allowed, 12 A on L2: 6 A more.
    assert calls.take() == [
        ("number.set_value", CURRENT, {"value": 6}),
        ("switch.turn_on", SWITCH, {}),
    ]
    trace = engine.ev.trace()
    assert trace["phase_current_a"] == (4.0, 12.0, 0.0)
    assert trace["phase_limit_a"] == 18

    # Without a reading L2 counts as full: the charger holds its current.
    hass.states.async_set("sensor.l2", "unavailable")
    await engine.ev.async_step(_state())
    assert engine.ev.status == LoadState.FORCED
    assert not calls.take()

    # L2 over its limit: the running charger stops.
    hass.states.async_set("sensor.l2", "20")
    await engine.ev.async_step(_state())
    assert engine.ev.status == LoadState.LIMITED_PHASE
    assert "main fuse limit (18.0 A)" in engine.ev.trace()["reason"]
    assert calls.take() == [("switch.turn_off", SWITCH, {})]

    config = EVChargerConfig.from_options({**EV_OPTIONS, CONF_EM_EV_MAIN_FUSE: 16})
    assert config.top_current_a == 14
    config = EVChargerConfig.from_options({**EV_OPTIONS, CONF_EM_EV_MAIN_FUSE: 5})
    assert config.top_current_a == 6


@pytest.mark.asyncio
async def test_a_switch_only_single_phase_charger(hass: HomeAssistant):
    """Without a current entity the charger only switches, at its minimum
    current; a single-phase one needs a third of a three-phase one's
    surplus. An input_boolean works as its switch."""
    calls = Calls(hass)
    engine, _ = _engine(
        hass,
        options={
            CONF_EM_EV_SWITCH_ENTITY: "input_boolean.ev",
            CONF_EM_EV_CURRENT_ENTITY: None,
            CONF_EM_EV_PHASES: 1,
        },
    )
    calls.ev = engine.ev
    hass.states.async_set("input_boolean.ev", "off")
    load = engine.ev.config.load(LoadMode.SOLAR)
    assert load.min_power_w == 1380
    assert not load.modulating
    assert load.phases == (1,)

    await _steps(engine, _state(p1=-1800), 2)

    assert calls.take() == [("input_boolean.turn_on", "input_boolean.ev", {})]


@pytest.mark.asyncio
async def test_the_current_stays_in_the_entitys_range(hass: HomeAssistant):
    """The current sent stays within the number entity's own min and max,
    and an input_number works as the current entity."""
    calls = Calls(hass)
    engine, _ = _engine(
        hass,
        options={
            CONF_EM_EV_CURRENT_ENTITY: "input_number.ev_amps",
            CONF_EM_EV_MAX_CURRENT: 32,
        },
    )
    calls.ev = engine.ev
    hass.states.async_set("input_number.ev_amps", "unknown_value", {"max": 10})

    await _steps(engine, _state(p1=-20000), 2)

    assert calls.take() == [
        ("input_number.set_value", "input_number.ev_amps", {"value": 10}),
        ("switch.turn_on", SWITCH, {}),
    ]


@pytest.mark.asyncio
async def test_the_charger_is_left_alone_without_its_entities_or_steering(
    hass: HomeAssistant,
):
    """With EV steering off, or the charger's switch or current entity
    unavailable, nothing is sent."""
    calls = Calls(hass)
    engine, coordinator = _engine(hass)
    calls.ev = engine.ev

    hass.states.async_set(SWITCH, "unavailable")
    await engine.ev.async_step(_state())
    assert engine.ev.status == EVStatus.UNAVAILABLE
    assert engine.ev.trace()["reason"] == (
        f"{SWITCH} is unavailable: the Energy Manager leaves the charger alone"
    )

    hass.states.async_set(SWITCH, "on")
    hass.states.async_remove(CURRENT)
    await engine.ev.async_step(_state())
    assert engine.ev.status == EVStatus.UNAVAILABLE

    _set(hass, coordinator.entry, "switch", "em_ev_steering", "off")
    await engine.ev.async_step(_state())
    assert engine.ev.status == EVStatus.STEERING_OFF
    assert not calls.take()


@pytest.mark.asyncio
async def test_solar_charging_stops_when_the_grid_meter_is_unavailable(
    hass: HomeAssistant,
):
    """Without a grid meter reading solar charging stops."""
    calls = Calls(hass)
    engine, _ = _engine(hass)
    calls.ev = engine.ev
    hass.states.async_set(SWITCH, "on")
    hass.states.async_set(P1, "unavailable")

    await engine.ev.async_step(_state())

    assert engine.ev.status == EVStatus.FAIL_SAFE
    assert engine.ev.trace()["reason"] == (
        "The grid meter is unavailable: charging stops"
    )
    assert calls.take() == [("switch.turn_off", SWITCH, {})]


@pytest.mark.asyncio
async def test_dry_run_sends_nothing(hass: HomeAssistant, caplog):
    """In dry run the controller logs what it would send and goes on as if
    the charger had followed."""
    calls = Calls(hass)
    engine, _ = _engine(hass, options={CONF_EM_DRY_RUN: True})
    calls.ev = engine.ev

    with caplog.at_level(logging.INFO):
        await _steps(engine, _state(), 2)
    assert not calls.take()
    assert "would call switch.turn_on on switch.wallbox" in caplog.text
    assert engine.ev.trace()["dry_run"] is True

    # Still the state it gave the charger, not the charger's own; the car
    # draws nothing, so the current is set again.
    await engine.ev.async_step(_state())
    assert engine.ev.status == LoadState.RUNNING
    assert engine.ev.trace()["charger_on"] is True
    assert engine.ev.trace()["commands"] == ["current 8 A"]


@pytest.mark.asyncio
async def test_the_charge_level_adds_grid_power_linearly(hass: HomeAssistant):
    """The charge level adds level/10 of the charger's top power from the
    grid on top of the surplus, whatever the house draws; the battery's
    first share comes from the surplus only."""
    calls = Calls(hass)
    engine, coordinator = _engine(hass)
    calls.ev = engine.ev
    entry = coordinator.entry

    def level(value: int) -> None:
        _set(hass, entry, "number", "em_ev_charge_level", str(value))

    # Level 2: 2208 W from the grid is short of the 4140 W for 6 A.
    level(2)
    hass.states.async_set(P1, "500", {"unit_of_measurement": "W"})
    await _steps(engine, _state(p1=500), 2)
    assert engine.ev.status == LoadState.WAITING_SURPLUS
    assert engine.ev.trace()["grid_allowance_w"] == 2208
    assert "charge level 2 adds 2208 W from the grid" in engine.ev.trace()["reason"]

    # Level 5 with the house importing: half of 11040 W, 7 A.
    level(5)
    await _steps(engine, _state(p1=500), 2)
    assert calls.take() == [
        ("number.set_value", CURRENT, {"value": 7}),
        ("switch.turn_on", SWITCH, {}),
    ]
    assert engine.ev.trace()["reason"] == (
        "Charging at 7 A (4830 W): the surplus is -650 W, the battery keeps 0 W "
        "of it, and charge level 5 adds up to 5520 W from the grid"
    )

    # With 3000 W of solar export on top (1830 W import while the car draws
    # 4830 W): 8370 W, 12 A.
    await engine.ev.async_step(_state(p1=1830))
    assert calls.take() == [("number.set_value", CURRENT, {"value": 12})]

    # Below the battery-first SOC the battery takes the surplus, not the
    # grid allowance; at the minimum SOC the charger goes on above level 0.
    # The car draws 8280 W at 12 A, the meter reads 0: 8130 W surplus, the
    # battery keeps 5000 W, the car 3130 W plus 5520 W.
    await engine.ev.async_step(_state(soc=20, p1=0))
    assert engine.ev.status == LoadState.RUNNING
    assert engine.ev.trace()["battery_keeps_w"] == 5000
    assert engine.ev.trace()["target_current_a"] == 12

    # Level 10 charges at the top current at once.
    level(10)
    await engine.ev.async_step(_state(p1=2000))
    assert engine.ev.status == LoadState.FORCED
    assert engine.ev.trace()["reason"] == (
        "Charge level 10: charging at 16 A whatever the cost"
    )
    assert calls.take() == [("number.set_value", CURRENT, {"value": 16})]

    # Out of range readings are held to 0..10.
    level(14)
    assert engine.ev.charge_level == 10
    level(-3)
    assert engine.ev.charge_level == 0


@pytest.mark.asyncio
async def test_the_engine_steers_after_each_decision(hass: HomeAssistant):
    """The engine steers the charger after a decision and shows it in the
    decision trace; the charger's power sensor counts as a large load."""
    calls = Calls(hass)
    engine, _ = _engine(hass)
    calls.ev = engine.ev
    engine._make_decision = AsyncMock(
        side_effect=lambda: setattr(engine, "_last_state", _state())
    )

    await engine._async_decide_or_fall_back()
    await engine._async_decide_or_fall_back()

    assert [name for name, _, _ in calls.take()] == [
        "number.set_value",
        "switch.turn_on",
    ]
    trace = em_debug.decision_trace(engine)
    assert trace["ev_charger"]["state"] == LoadState.RUNNING
    assert trace["switches"]["ev_steering"] is True
    assert trace["switches"]["ev_fast_charge"] is False
    assert trace["switches"]["ev_charge_level"] == 0
    assert engine._big_load_entities == (POWER,)
    assert engine._get_big_load() == pytest.approx(5520)


@pytest.mark.asyncio
async def test_the_engine_fails_safe(hass: HomeAssistant, caplog):
    """Stale data or a failed decision stop solar charging; switched off,
    the Energy Manager leaves the charger alone; a failing charger step
    leaves the battery's decision standing."""
    calls = Calls(hass)
    engine, coordinator = _engine(hass)
    calls.ev = engine.ev
    hass.states.async_set(SWITCH, "on")
    engine._set_mode = AsyncMock(return_value=True)

    with patch.object(engine, "_check_stale", return_value=True):
        await engine._async_step()
    assert engine.ev.status == EVStatus.FAIL_SAFE
    assert engine.ev.trace()["reason"] == (
        "No fresh data from the inverter: charging stops"
    )
    assert calls.take() == [("switch.turn_off", SWITCH, {})]

    engine._make_decision = AsyncMock(side_effect=RuntimeError("boom"))
    await engine._async_decide_or_fall_back()
    assert engine.ev.trace()["reason"] == "The decision failed: charging stops"
    assert not calls.take()

    # In fast charge, it goes on.
    _set(hass, coordinator.entry, "switch", "em_ev_fast_charge", "on")
    await engine._async_decide_or_fall_back()
    assert engine.ev.trace()["reason"] == "The decision failed: charging goes on"

    # Without steering, nothing.
    _set(hass, coordinator.entry, "switch", "em_ev_steering", "off")
    await engine._async_decide_or_fall_back()
    assert engine.ev.status == EVStatus.STEERING_OFF

    # Switched off, the charger is left alone.
    _set(hass, coordinator.entry, "switch", "em_ev_steering", "on")
    _set(hass, coordinator.entry, "switch", "em_enabled", "off")
    await engine._async_step()
    assert engine.ev.status == EVStatus.PAUSED
    assert not calls.take()

    # A charger step that fails is logged and shown; the decision stands.
    _set(hass, coordinator.entry, "switch", "em_enabled", "on")
    engine._make_decision = AsyncMock(
        side_effect=lambda: setattr(engine, "_last_state", _state())
    )
    with patch.object(
        engine.ev, "async_step", AsyncMock(side_effect=RuntimeError("charger"))
    ):
        await engine._async_decide_or_fall_back()
    assert engine.ev.status == EVStatus.ERROR
    assert "steering the EV charger failed" in caplog.text
    assert engine.decision != "error"

    with (
        patch.object(engine, "_check_stale", return_value=True),
        patch.object(
            engine.ev, "async_fail_safe", AsyncMock(side_effect=RuntimeError("x"))
        ),
    ):
        await engine._async_step()
    assert "stopping the EV charger failed" in caplog.text


@pytest.mark.asyncio
async def test_without_a_charger_nothing_changes(hass: HomeAssistant):
    """Without an EV charger the engine has none to steer."""
    engine, _ = _engine(hass, options={CONF_EM_EV_ENABLED: False})
    assert engine.ev is None
    engine._last_state = _state()
    await engine._async_ev_step()
    assert em_debug.decision_trace(engine)["ev_charger"] is None
    assert EVChargerConfig.from_options({CONF_EM_EV_ENABLED: True}) is None
    # The power sensor is required.
    without_power = {
        k: v for k, v in EV_OPTIONS.items() if k != CONF_EM_EV_POWER_ENTITY
    }
    assert EVChargerConfig.from_options(without_power) is None
    assert not large_load_entities(without_power)


# ── Options and entities ────────────────────────────────────────────────


HYBRID = {
    "device_name": "Inverter",
    "model": "HYX-H10K-HT",
    "device_type_code": "HYBRID_INVERTER",
    "metrics": {"batSoc": "50"},
}


@pytest.fixture
def client():
    """The mocked HyxiApiClient the entry gets."""
    with patch("custom_components.hyxi_cloud_dev.HyxiApiClient") as client_class:
        mock_client = AsyncMock()
        mock_client.compute_derived_metrics = MagicMock(return_value={})
        mock_client.list_subscriptions.return_value = []
        client_class.return_value = mock_client
        yield mock_client


async def _open_energy_manager(hass: HomeAssistant, entry, ev: bool) -> dict:
    form = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(
        form["flow_id"], form["data_schema"]({"enable_energy_manager": True})
    )
    assert form["step_id"] == "energy_manager"
    return await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            CONF_EM_P1_ENTITY: P1,
            CONF_EM_INVERTER_SN: "SN_HYB",
            CONF_EM_DRY_RUN: True,
            CONF_EM_EV_ENABLED: ev,
        },
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control")
async def test_the_charger_is_set_up_in_the_options(hass: HomeAssistant, client):
    """The EV charger page asks for the switch, checks the currents, saves
    the charger and creates its switches, number and sensor; turning it off
    removes its settings."""
    entry = cloud_entry(hass)
    hass.config_entries.async_update_entry(
        entry, options={"enable_battery_control": True}
    )
    serve_devices(client, {"SN_HYB": HYBRID})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    form = await _open_energy_manager(hass, entry, ev=True)
    assert form["step_id"] == "em_ev_charger"

    form = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {CONF_EM_EV_MIN_CURRENT: 6, CONF_EM_EV_MAX_CURRENT: 16, CONF_EM_EV_PHASES: "3"},
    )
    assert form["errors"] == {CONF_EM_EV_SWITCH_ENTITY: "ev_switch_required"}

    form = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            CONF_EM_EV_SWITCH_ENTITY: SWITCH,
            CONF_EM_EV_MIN_CURRENT: 6,
            CONF_EM_EV_MAX_CURRENT: 16,
            CONF_EM_EV_PHASES: "3",
        },
    )
    assert form["errors"] == {CONF_EM_EV_POWER_ENTITY: "ev_power_required"}

    form = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            CONF_EM_EV_SWITCH_ENTITY: SWITCH,
            CONF_EM_EV_POWER_ENTITY: POWER,
            CONF_EM_EV_MIN_CURRENT: 10,
            CONF_EM_EV_MAX_CURRENT: 8,
            CONF_EM_EV_PHASES: "3",
        },
    )
    assert form["errors"] == {CONF_EM_EV_MAX_CURRENT: "ev_max_below_min"}

    # The car's charge level needs its battery capacity.
    form = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            CONF_EM_EV_SWITCH_ENTITY: SWITCH,
            CONF_EM_EV_POWER_ENTITY: POWER,
            CONF_EM_EV_MIN_CURRENT: 6,
            CONF_EM_EV_MAX_CURRENT: 16,
            CONF_EM_EV_PHASES: "3",
            CONF_EM_EV_CAR_SOC_ENTITY: "sensor.car_soc",
        },
    )
    assert form["errors"] == {CONF_EM_EV_CAR_CAPACITY: "ev_capacity_required"}

    # Going back shows the Energy Manager page again.
    back = await hass.config_entries.options.async_configure(
        form["flow_id"], {"go_back": True}
    )
    assert back["step_id"] == "energy_manager"
    form = await hass.config_entries.options.async_configure(
        back["flow_id"],
        {
            CONF_EM_P1_ENTITY: P1,
            CONF_EM_INVERTER_SN: "SN_HYB",
            CONF_EM_DRY_RUN: True,
            CONF_EM_EV_ENABLED: True,
            CONF_EM_BIG_LOAD_ENTITIES: ["sensor.heat_pump_power"],
        },
    )
    assert form["step_id"] == "em_ev_charger"

    result = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            CONF_EM_EV_SWITCH_ENTITY: SWITCH,
            CONF_EM_EV_CURRENT_ENTITY: CURRENT,
            CONF_EM_EV_POWER_ENTITY: POWER,
            CONF_EM_EV_MIN_CURRENT: 6,
            CONF_EM_EV_MAX_CURRENT: 16,
            CONF_EM_EV_PHASES: "1",
            CONF_EM_EV_VOLTAGE: 230,
            CONF_EM_EV_CAR_SOC_ENTITY: "sensor.car_soc",
            CONF_EM_EV_CAR_CAPACITY: 64,
            CONF_EM_EV_CONNECTED_ENTITY: "sensor.wallbox_status",
            CONF_EM_EV_CONNECTED_STATES: "Occupied",
        },
    )
    await hass.async_block_till_done()
    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_EM_EV_PHASES] == 1
    assert entry.options[CONF_EM_EV_CAR_SOC_ENTITY] == "sensor.car_soc"
    assert entry.options[CONF_EM_EV_CAR_CAPACITY] == 64
    assert entry.options[CONF_EM_EV_CONNECTED_ENTITY] == "sensor.wallbox_status"
    assert entry.options[CONF_EM_EV_CONNECTED_STATES] == "Occupied"
    assert entry.options[CONF_EM_EV_SWITCH_ENTITY] == SWITCH
    assert CONF_EM_EV_MAIN_FUSE not in entry.options

    engine = entry.runtime_data.engine
    assert engine.ev.config.phases == 1
    assert engine.ev.config.connected_states == ("occupied",)
    assert engine._big_load_entities == ("sensor.heat_pump_power", POWER)
    for platform, key in (
        ("switch", "em_ev_steering"),
        ("switch", "em_ev_fast_charge"),
        ("number", "em_ev_battery_first_soc"),
        ("number", "em_ev_charge_level"),
        ("number", "em_ev_target_soc"),
        ("number", "em_ev_ready_by"),
        ("switch", "em_ev_ready_by_enabled"),
        ("sensor", "em_ev_charger"),
    ):
        assert lookup_entity_id(hass, entry, platform, "SN_HYB", key), key
    steering = lookup_entity_id(hass, entry, "switch", "SN_HYB", "em_ev_steering")
    assert hass.states.get(steering).state == "off"
    number = lookup_entity_id(
        hass, entry, "number", "SN_HYB", "em_ev_battery_first_soc"
    )
    assert hass.states.get(number).state == "80.0"
    level = lookup_entity_id(hass, entry, "number", "SN_HYB", "em_ev_charge_level")
    assert hass.states.get(level).state == "0.0"
    assert hass.states.get(level).attributes["mode"] == "slider"
    assert er.async_get(hass).async_get(level).entity_category is None
    sensor = lookup_entity_id(hass, entry, "sensor", "SN_HYB", "em_ev_charger")
    state = hass.states.get(sensor)
    assert state.state == EVStatus.STEERING_OFF
    assert state.attributes["reason"].startswith("EV steering is off")

    # The page suggests the saved charger again.
    form = await _open_energy_manager(hass, entry, ev=True)
    suggested = {
        key: (key.description or {}).get("suggested_value")
        for key in form["data_schema"].schema
    }
    assert suggested[CONF_EM_EV_SWITCH_ENTITY] == SWITCH
    assert suggested[CONF_EM_EV_CONNECTED_ENTITY] == "sensor.wallbox_status"
    hass.config_entries.options.async_abort(form["flow_id"])

    form = await _open_energy_manager(hass, entry, ev=False)
    await hass.async_block_till_done()
    assert form["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_EM_EV_ENABLED] is False
    assert not any(
        key in entry.options for key in EM_EV_OPTION_KEYS if key != CONF_EM_EV_ENABLED
    )
    assert entry.runtime_data.engine.ev is None


@pytest.mark.asyncio
async def test_the_ev_sensor_without_an_engine(hass: HomeAssistant):
    """The EV charger sensor shows nothing without an engine or charger."""
    from custom_components.hyxi_cloud_dev.sensor import EMEVChargerSensor, EMSensorDef

    coordinator = MagicMock()
    coordinator.entry = cloud_entry(hass)
    coordinator.engine = None
    sensor = EMEVChargerSensor(coordinator, SN, EMSensorDef("ev_charger", MagicMock()))
    assert sensor.native_value is None
    assert sensor.extra_state_attributes is None
