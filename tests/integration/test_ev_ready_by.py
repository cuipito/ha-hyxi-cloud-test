"""Integration tests for charging the car by its ready time and for the car
connected entity (ev_charger.py, ev_schedule.py)."""

from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.hyxi_cloud_dev.ai_plan import LoadWindow, Plan
from custom_components.hyxi_cloud_dev.const import (
    CONF_EM_EV_CAR_CAPACITY,
    CONF_EM_EV_CAR_SOC_ENTITY,
    CONF_EM_EV_CONNECTED_ENTITY,
    CONF_EM_EV_CONNECTED_STATES,
)
from custom_components.hyxi_cloud_dev.ev_charger import EVStatus
from custom_components.hyxi_cloud_dev.loads import LoadState
from custom_components.hyxi_cloud_dev.tariff import PriceSlot
from tests.integration.test_ev_charger import (
    P1,
    SWITCH,
    Calls,
    _engine,
    _set,
    _state,
)

PLUGGED = "binary_sensor.car_plugged"
STATUS = "sensor.wallbox_status"
CAR_SOC = "sensor.car_soc"
CAR = {CONF_EM_EV_CAR_SOC_ENTITY: CAR_SOC, CONF_EM_EV_CAR_CAPACITY: 60}
# 18:00 in Amsterdam; the car has to be ready at 07:00 tomorrow (06:00 UTC).
NOW = datetime(2026, 12, 9, 17, 0, tzinfo=dt_util.UTC)
READY = datetime(2026, 12, 10, 6, 0, tzinfo=dt_util.UTC)
# Import prices from 18:00 local: the cheapest at 03:00 and 04:00 local.
IMPORTS = (0.35, 0.38, 0.40, 0.36, 0.30, 0.25, 0.22, 0.20, 0.18, 0.12, 0.11, 0.19, 0.24)


@pytest.fixture
async def amsterdam(hass: HomeAssistant, freezer):
    """Run in Amsterdam time, frozen at NOW."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    freezer.move_to(NOW)


def _ready_engine(hass: HomeAssistant, options=None):
    """An engine with the car's charge level (50% of 60 kWh), Charge by
    ready time on, the prices, and grid import (no surplus)."""
    engine, coordinator = _engine(hass, {**CAR, **(options or {})})
    coordinator.tariff = MagicMock()
    coordinator.tariff.import_slots = [
        PriceSlot(NOW + timedelta(hours=i), NOW + timedelta(hours=i + 1), price)
        for i, price in enumerate(IMPORTS)
    ]
    entry = coordinator.entry
    _set(hass, entry, "switch", "em_ev_ready_by_enabled", "on")
    hass.states.async_set(CAR_SOC, "50", {"unit_of_measurement": "%"})
    hass.states.async_set(P1, "500", {"unit_of_measurement": "W"})
    return engine, coordinator


@pytest.mark.asyncio
async def test_nothing_charges_while_no_car_is_connected(hass: HomeAssistant):
    """With the car connected sensor off, the charger is switched off and
    stays off; once a car is plugged in, steering goes on as usual. A
    sensor without a state counts as connected."""
    calls = Calls(hass)
    engine, _ = _engine(hass, {CONF_EM_EV_CONNECTED_ENTITY: PLUGGED})
    ev = engine.ev
    calls.ev = ev
    hass.states.async_set(SWITCH, "on")
    hass.states.async_set(PLUGGED, "off")

    await ev.async_step(_state())
    assert ev.status == EVStatus.DISCONNECTED
    assert calls.take() == [("switch.turn_off", SWITCH, {})]
    trace = ev.trace()
    assert trace["reason"] == (f"No car is connected ({PLUGGED} is off): not charging")
    assert trace["connected"] is False
    await ev.async_step(_state())
    assert not calls.take()

    hass.states.async_set(PLUGGED, "on")
    assert ev.connected() is True
    await ev.async_step(_state())
    await ev.async_step(_state())
    assert ev.status == LoadState.RUNNING
    assert ev.trace()["connected"] is True
    assert calls.take()

    hass.states.async_set(PLUGGED, "unavailable")
    assert ev.connected() is None


@pytest.mark.asyncio
async def test_a_status_sensor_says_whether_a_car_is_connected(hass: HomeAssistant):
    """A charger's status sensor counts as connected in one of the common
    states, or in the states the user lists, case and spacing aside."""
    engine, _ = _engine(hass, {CONF_EM_EV_CONNECTED_ENTITY: STATUS})
    ev = engine.ev
    for state, connected in (
        ("Available", False),
        ("Charging", True),
        ("Suspended_EV", True),
        ("plugged-in", True),
        ("Car waiting", False),
    ):
        hass.states.async_set(STATUS, state)
        assert ev.connected() is connected, state

    custom, _ = _engine(
        hass,
        {
            CONF_EM_EV_CONNECTED_ENTITY: STATUS,
            CONF_EM_EV_CONNECTED_STATES: "Occupied, Car waiting,",
        },
        key="ak2",
    )
    hass.states.async_set(STATUS, "car_waiting")
    assert custom.ev.connected() is True
    hass.states.async_set(STATUS, "Charging")
    assert custom.ev.connected() is False

    plain, _ = _engine(hass, key="ak3")
    assert plain.ev.connected() is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("amsterdam")
async def test_the_car_charges_in_the_cheapest_hours_before_its_ready_time(
    hass: HomeAssistant, freezer
):
    """Charge by ready time picks the cheapest hours before 07:00 for the
    20 kWh the car needs: outside them only solar surplus charges it, in
    them it charges at the top current, whatever the charge level says."""
    calls = Calls(hass)
    engine, _ = _ready_engine(hass)
    ev = engine.ev
    calls.ev = ev
    _set(hass, engine._coordinator.entry, "number", "em_ev_charge_level", "5")

    schedule = ev.ready_schedule(dt_util.utcnow())
    assert schedule.ready == READY
    assert schedule.need_wh == pytest.approx(18000 / 0.9)
    assert [hour.start for hour in schedule.hours] == [
        NOW + timedelta(hours=9),
        NOW + timedelta(hours=10),
    ]

    # 18:00: not a charging hour and no surplus, so nothing despite level 5.
    await ev.async_step(_state(p1=500))
    assert ev.status == LoadState.WAITING_SURPLUS
    assert ev.trace()["charge_level"] == 0
    assert ev.trace()["ready_by"]["ready"] == dt_util.as_local(READY).isoformat()
    assert len(ev.trace()["ready_by"]["hours"]) == 2
    assert not calls.take()

    freezer.move_to(NOW + timedelta(hours=10, minutes=5))
    await ev.async_step(_state(p1=500))
    assert ev.status == LoadState.FORCED
    assert ev.trace()["reason"].startswith(
        "Ready by 07:00: one of the cheapest hours before it: charging at 16 A"
    )
    assert calls.take() == [("switch.turn_on", SWITCH, {})]

    # At its target, the charge level applies again.
    hass.states.async_set(CAR_SOC, "80", {"unit_of_measurement": "%"})
    await ev.async_step(_state(p1=500))
    assert ev.trace()["charge_level"] == 5
    assert ev.trace()["ready_by"]["done"] is True

    # Fast charge and Charge by ready time off leave it out.
    _set(hass, engine._coordinator.entry, "switch", "em_ev_fast_charge", "on")
    assert ev.charge_level == 10
    await ev.async_step(_state(p1=500))
    assert ev.trace()["ready_by"] is None
    _set(hass, engine._coordinator.entry, "switch", "em_ev_ready_by_enabled", "off")
    assert ev.ready_schedule(dt_util.utcnow()) is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("amsterdam")
async def test_a_short_time_left_charges_now(hass: HomeAssistant, freezer):
    """Two hours before the ready time the 20 kWh no longer fits with its
    margin: the car charges now, at any level below 10. Without prices that
    is the only rule."""
    calls = Calls(hass)
    engine, coordinator = _ready_engine(hass)
    ev = engine.ev
    calls.ev = ev

    freezer.move_to(READY - timedelta(hours=2))
    await ev.async_step(_state(p1=500))
    assert ev.status == LoadState.FORCED
    assert ev.trace()["reason"].startswith(
        "Ready by 07:00: the time left needs charging now"
    )
    assert ev.trace()["ready_by"]["must_charge_now"] is True
    assert calls.take() == [("switch.turn_on", SWITCH, {})]

    coordinator.tariff = None
    freezer.move_to(NOW)
    schedule = ev.ready_schedule(dt_util.utcnow())
    assert not schedule.hours
    assert not schedule.must_charge_now

    # Without the car's charge level there is nothing to plan.
    hass.states.async_set(CAR_SOC, "unknown")
    assert ev.ready_schedule(dt_util.utcnow()) is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("amsterdam")
async def test_a_followed_plan_places_the_charge_at_level_0_too(
    hass: HomeAssistant, freezer
):
    """With Charge by ready time on, a followed plan that places the car
    steers it at level 0 too; a short time left still charges now. An
    unplugged car has no ready-by charge."""
    Calls(hass)
    engine, coordinator = _ready_engine(hass, {CONF_EM_EV_CONNECTED_ENTITY: PLUGGED})
    ev = engine.ev
    hass.states.async_set(PLUGGED, "on")
    window = LoadWindow(SWITCH, NOW + timedelta(hours=8), NOW + timedelta(hours=10))
    planner = MagicMock()
    planner.plan = Plan(created=NOW, slots=(), loads=(window,))
    planner.plans_car = True
    coordinator.ai_planner = planner
    _set(hass, coordinator.entry, "switch", "em_ai_follow_plan", "on")

    assert ev.plan_level(0) == (0, "solar only until the next charging hour")
    freezer.move_to(NOW + timedelta(hours=8, minutes=30))
    assert ev.plan_level(0) == (10, "charging hour")
    await ev.async_step(_state(p1=500))
    assert ev.trace()["reason"].startswith("The plan's charging hour")

    freezer.move_to(READY - timedelta(hours=1))
    await ev.async_step(_state(p1=500))
    assert ev.trace()["plan"] == "solar only until the next charging hour"
    assert ev.trace()["reason"].startswith("Ready by 07:00: the time left")

    _set(hass, coordinator.entry, "switch", "em_ev_ready_by_enabled", "off")
    assert ev.plan_level(0) == (0, None)
    _set(hass, coordinator.entry, "switch", "em_ev_ready_by_enabled", "on")
    hass.states.async_set(PLUGGED, "off")
    assert ev.ready_schedule(dt_util.utcnow()) is None
