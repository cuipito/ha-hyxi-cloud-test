"""Tests for explain.py: the reasons per hour, the overview, the AI helper's
summary request and reading its answer."""

import json
from datetime import UTC, datetime, timedelta, timezone

from custom_components.hyxi_cloud_dev import explain
from custom_components.hyxi_cloud_dev import joint_plan as jp
from custom_components.hyxi_cloud_dev.ai_plan import (
    BatteryAction,
    HeatingAction,
    Plan,
    PlanSlot,
)
from custom_components.hyxi_cloud_dev.explain import HourReason, Reason

T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
AMS = timezone(timedelta(hours=1))


def _at(index: int) -> datetime:
    return T0 + timedelta(hours=index)


def _hour(index: int, price: float, export: float = 0.05) -> jp.Hour:
    return jp.Hour(_at(index), _at(index + 1), price, export, base_wh=400)


def _step(index: int, battery: BatteryAction, **extra) -> jp.HourPlan:
    values = {
        "start": _at(index),
        "end": _at(index + 1),
        "battery": battery,
        "battery_w": 0.0,
        "soc_end": 50.0,
        "grid_wh": 0.0,
        "car_wh": 0.0,
        "heating": None,
        "heat_wh": 0.0,
        "marginal_price": 0.2,
        "cost": 0.1,
    }
    return jp.HourPlan(**(values | extra))


def _battery() -> jp.BatterySpec:
    return jp.BatterySpec(10000, 50, 10, 90, 4000, 4000)


def test_battery_reasons_and_the_overview():
    """Charging from the grid, from solar, selling, holding for a dearer
    hour and covering the house each get their reason; the overview adds
    the totals and the cheapest and dearest hours."""
    hours = (
        _hour(0, 0.10),
        _hour(1, 0.12),
        _hour(2, 0.30, export=0.25),
        _hour(3, 0.15),
        _hour(4, 0.40),
        _hour(5, 0.35),
        _hour(6, 0.36),
    )
    steps = (
        _step(0, BatteryAction.CHARGE, battery_w=3000, grid_wh=3400, soc_end=80),
        _step(1, BatteryAction.CHARGE, battery_w=500, grid_wh=-100, soc_end=85),
        _step(2, BatteryAction.DISCHARGE, battery_w=-3000, grid_wh=-2600, soc_end=55),
        _step(3, BatteryAction.HOLD, soc_end=55),
        _step(4, BatteryAction.SELF_CONSUME, soc_end=50),
        # The last hour: nothing dearer follows.
        _step(5, BatteryAction.HOLD, soc_end=50),
        _step(6, BatteryAction.SELF_CONSUME, soc_end=50),
    )
    inputs = jp.PlanInputs(hours, _battery())
    plan = jp.JointPlan(steps, cost=1.0, unmanaged_cost=1.5)
    result = explain.explain(inputs, plan)
    reasons = [[r.reason for r in hour] for hour in result.hours]
    assert reasons == [
        [Reason.GRID_CHARGE],
        [Reason.SOLAR_CHARGE],
        [Reason.SELL],
        [Reason.HOLD],
        [Reason.COVER],
        [Reason.HOLD],
        [],
    ]
    charge, sell, hold = result.hours[0][0], result.hours[2][0], result.hours[3][0]
    assert charge.later_price == 0.40
    assert (sell.price, sell.later_price, sell.later) == (0.25, 0.15, _at(3))
    assert (hold.later_price, hold.later) == (0.40, _at(4))

    overview = result.overview
    assert overview.saving == 0.5
    assert (overview.cheapest, overview.cheapest_price) == (_at(0), 0.10)
    assert (overview.dearest, overview.dearest_price) == (_at(4), 0.40)
    assert overview.grid_charge_kwh == 3.0
    assert overview.grid_charge_price == 0.10
    assert overview.sold_kwh == 2.6
    assert overview.sold_price == 0.25
    text = result.text(AMS)
    assert "Expected cost 1.00 EUR, 0.50 EUR less than without steering." in text
    assert "Cheapest power at 13:00 (0.100 EUR/kWh), dearest at 17:00" in text
    assert "charges 3.0 kWh from the grid" in text
    assert "sells 2.6 kWh at 0.250 EUR/kWh" in text

    assert charge.text(AMS) == (
        "Battery charges from the grid at 0.100 EUR/kWh; "
        "power costs up to 0.400 EUR later"
    )
    assert sell.text(AMS) == (
        "Battery sells at 0.250 EUR/kWh; power costs 0.150 EUR/kWh at 16:00"
    )
    assert (
        hold.text(AMS)
        == "Battery keeps its charge for 17:00, when power costs 0.400 EUR"
    )
    assert result.hours[1][0].text(AMS) == "Battery stores the solar surplus"
    assert result.hours[4][0].text(AMS) == (
        "Battery covers the house instead of buying at 0.400 EUR/kWh"
    )
    assert hold.as_dict(AMS) == {
        "reason": "hold",
        "later_price": 0.4,
        "later": "17:00",
    }


def test_reasons_without_a_later_price():
    assert HourReason(Reason.GRID_CHARGE, price=0.1).text(UTC) == (
        "Battery charges from the grid at 0.100 EUR/kWh"
    )
    assert HourReason(Reason.SELL, price=0.3).text(UTC) == (
        "Battery sells at 0.300 EUR/kWh"
    )
    assert HourReason(Reason.CAR_CHEAP, price=0.1).text(UTC) == (
        "Car charges at 0.100 EUR/kWh"
    )
    assert HourReason(Reason.PREHEAT, price=0.1).text(UTC) == (
        "House preheats at 0.100 EUR/kWh"
    )
    assert HourReason(Reason.LET_COOL).text(UTC) == (
        "Heat pump heats less: power costs ?/kWh"
    )


def test_car_and_heating_reasons():
    """The car charges in a cheap hour before its ready time or on solar;
    the house preheats above the target or may cool below it, by its
    setpoint with a thermal model, else by the heating action."""
    hours = tuple(_hour(i, p) for i, p in enumerate([0.1, 0.2, 0.3, 0.4]))
    car = jp.CarSpec("switch.car", 8000, 7000, 1400, ready_index=2)
    thermal = jp.ThermalSpec(
        indoor=20,
        target=20,
        floor=18,
        top=21,
        loss_base_w=0,
        loss_w_per_c=100,
        capacity_wh_per_c=4000,
        max_heat_w=6000,
        outdoor=(0,) * 4,
        cop=(3,) * 4,
    )
    steps = (
        _step(0, BatteryAction.HOLD, car_wh=7000, grid_wh=7000, setpoint=21.0),
        _step(1, BatteryAction.HOLD, car_wh=1000, grid_wh=-10, setpoint=19.0),
        _step(2, BatteryAction.HOLD, setpoint=20.0),
        _step(3, BatteryAction.HOLD),
    )
    inputs = jp.PlanInputs(
        hours, _battery(), car=car, heat=jp.HeatSpec(5, True, thermal)
    )
    result = explain.explain(inputs, jp.JointPlan(steps, 1.0, 2.0, 8000))
    assert [[r.reason for r in hour] for hour in result.hours] == [
        [Reason.HOLD, Reason.CAR_CHEAP, Reason.PREHEAT],
        [Reason.HOLD, Reason.CAR_SOLAR, Reason.LET_COOL],
        [Reason.HOLD],
        [],
    ]
    car_reason = result.hours[0][1]
    assert car_reason.later == _at(2)
    assert car_reason.text(AMS) == (
        "Car charges at 0.100 EUR/kWh, one of the cheapest hours before 15:00"
    )
    assert result.hours[1][1].text(AMS) == "Car charges on solar power"
    assert result.hours[0][2].text(AMS) == "House preheats to 21.0 °C at 0.100 EUR/kWh"
    assert result.hours[0][2].as_dict(AMS) == {
        "reason": "preheat",
        "price": 0.1,
        "setpoint": 21.0,
    }
    assert result.hours[1][2].text(AMS) == (
        "House may cool to 19.0 °C: power costs 0.200 EUR/kWh"
    )
    overview = result.overview
    assert (overview.car_kwh, overview.preheat_hours, overview.cool_hours) == (
        8.0,
        1,
        1,
    )
    text = result.text(AMS)
    assert "The car gets 8.0 kWh." in text
    assert "The heat pump preheats the house in 1 h and lets it cool in 1 h." in text

    # Without a thermal model, by the heating action; the car's ready time
    # past the plan's end isn't named.
    plain = (
        _step(
            0, BatteryAction.HOLD, heating=HeatingAction.PREHEAT, car_wh=10, grid_wh=10
        ),
        _step(1, BatteryAction.HOLD, heating=HeatingAction.ECO),
        _step(2, BatteryAction.HOLD, heating=HeatingAction.NORMAL),
        _step(3, BatteryAction.HOLD, heating=HeatingAction.OFF),
    )
    far = jp.CarSpec("switch.car", 10, 7000, 1400, ready_index=9)
    result = explain.explain(
        jp.PlanInputs(hours, _battery(), car=far, heat=jp.HeatSpec(5)),
        jp.JointPlan(plain, 1.0, 1.0),
    )
    assert [[r.reason for r in hour][-1:] for hour in result.hours] == [
        [Reason.PREHEAT],
        [Reason.LET_COOL],
        [Reason.HOLD],
        [Reason.LET_COOL],
    ]
    assert result.hours[0][1].later is None


def test_an_empty_plan_says_only_its_cost():
    result = explain.explain(jp.PlanInputs((), _battery()), jp.JointPlan((), 0, 0))
    assert not result.hours
    assert result.text(UTC) == (
        "Expected cost 0.00 EUR, 0.00 EUR less than without steering."
    )
    assert result.overview.as_dict(UTC)["cheapest"] is None


def test_annotate_puts_the_reasons_on_the_slots():
    hours = (_hour(0, 0.10), _hour(1, 0.40))
    steps = (
        _step(0, BatteryAction.CHARGE, battery_w=3000, grid_wh=3000),
        _step(1, BatteryAction.SELF_CONSUME),
    )
    result = explain.explain(
        jp.PlanInputs(hours, _battery()), jp.JointPlan(steps, 0.5, 0.8)
    )
    plan = Plan(
        created=T0,
        slots=(
            PlanSlot(_at(0), _at(1), BatteryAction.CHARGE),
            PlanSlot(_at(1), _at(2), BatteryAction.SELF_CONSUME),
            PlanSlot(_at(2), _at(3), BatteryAction.HOLD),
        ),
    )
    annotated = result.annotate(plan, AMS)
    assert annotated.slots[0].note.startswith("Battery charges from the grid")
    assert annotated.slots[1].note == ""
    assert annotated.slots[2].note == ""
    assert annotated.summary == result.text(AMS)
    assert explain.hour_attributes(result, AMS)[0][0]["reason"] == "grid_charge"


def test_the_summary_request_holds_only_the_facts():
    hours = (_hour(0, 0.10), _hour(1, 0.40))
    steps = (
        _step(0, BatteryAction.CHARGE, battery_w=3000, grid_wh=3000, soc_end=79.6),
        _step(1, BatteryAction.SELF_CONSUME, soc_end=79.6),
    )
    plan = jp.JointPlan(steps, 0.5, 0.8)
    result = explain.explain(jp.PlanInputs(hours, _battery()), plan)
    facts = explain.facts(result, plan, AMS)
    assert facts["hours"] == [
        {
            "start": "13:00",
            "battery": "charge",
            "soc": 80,
            "reasons": [{"reason": "grid_charge", "price": 0.1, "later_price": 0.4}],
        }
    ]
    system, message = explain.summary_request(facts, "nl", "  We work from home. ")
    assert 'language with code "nl"' in system
    assert message.startswith("Notes from the home owner:\nWe work from home.")
    assert json.loads(message.split("EUR/kWh):\n", 1)[1]) == facts
    system, message = explain.summary_request(facts, "")
    assert 'code "en"' in system
    assert not message.startswith("Notes")


def test_plain_text_cleans_a_models_answer():
    assert explain.plain_text(
        "<think>{x}</think>\n## Plan\n- **Charge** at night.\n- Sell at `18:00`."
    ) == ("Plan Charge at night. Sell at 18:00.")
    assert explain.plain_text({"text": "From a task.", "n": 1}) == "From a task."
    assert explain.plain_text({"n": 1}) == ""
    assert explain.plain_text(None) == ""
    assert explain.plain_text("x" * 50, limit=10) == "x" * 9 + "…"
