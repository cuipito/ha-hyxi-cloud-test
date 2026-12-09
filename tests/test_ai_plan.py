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
    ("level", "texts"),
    [
        (10, ["temperature 100% and the energy cost 0%", "even at high prices"]),
        (
            0,
            [
                "temperature 0% and the energy cost 100%",
                "only heat when the energy is free",
            ],
        ),
        (5, ["is 5/10", "50%", "max_heating_price_eur_kwh", "comfort_floor_c"]),
    ],
)
def test_comfort_guidance(level, texts):
    guidance = ai_plan.comfort_guidance(level).lower()
    for text in texts:
        assert text.lower() in guidance


def test_comfort_level_reads_the_slider_by_its_comfort_end(monkeypatch):
    # The slider puts comfort first at 0.
    assert ai_plan.comfort_level(0) == 10
    assert ai_plan.comfort_level(3) == 7
    assert ai_plan.comfort_level(12) == 0
    monkeypatch.setattr(ai_plan, "SLIDER_COMFORT_END", ai_plan.COMFORT_MAX)
    assert ai_plan.comfort_level(3) == 3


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
    assert "Comfort versus cost is 7/10" in system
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
    # In the request's time zone when given.
    plus_one = timezone(timedelta(hours=1))
    local = ai_plan.hourly_prices(quarters[:4], [], NOW, timedelta(hours=1), plus_one)
    assert local == [
        {
            "start": HOUR.astimezone(plus_one).isoformat(),
            "import": 0.115,
            "export": None,
        }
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
    # A reasoning model's thinking, braces included, comes before the answer.
    thinking = '<think>Maybe {"a": 0}? No.</think>\n{"a": 3}'
    assert ai_plan.extract_json(thinking) == {"a": 3}
    assert ai_plan.extract_json('<Thinking>{x}</Thinking>```json\n{"a": 4}```') == {
        "a": 4
    }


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
    settings = ai_plan.HeatingSettings(20.5, 16, comfort, 1.5)
    assert ai_plan.heating_setpoint(action, settings) == expected


@pytest.mark.parametrize("comfort", [0, 3, 7, 10])
def test_hours_not_worth_heating_get_the_comfort_floor(comfort):
    floor = ai_plan.comfort_floor(20, 16, comfort)
    setpoint = ai_plan.heating_setpoint(
        HeatingAction.PREHEAT,
        ai_plan.HeatingSettings(20, 16, comfort, 1.5),
        affordable=False,
    )
    assert setpoint == round(floor, 1)
    assert floor == 20 - 4 * (10 - comfort) / 10


@pytest.mark.parametrize(
    ("comfort", "expected"),
    [(10, None), (0, 0.0), (5, 0.25), (1, 0.10), (9, 0.45), (2.5, 0.15)],
)
def test_max_heating_price_ranks_the_cheapest_hours(comfort, expected):
    # Ten hours; comfort c allows the cheapest c of them.
    prices = [0.45, 0.10, 0.30, 0.20, 0.25, 0.40, 0.15, 0.35, 0.50, 0.10]
    assert ai_plan.max_heating_price(prices, comfort) == expected


def test_max_heating_price_without_prices():
    assert ai_plan.max_heating_price([], 5) is None
    assert ai_plan.max_heating_price([], 0) == 0.0


@pytest.mark.parametrize(
    ("price", "max_price", "free", "expected"),
    [
        (0.40, 0.25, True, True),
        (0.40, None, False, True),
        (0.20, 0.25, False, True),
        (0.30, 0.25, False, False),
        (None, 0.0, False, False),
    ],
)
def test_heating_affordable(price, max_price, free, expected):
    assert ai_plan.heating_affordable(price, max_price, free) is expected


def test_heating_setpoint_minimum_above_target():
    settings = ai_plan.HeatingSettings(15, 18, 0, 1)
    assert ai_plan.heating_setpoint(HeatingAction.OFF, settings) == 15


def test_a_discharge_cap_covers_only_part_of_a_big_load():
    """The built-in planner's capped self-consume discharges at the cap
    while the house uses more, holds for a cap too small to send, and is a
    plain self-consume once the use is within the cap or at soc_min."""
    slot = PlanSlot(
        HOUR,
        HOUR + timedelta(hours=1),
        BatteryAction.SELF_CONSUME,
        None,
        discharge_cap_w=800,
    )
    big = _site(home_load_w=8000)
    assert ai_plan.battery_command(slot, big) == ai_plan.BatteryCommand(
        "discharge", 800, "ai_plan_partial_discharge"
    )
    tiny = PlanSlot(
        HOUR,
        HOUR + timedelta(hours=1),
        BatteryAction.SELF_CONSUME,
        None,
        discharge_cap_w=60,
    )
    assert ai_plan.battery_command(tiny, big).mode == "idle"
    assert ai_plan.battery_command(slot, _site(home_load_w=850)).mode == "self_consume"
    assert ai_plan.battery_command(slot, _site(home_load_w=8000, soc=10)).mode == (
        "self_consume"
    )
    assert slot.as_dict()["discharge_cap_w"] == 800
    assert "discharge_cap_w" not in _slot(BatteryAction.HOLD).as_dict()
