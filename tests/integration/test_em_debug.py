"""Integration tests for the Energy Manager's night target and its decision
trace (em_debug)."""

import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.hyxi_cloud_dev import em_debug
from custom_components.hyxi_cloud_dev.ai_plan import BatteryAction, PlanSlot
from custom_components.hyxi_cloud_dev.const import (
    CONF_EM_BATTERY_CAPACITY,
    CONF_EM_BATTERY_OVERRIDE,
    CONF_EM_DRY_RUN,
    CONF_EM_ENABLED,
    CONF_EM_INVERTER_SN,
    CONF_EM_P1_ENTITY,
    DOMAIN,
    device_unique_id,
)
from custom_components.hyxi_cloud_dev.engine import (
    EMEntityConfig,
    EnergyManagerEngine,
)
from custom_components.hyxi_cloud_dev.sensor import EMDecisionSensor, EMSensorDef
from custom_components.hyxi_cloud_dev.surplus import battery_hold_back_w
from tests.integration.entries import cloud_entry, lookup_entity_id, serve_devices

SN = "SN_HYB"


def _engine(hass: HomeAssistant, metrics=None, options=None):
    """A real engine on a minimal coordinator, with soc_min 20 and soc_max 90
    and the sun far from rising."""
    entry = cloud_entry(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_EM_ENABLED: True,
            CONF_EM_INVERTER_SN: "SN123",
            CONF_EM_P1_ENTITY: "sensor.p1_meter",
            **(options or {}),
        },
    )
    coordinator = MagicMock()
    coordinator.entry = entry
    coordinator.protection_controllers = {}
    coordinator.tariff = None
    coordinator.ai_planner = None
    coordinator.data = {
        "SN123": {"model": "H10K-HT", "metrics": {"batSoc": "60", **(metrics or {})}}
    }
    for key, value in (("soc_min", "20"), ("soc_max", "90")):
        _set_number(hass, entry, key, value)
    hass.states.async_set(
        "sun.sun",
        "below_horizon",
        {"next_rising": (dt_util.utcnow() + timedelta(hours=20)).isoformat()},
    )
    engine = EnergyManagerEngine(
        hass, coordinator, EMEntityConfig(sn="SN123", p1_entity="sensor.p1_meter")
    )
    return engine, coordinator


def _set_number(hass: HomeAssistant, entry, key: str, value: str) -> None:
    """Register the inverter's `key` number entity with the given state."""
    number = er.async_get(hass).async_get_or_create(
        "number",
        DOMAIN,
        device_unique_id(entry, "SN123", key),
        suggested_object_id=key,
    )
    hass.states.async_set(number.entity_id, value)


def _set_em_number(hass: HomeAssistant, engine, key: str, value: str) -> None:
    _set_number(hass, engine._coordinator.entry, f"em_{key}", value)


@pytest.mark.asyncio
async def test_the_battery_capacity_comes_from_the_device(hass: HomeAssistant):
    """Without an override, the capacity is the device's own figure: batCap
    or the hybrid's batNominalCapacity in kWh, or the HALO's Ah times its
    voltage; only without any of them the 2000 Wh fallback."""
    engine, coordinator = _engine(hass, metrics={"batNominalCapacity": "15"})
    metrics = coordinator.data["SN123"]["metrics"]
    assert engine._battery_capacity() == (15000.0, "batNominalCapacity")

    metrics["batCap"] = "10"
    assert engine._battery_capacity() == (10000.0, "batCap")

    del metrics["batCap"], metrics["batNominalCapacity"]
    metrics["batCapacityAh"] = "100"
    assert engine._battery_capacity() == pytest.approx((5120.0, "batCapacityAh"))
    metrics["batV"] = "52"
    assert engine._battery_capacity() == pytest.approx((5200.0, "batCapacityAh"))

    del metrics["batCapacityAh"]
    assert engine._battery_capacity() == (2000.0, "fallback")

    hass.config_entries.async_update_entry(
        coordinator.entry,
        options={
            **coordinator.entry.options,
            CONF_EM_BATTERY_OVERRIDE: True,
            CONF_EM_BATTERY_CAPACITY: 7000,
        },
    )
    assert engine._battery_capacity() == (7000.0, "override")


@pytest.mark.asyncio
async def test_the_night_target_stays_between_soc_min_and_soc_max(
    hass: HomeAssistant,
):
    """A night's use larger than the battery holds the target at soc_max
    instead of asking for more than 100%; the figures behind it stay."""
    engine, coordinator = _engine(hass)
    _set_em_number(hass, engine, "avg_night_consumption", "1150")

    # 1150 W for 11 h plus 5% on the 2000 Wh fallback: 664% on top of 20%.
    night = engine._night_target()
    assert night.unclamped_soc == pytest.approx(684.1, abs=0.1)
    assert night.soc == 90
    assert night.capacity_source == "fallback"
    assert night.hours == 11
    assert engine._soc_needed_for_night() == 90

    # The hybrid's own 15 kWh: 88.6% on top of 20%, still above soc_max.
    coordinator.data["SN123"]["metrics"]["batNominalCapacity"] = "15"
    assert engine._night_target().unclamped_soc == pytest.approx(108.6, abs=0.1)
    assert engine._soc_needed_for_night() == 90

    # A small night use lands inside the limits as it is.
    _set_em_number(hass, engine, "avg_night_consumption", "400")
    assert engine._soc_needed_for_night() == pytest.approx(20 + 4620 / 150)

    # Nothing to cover: the target is soc_min.
    _set_em_number(hass, engine, "avg_night_consumption", "0")
    assert engine._soc_needed_for_night() == 20

    # A capacity of 0 counts as 10000 Wh rather than dividing by zero.
    with patch.object(engine, "_battery_capacity", return_value=(0.0, "override")):
        _set_em_number(hass, engine, "avg_night_consumption", "500")
        assert engine._night_target().capacity_wh == 10000


@pytest.mark.asyncio
async def test_a_followed_plan_keeps_no_night_reserve(hass: HomeAssistant):
    """While a plan that covers now is followed, the night target is soc_min
    and the surplus holds back only the battery reserve; with the switch off
    or without a plan for now the night reserve is back."""
    engine, coordinator = _engine(
        hass, metrics={"batNominalCapacity": "15", "batSoc": "40"}
    )
    _set_em_number(hass, engine, "avg_night_consumption", "400")
    _set_em_number(hass, engine, "max_charge_power", "3000")
    _set_em_number(hass, engine, "surplus_battery_reserve", "500")
    follow = er.async_get(hass).async_get_or_create(
        "switch",
        DOMAIN,
        device_unique_id(coordinator.entry, "SN123", "em_ai_follow_plan"),
        suggested_object_id="em_ai_follow_plan",
    )
    hass.states.async_set(follow.entity_id, "on")
    now = dt_util.utcnow()
    slot = PlanSlot(now, now + timedelta(hours=1), BatteryAction.HOLD)
    coordinator.ai_planner = SimpleNamespace(current_slot=lambda: slot)

    night = engine._night_target()
    assert night.applies is False
    assert night.soc == 20
    assert night.unclamped_soc == pytest.approx(20 + 4620 / 150)
    assert engine._soc_needed_for_night() == 20
    # SOC 40 is below the night reserve's 50.8% but the plan decides the
    # battery: only the battery reserve is held back from the surplus.
    assert battery_hold_back_w(engine.surplus._inputs()) == 500

    # The plan has no slot for now: the night reserve is the fallback.
    coordinator.ai_planner = SimpleNamespace(current_slot=lambda: None)
    assert engine._night_target().applies is True
    assert engine._soc_needed_for_night() == pytest.approx(20 + 4620 / 150)
    assert battery_hold_back_w(engine.surplus._inputs()) == 3000

    # Follow AI plan off: the night reserve applies again.
    coordinator.ai_planner = SimpleNamespace(current_slot=lambda: slot)
    hass.states.async_set(follow.entity_id, "off")
    assert engine._night_target().applies is True
    assert engine._soc_needed_for_night() == pytest.approx(20 + 4620 / 150)


@pytest.mark.asyncio
async def test_the_trace_explains_a_decision(hass: HomeAssistant, caplog):
    """After a decision, the trace holds its reason, its inputs, the night
    target's figures, the switches, the prices and the AI plan's slot, and
    the em_debug logger logs it."""
    engine, coordinator = _engine(hass, metrics={"batNominalCapacity": "15"})
    assert em_debug.decision_trace(engine) == {"reason": "No decision yet"}

    hass.states.async_set("sensor.p1_meter", "300", {"unit_of_measurement": "W"})
    coordinator.tariff = SimpleNamespace(
        advice=SimpleNamespace(advice="hold"),
        current_price=lambda: 0.2345,
        current_feed_in_price=lambda: None,
        price_attributes=lambda: {"status": "ok"},
    )
    now = datetime(2026, 12, 8, 10, tzinfo=UTC)
    coordinator.ai_planner = SimpleNamespace(
        current_slot=lambda: PlanSlot(
            now, now + timedelta(hours=1), BatteryAction.HOLD, note="cheap later"
        )
    )

    caplog.set_level(logging.DEBUG, logger=em_debug.__name__)
    with patch.object(engine, "_set_mode", AsyncMock(return_value=True)):
        await engine._async_decide_or_fall_back()

    trace = em_debug.decision_trace(engine)
    assert set(trace) == set(em_debug.TRACE_KEYS)
    assert trace["reason"] == "No rule applies: self-consume"
    assert trace["inputs"]["soc"] == 60
    assert trace["inputs"]["p1_w"] == 300
    assert trace["night_target"]["capacity_wh"] == 15000
    assert trace["night_target"]["capacity_source"] == "batNominalCapacity"
    assert trace["night_target"]["applies"] is True
    assert trace["switches"]["night_mode"] is False
    assert trace["switches"]["follow_ai_plan"] is False
    assert trace["prices"] == {
        "price": 0.2345,
        "feed_in_price": None,
        "advice": "hold",
        "status": "ok",
    }
    assert trace["ai_plan_slot"]["battery"] == "hold"
    assert "DECISION idle_default -> mode" in caplog.text
    assert "No rule applies: self-consume" in caplog.text

    # Without a price advice or a plan slot those parts are empty.
    coordinator.tariff.advice = None
    coordinator.tariff.price_attributes = dict
    coordinator.ai_planner.current_slot = lambda: None
    trace = em_debug.decision_trace(engine)
    assert trace["prices"]["advice"] is None
    assert trace["prices"]["status"] is None
    assert trace["ai_plan_slot"] is None

    # A label without a reason of its own is named as it is.
    engine._last_decision = "something_new"
    assert em_debug.decision_trace(engine)["reason"] == "Decision 'something_new'"

    # Each known label's reason fills in from a decision's inputs.
    for decision in em_debug._REASONS:
        engine._last_decision = decision
        assert "{" not in em_debug.decision_trace(engine)["reason"]

    # With debug logging off nothing is logged.
    caplog.clear()
    caplog.set_level(logging.INFO, logger=em_debug.__name__)
    em_debug.log_decision(engine)
    assert "DECISION" not in caplog.text


@pytest.fixture
def client():
    """The mocked HyxiApiClient the entry gets."""
    with patch("custom_components.hyxi_cloud_dev.HyxiApiClient") as client_class:
        mock_client = AsyncMock()
        mock_client.compute_derived_metrics = MagicMock(return_value={})
        mock_client.list_subscriptions.return_value = []
        client_class.return_value = mock_client
        yield mock_client


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control")
async def test_the_current_decision_sensor_shows_the_trace(hass: HomeAssistant, client):
    """The EM Decision sensor's attributes are the trace of the last
    decision."""
    hass.states.async_set("sensor.p1_meter", "250", {"unit_of_measurement": "W"})
    entry = cloud_entry(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={
            "enable_battery_control": True,
            CONF_EM_ENABLED: True,
            CONF_EM_INVERTER_SN: SN,
            CONF_EM_P1_ENTITY: "sensor.p1_meter",
            CONF_EM_DRY_RUN: True,
        },
    )
    serve_devices(
        client,
        {
            SN: {
                "device_name": "Inverter",
                "model": "HYX-H10K-HT",
                "device_type_code": "HYBRID_INVERTER",
                "metrics": {"batSoc": "55", "batNominalCapacity": "15"},
            }
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    engine = entry.runtime_data.engine
    decision_id = lookup_entity_id(hass, entry, "sensor", SN, "em_current_decision")
    assert decision_id is not None

    # Switched off, the Energy Manager says so before it has decided.
    switch_id = lookup_entity_id(hass, entry, "switch", SN, "em_enabled")
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": switch_id}, blocking=True
    )
    engine._loop_tick(None)
    await hass.async_block_till_done()
    assert hass.states.get(decision_id).attributes["reason"] == (
        "The Energy Manager is switched off: self-consume"
    )

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": switch_id}, blocking=True
    )
    engine._loop_tick(None)
    await hass.async_block_till_done()

    state = hass.states.get(decision_id)
    assert state.attributes["reason"]
    assert state.attributes["inputs"]["soc"] == 55
    assert state.attributes["inputs"]["p1_w"] == 250
    assert state.attributes["night_target"]["capacity_source"] == "batNominalCapacity"
    assert state.attributes["night_target"]["soc"] <= 90
    assert state.attributes["dry_run"] is True

    # Without an engine the sensor has no trace.
    coordinator = MagicMock()
    coordinator.entry = entry
    coordinator.engine = None
    sensor = EMDecisionSensor(
        coordinator, SN, EMSensorDef("current_decision", MagicMock())
    )
    assert sensor.extra_state_attributes is None
