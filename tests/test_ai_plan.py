"""Tests for ai_plan.py: the request, reading and checking the model's plan,
and carrying out a slot within the safety limits."""

import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.hyxi_cloud_dev import ai_plan
from custom_components.hyxi_cloud_dev.ai_plan import (
    BatteryAction,
    HeatingAction,
    LoadSource,
    PlanError,
    PlanLimits,
    PlanSlot,
    SiteNow,
)
from custom_components.hyxi_cloud_dev.tariff import PriceSlot

AMS = timezone(timedelta(hours=1))
NOW = datetime(2026, 12, 7, 13, 20, tzinfo=UTC)
HOUR = datetime(2026, 12, 7, 13, 0, tzinfo=UTC)
LIMITS = PlanLimits(
    horizon=timedelta(hours=24),
    max_charge_w=5000,
    max_discharge_w=4000,
    heating=True,
    load_ids=frozenset({"switch.ev"}),
)


def _iso(hours: float) -> str:
    return (HOUR + timedelta(hours=hours)).isoformat()


def _raw(*slots, **extra):
    return {"summary": "cheap night", "slots": list(slots), **extra}


def _site(**kwargs) -> SiteNow:
    values = {
        "soc": 50.0,
        "soc_min": 10.0,
        "soc_max": 95.0,
        "max_charge_w": 5000.0,
        "max_discharge_w": 4000.0,
        "solar_w": 0.0,
        "home_load_w": 500.0,
        "grid_charge_allowed": True,
        "export_allowed": True,
    }
    return SiteNow(**(values | kwargs))


def _slot(action: BatteryAction, power: float | None = None) -> PlanSlot:
    return PlanSlot(HOUR, HOUR + timedelta(hours=1), action, power)


# ── Request ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("level", "text"),
    [(10, "whatever it costs"), (0, "only heat with solar"), (5, "Comfort 5/10")],
)
def test_comfort_guidance(level, text):
    assert text in ai_plan.comfort_guidance(level)


def test_clamp_comfort():
    assert ai_plan.clamp_comfort(12) == 10
    assert ai_plan.clamp_comfort(-1) == 0
    assert ai_plan.clamp_comfort(float("nan")) == 5


def test_build_request_with_heating_and_notes():
    system, message = ai_plan.build_request(
        {"heating": {"target_temp_c": 20}}, 24, 7, "  car full at 7  "
    )
    assert "24 hours" in system
    assert "a heat pump" in system
    assert "Comfort 7/10" in system
    assert message.startswith("Notes from the home owner:\ncar full at 7")
    data = json.loads(message.split("Current data (JSON):\n")[1])
    assert data == {"heating": {"target_temp_c": 20}}


def test_build_request_without_heating_leaves_comfort_out():
    system, message = ai_plan.build_request({}, 12, 10, "")
    assert "heat pump" not in system.split("\n")[0]
    assert "Comfort" not in system
    assert "Notes" not in message


def test_hourly_prices_average_quarters_and_cut_the_horizon():
    quarters = [
        PriceSlot(
            HOUR + timedelta(minutes=15 * i),
            HOUR + timedelta(minutes=15 * (i + 1)),
            0.10 + 0.01 * i,
        )
        for i in range(8)
    ]
    old = PriceSlot(HOUR - timedelta(hours=1), HOUR, 9.0)
    late = PriceSlot(HOUR + timedelta(hours=5), HOUR + timedelta(hours=6), 9.0)
    exports = [PriceSlot(HOUR, HOUR + timedelta(hours=1), 0.05)]
    rows = ai_plan.hourly_prices(
        [old, *quarters, late], exports, NOW, timedelta(hours=2)
    )
    assert rows == [
        {"start": HOUR.isoformat(), "import": 0.115, "export": 0.05},
        {"start": _iso(1), "import": 0.155, "export": None},
    ]


def test_parse_solar_forecast_lists_and_mappings():
    attributes = {
        "detailedHourly": [
            {"period_start": _iso(0), "pv_estimate": 1.5},
            {"period_start": _iso(1), "pv_estimate": "2,0"},
            {"period_start": _iso(30), "pv_estimate": 1.0},
            {"period_start": _iso(2)},
            "junk",
        ],
        "watts": {_iso(0): 500, "not a date": 3},
        "unit": "kW",
    }
    rows = ai_plan.parse_solar_forecast(attributes, AMS, NOW, timedelta(hours=24))
    assert rows == [
        {"start": HOUR.isoformat(), "solar_w": 1000},
        {"start": _iso(1), "solar_w": 2000},
    ]


def test_hourly_temperatures():
    forecast = [
        {"datetime": _iso(0), "temperature": 4.5},
        {"datetime": _iso(48), "temperature": 1},
        {"datetime": "bad", "temperature": 1},
        "junk",
    ]
    rows = ai_plan.hourly_temperatures(forecast, AMS, NOW, timedelta(hours=24))
    assert rows == [{"start": HOUR.isoformat(), "temp_c": 4.5}]


# ── Answer ───────────────────────────────────────────────────────────────


def test_extract_json_variants():
    assert ai_plan.extract_json({"a": 1}) == {"a": 1}
    assert ai_plan.extract_json('Sure! {"a": 1} hope it helps') == {"a": 1}
    assert ai_plan.extract_json('```json\n{"a": 2}\n```') == {"a": 2}


@pytest.mark.parametrize(
    "answer", [None, "no json here", "{broken", "{not: json}", "[1] {", '"{"']
)
def test_extract_json_refuses(answer):
    with pytest.raises(PlanError):
        ai_plan.extract_json(answer)


def test_validate_plan_reads_slots_heating_and_loads():
    raw = _raw(
        {
            "start": _iso(1),
            "battery": "Discharge",
            "power_w": -9000,
            "heating": "eco",
        },
        {
            "start": _iso(0),
            "battery": "charge",
            "power_w": 3000,
            "heating": "preheat",
            "note": "cheap",
        },
        {"start": _iso(40), "battery": "hold"},
        {"start": _iso(-5), "battery": "hold"},
        loads=[
            {
                "entity_id": "switch.ev",
                "start": _iso(0),
                "end": _iso(9),
                "source": "battery",
            },
            {"entity_id": "switch.ev", "start": _iso(1), "end": _iso(2)},
            {"entity_id": "switch.unknown", "start": _iso(0), "end": _iso(1)},
            {"entity_id": "switch.ev", "start": _iso(2), "end": _iso(1)},
            {"entity_id": "switch.ev", "start": _iso(5), "end": _iso(6)},
            {"entity_id": "switch.ev", "start": "x", "end": _iso(1)},
            "junk",
        ],
        expected_cost_eur="1.25",
    )
    plan = ai_plan.validate_plan(raw, NOW, AMS, LIMITS)
    assert [s.battery for s in plan.slots] == [
        BatteryAction.CHARGE,
        BatteryAction.DISCHARGE,
    ]
    first, second = plan.slots
    assert first.end == second.start
    assert second.end == second.start + timedelta(hours=6)
    assert first.power_w == 3000
    assert second.power_w == 4000
    assert first.heating is HeatingAction.PREHEAT
    assert plan.slot_at(NOW) is first
    assert plan.expected_cost == 1.25
    assert plan.summary == "cheap night"
    assert [w.source for w in plan.loads] == [LoadSource.BATTERY, None, None]
    assert plan.loads[0].end == plan.end
    assert first.as_dict()["heating"] == "preheat"
    assert plan.loads[1].as_dict()["source"] is None


def test_validate_plan_drops_heating_without_heat_pump():
    limits = PlanLimits(timedelta(hours=24), 5000, 5000)
    raw = _raw({"start": _iso(0), "battery": "hold", "heating": "off"})
    plan = ai_plan.validate_plan(raw, NOW, AMS, limits)
    assert plan.slots[0].heating is None
    assert plan.slots[0].as_dict() == {
        "start": HOUR.isoformat(),
        "end": _iso(1),
        "battery": "hold",
        "power_w": None,
        "heating": None,
        "note": "",
    }
    assert not plan.loads


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({}, "no slots"),
        ({"slots": []}, "no slots"),
        ({"slots": ["x"]}, "not an object"),
        ({"slots": [{"battery": "hold"}]}, "no readable start"),
        ({"slots": [{"start": "2026-12-07T13:00", "battery": "x"}]}, "unknown"),
        (
            {
                "slots": [
                    {"start": "2026-12-07T14:00", "battery": "hold", "heating": "x"}
                ]
            },
            "unknown heating",
        ),
        (
            {
                "slots": [
                    {"start": "2026-12-07T14:00", "battery": "hold"},
                    {"start": "2026-12-07T14:00", "battery": "charge"},
                ]
            },
            "same time",
        ),
        (
            {"slots": [{"start": "2026-12-07T18:00", "battery": "hold"}]},
            "current hour",
        ),
    ],
)
def test_validate_plan_refuses(raw, message):
    with pytest.raises(PlanError, match=message):
        ai_plan.validate_plan(raw, NOW, AMS, LIMITS)


# ── Carrying out ─────────────────────────────────────────────────────────


def test_hold_and_self_consume():
    assert ai_plan.battery_command(_slot(BatteryAction.HOLD), _site()).mode == "idle"
    command = ai_plan.battery_command(_slot(BatteryAction.SELF_CONSUME), _site())
    assert (command.mode, command.power_w) == ("self_consume", None)


def test_discharge_limits():
    command = ai_plan.battery_command(_slot(BatteryAction.DISCHARGE, 9000), _site())
    assert (command.mode, command.power_w) == ("discharge", 4000)
    command = ai_plan.battery_command(_slot(BatteryAction.DISCHARGE), _site())
    assert command.power_w == 4000
    command = ai_plan.battery_command(
        _slot(BatteryAction.DISCHARGE), _site(export_allowed=False)
    )
    assert command.decision == "ai_plan_export_not_allowed"
    command = ai_plan.battery_command(_slot(BatteryAction.DISCHARGE), _site(soc=10))
    assert (command.mode, command.decision) == ("idle", "ai_plan_discharge_at_soc_min")
    command = ai_plan.battery_command(
        _slot(BatteryAction.DISCHARGE, 50), _site(max_discharge_w=50)
    )
    assert command.mode == "self_consume"


def test_charge_from_grid_within_import_limit():
    command = ai_plan.battery_command(
        _slot(BatteryAction.CHARGE, 4000), _site(import_limit_w=3000, solar_w=200)
    )
    assert (command.mode, command.power_w, command.decision) == (
        "charge",
        2700,
        "ai_plan_grid_charge",
    )
    command = ai_plan.battery_command(_slot(BatteryAction.CHARGE), _site())
    assert command.power_w == 5000


def test_charge_from_solar_only_without_grid_charging():
    site = _site(grid_charge_allowed=False, solar_w=2500)
    command = ai_plan.battery_command(_slot(BatteryAction.CHARGE, 4000), site)
    assert (command.mode, command.power_w, command.decision) == (
        "charge",
        2000,
        "ai_plan_charge",
    )
    command = ai_plan.battery_command(
        _slot(BatteryAction.CHARGE), _site(grid_charge_allowed=False)
    )
    assert command.decision == "ai_plan_no_charge_power"
    # Grid allowed but solar covers it: plain charge.
    command = ai_plan.battery_command(
        _slot(BatteryAction.CHARGE, 1000), _site(solar_w=3000)
    )
    assert command.decision == "ai_plan_charge"


def test_charge_stops_when_full():
    command = ai_plan.battery_command(_slot(BatteryAction.CHARGE), _site(soc=95))
    assert command.decision == "ai_plan_battery_full"


@pytest.mark.parametrize(
    ("action", "comfort", "expected"),
    [
        (HeatingAction.PREHEAT, 5, 22.0),
        (HeatingAction.NORMAL, 0, 20.5),
        (HeatingAction.ECO, 10, 20.5),
        (HeatingAction.ECO, 5, 19.0),
        (HeatingAction.OFF, 0, 16.0),
        (HeatingAction.OFF, 5, 18.2),
        (HeatingAction.OFF, 10, 20.5),
    ],
)
def test_heating_setpoint(action, comfort, expected):
    assert ai_plan.heating_setpoint(action, 20.5, comfort, 1.5, 16) == expected


def test_heating_setpoint_minimum_above_target():
    assert ai_plan.heating_setpoint(HeatingAction.OFF, 15, 0, 1, 18) == 15
