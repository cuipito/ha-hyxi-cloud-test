"""Tests for the built-in planner (joint_plan.py): the battery's dynamic
programme, the marginal prices, placing the car's charge and the heat
pump's hours, and the plan they make together."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hyxi_cloud_dev import joint_plan as jp
from custom_components.hyxi_cloud_dev.ai_plan import (
    BatteryAction,
    HeatingAction,
    LoadSource,
    LoadWindow,
)

T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
CAR = "switch.wallbox"


def _hours(imports, exports=None, solar=None, base=400.0, heat=None) -> tuple:
    exports = exports or [0.05] * len(imports)
    solar = solar or [0.0] * len(imports)
    heat = heat or [(0.0, 0.0, 0.0)] * len(imports)
    return tuple(
        jp.Hour(
            T0 + timedelta(hours=i),
            T0 + timedelta(hours=i + 1),
            imports[i],
            exports[i],
            solar[i],
            base,
            *heat[i],
        )
        for i in range(len(imports))
    )


def _battery(**extra) -> jp.BatterySpec:
    values = {
        "capacity_wh": 10000,
        "soc": 50,
        "soc_min": 10,
        "soc_max": 90,
        "max_charge_w": 4000,
        "max_discharge_w": 4000,
        "efficiency": 0.9,
        "wear_cost": 0.02,
    }
    return jp.BatterySpec(**(values | extra))


def _step(level=5, battery_wh=0.0, grid_wh=0.0) -> jp._Step:
    return jp._Step(level, battery_wh, grid_wh, 0.0)


# ── The battery ──────────────────────────────────────────────────────────


def test_grid_levels_energy_and_flow_losses():
    grid = jp._Grid.of(_battery())
    assert grid.levels == jp.BATTERY_STEPS + 1
    assert grid.step_wh == pytest.approx(200)
    assert grid.start == 20
    assert grid.soc(grid.start) == pytest.approx(50)
    eta = 0.9**0.5
    assert grid.ac_wh(1) == pytest.approx(200 / eta)
    assert grid.ac_wh(-1) == pytest.approx(-200 * eta)
    # A battery below its minimum starts at the bottom; one without room
    # has a single level.
    assert jp._Grid.of(_battery(soc=5)).start == 0
    flat = jp._Grid.of(_battery(soc_min=90))
    assert (flat.levels, flat.start) == (1, 0)


def test_hour_cost_counts_prices_the_limit_and_wear():
    hour = _hours([0.30], [0.10])[0]
    assert jp._hour_cost(hour, 1000, 0, 0.02, None) == pytest.approx(0.30)
    assert jp._hour_cost(hour, -1000, 0, 0.02, 2000) == pytest.approx(-0.10)
    # 1 kWh over the limit costs the penalty on top; discharging costs wear.
    assert jp._hour_cost(hour, 3000, -1000, 0.02, 2000) == pytest.approx(
        0.90 + jp.OVER_LIMIT_PENALTY + 0.02
    )


def test_moves_respect_grid_charge_and_export_choices():
    grid = jp._Grid.of(_battery())
    hour = _hours([0.3])[0]
    # Without grid charging it only charges from surplus; without export it
    # discharges no more than the house uses.
    assert jp._moves(grid, hour, 400, 20) == range(18, 21)
    assert jp._moves(grid, hour, -1000, 20) == range(20, 25)
    free = jp._Grid.of(_battery(grid_charge=True, export=True))
    moves = jp._moves(free, hour, 400, 20)
    assert (moves.start, moves.stop) == (0, 39)


def test_battery_charges_cheap_and_covers_dear_hours():
    """With grid charging the battery fills in the cheap hour and covers the
    dear ones, cheaper than leaving it be."""
    inputs = jp.PlanInputs(_hours([0.10, 0.40, 0.40, 0.40]), _battery(grid_charge=True))
    plan = jp.solve(inputs)
    assert [h.battery for h in plan.hours] == [
        BatteryAction.CHARGE,
        BatteryAction.SELF_CONSUME,
        BatteryAction.SELF_CONSUME,
        BatteryAction.SELF_CONSUME,
    ]
    assert plan.hours[0].battery_w == pytest.approx(4000, rel=0.1)
    assert plan.cost < plan.unmanaged_cost
    assert plan.saving == pytest.approx(plan.unmanaged_cost - plan.cost)
    assert "Battery charges in 1 h" in plan.summary()


def test_battery_sells_when_the_feed_in_price_pays():
    plan = jp.solve(
        jp.PlanInputs(_hours([0.30, 0.30], [0.80, 0.05]), _battery(export=True))
    )
    assert plan.hours[0].battery is BatteryAction.DISCHARGE
    assert plan.hours[0].battery_w < -1000
    assert "sells in 1 h" in plan.summary().lower()


def test_battery_stores_surplus_and_holds_for_dearer_hours():
    """Solar surplus goes into the battery by itself; with the house's use
    in a cheap hour the battery holds for the dear one; a full battery with
    surplus self-consumes."""
    plan = jp.solve(
        jp.PlanInputs(
            _hours([0.30, 0.05, 0.50], solar=[3000, 0, 0]),
            _battery(soc=50, max_charge_w=10000),
        )
    )
    assert plan.hours[0].battery is BatteryAction.SELF_CONSUME
    assert plan.hours[0].battery_w == 0
    assert plan.hours[1].battery is BatteryAction.HOLD
    assert plan.hours[1].battery_w == 0
    full = jp.solve(jp.PlanInputs(_hours([0.30], solar=[3000]), _battery(soc=90)))
    assert full.hours[0].battery is BatteryAction.SELF_CONSUME


def test_battery_action_for_every_flow():
    """The inverter action that follows each planned flow."""
    act = jp._battery_action
    # Charging beyond the surplus is grid charging.
    assert act(_step(battery_wh=1000), 200, False, 100, 1) is BatteryAction.CHARGE
    # Within a step of the surplus the inverter stores it by itself.
    assert (
        act(_step(battery_wh=950), -1000, False, 100, 1) is BatteryAction.SELF_CONSUME
    )
    # Storing well under the surplus sells the rest.
    assert act(_step(battery_wh=500), -1000, False, 100, 1) is BatteryAction.CHARGE
    # Discharging beyond the use sells; within it covers the house.
    assert act(_step(battery_wh=-1000), 400, False, 100, 1) is BatteryAction.DISCHARGE
    assert act(_step(battery_wh=-300), 400, False, 100, 1) is BatteryAction.SELF_CONSUME
    assert act(_step(), 400, False, 100, 1) is BatteryAction.HOLD
    assert act(_step(), -400, True, 100, 1) is BatteryAction.SELF_CONSUME
    assert act(_step(), -400, False, 100, 1) is BatteryAction.HOLD


def test_battery_power_follows_the_flow_or_the_use():
    power = jp._battery_power
    assert power(BatteryAction.SELF_CONSUME, _step(battery_wh=500), -600, 1) == 0
    assert power(BatteryAction.SELF_CONSUME, _step(battery_wh=-400), 400, 1) == 0
    # A capped discharge for a big load keeps its planned power.
    assert power(BatteryAction.SELF_CONSUME, _step(battery_wh=-400), 8000, 0.5) == -800
    assert power(BatteryAction.HOLD, _step(battery_wh=-10), 400, 1) == 0
    assert power(BatteryAction.CHARGE, _step(battery_wh=1000), 0, 0.5) == 2000


# ── Marginal prices ──────────────────────────────────────────────────────


def test_marginal_prices_take_the_cheapest_supply():
    inputs = jp.PlanInputs(
        _hours([0.30, 0.30, 0.30, 0.30], [0.05, 0.05, 0.05, 0.05]),
        _battery(grid_charge=True, export=True, max_discharge_w=1000),
        import_limit_w=1000,
    )
    value = [[0.0, -0.1, -0.2] for _ in range(5)]
    path = [
        # Selling: one more kWh costs the feed-in price.
        jp._Step(1, 0, -500, 0),
        # At the import limit: the penalty, unless the battery can cover it.
        jp._Step(0, 0, 1000, 0),
        # Charging: charging less costs the stored kWh's worth after losses.
        jp._Step(1, 500, 600, 0),
        # Discharging at its top power: the grid.
        jp._Step(1, -1000, 200, 0),
    ]
    prices = jp._marginal_prices(inputs, value, path)
    eta = 0.9**0.5
    worth = 0.1 / jp._Grid.of(inputs.battery).step_wh * 1000
    assert prices[0] == pytest.approx(0.05)
    assert prices[1] == pytest.approx(0.30 + jp.OVER_LIMIT_PENALTY)
    assert prices[2] == pytest.approx(min(0.30, worth * eta))
    assert prices[3] == pytest.approx(0.30)


def test_marginal_price_of_a_battery_with_room_to_discharge():
    inputs = jp.PlanInputs(_hours([5.0]), _battery())
    value = [[0.0, 0.0], [0.0, -0.01]]
    prices = jp._marginal_prices(inputs, value, [jp._Step(1, 0, 400, 0)])
    worth = 0.01 / jp._Grid.of(inputs.battery).step_wh * 1000
    assert prices[0] == pytest.approx(worth / 0.9**0.5 + 0.02)


def test_end_value_of_stored_energy():
    assert jp.end_value(jp.PlanInputs((), _battery())) == 0
    inputs = jp.PlanInputs(_hours([0.30, 0.10], [0.25, 0.25]), _battery())
    assert jp.end_value(inputs) == pytest.approx(0.25)


# ── The car and the heat pump ────────────────────────────────────────────


def test_car_charges_in_the_cheapest_hours_before_it_is_ready():
    hours = _hours([0.40, 0.10, 0.20, 0.05])
    inputs = jp.PlanInputs(
        hours,
        _battery(),
        car=jp.CarSpec(CAR, need_wh=10000, top_w=7000, min_w=4000, ready_index=3),
    )
    path = [_step() for _ in hours]
    energy, short = jp._car_hours(inputs, path, [400] * 4)
    # The 0.05 hour is after the ready time; the 0.10 hour first, then the
    # rest at the 4 kW minimum in the 0.20 hour.
    assert energy == [0, 7000, 4000, 0]
    assert short == 0


def test_car_uses_solar_the_battery_plan_sells_and_the_import_limit():
    hours = _hours([0.30, 0.30, 0.30], [0.05, 0.05, 0.05], solar=[6000, 0, 0])
    inputs = jp.PlanInputs(
        hours,
        _battery(),
        car=jp.CarSpec(CAR, need_wh=30000, top_w=7000, min_w=4000, ready_index=0),
        import_limit_w=5000,
    )
    path = [_step(grid_wh=-5000), _step(), _step()]
    energy, short = jp._car_hours(inputs, path, [400, 400, 1500])
    # The sunny hour first (cheapest), up to the limit beside the house;
    # the last hour has room for less than the minimum.
    assert energy == [7000, 4600, 0]
    assert short == pytest.approx(30000 - 11600)
    assert jp._car_hours(jp.PlanInputs(hours, _battery()), path, [0] * 3) == (
        [0, 0, 0],
        0,
    )


def test_heat_pump_heats_in_free_and_cheap_hours():
    heat = [(500.0, 1500.0, 2000.0)] * 4
    hours = _hours([0.30, 0.10, 0.40, 0.20], heat=heat)
    path = [_step(grid_wh=-100), _step(), _step(), _step()]
    prices = [0.05, 0.10, 0.40, 0.20]
    inputs = jp.PlanInputs(hours, _battery(), heat=jp.HeatSpec(comfort=5))
    planned = jp._heat_hours(inputs, prices, path)
    energy, actions = planned.energy, planned.actions
    # Comfort 5 heats to the target in the cheapest half of the hours.
    assert actions == [
        HeatingAction.PREHEAT,
        HeatingAction.NORMAL,
        HeatingAction.ECO,
        HeatingAction.ECO,
    ]
    assert energy == [2000, 1500, 500, 500]
    # Cost first: only free hours, and no preheating there.
    inputs = jp.PlanInputs(hours, _battery(), heat=jp.HeatSpec(comfort=0))
    actions = jp._heat_hours(inputs, prices, path).actions
    assert actions[0] is HeatingAction.NORMAL
    assert actions[1:] == [HeatingAction.ECO] * 3
    # Without a heat pump the floor's use, no actions.
    none = jp._heat_hours(jp.PlanInputs(hours, _battery()), prices, path)
    assert none.energy == [500, 500, 500, 500]
    assert none.actions == [None] * 4
    assert none.setpoints == none.indoor == [None] * 4


def _thermal(n, outdoor=0.0, cop=3.0, **extra) -> jp.ThermalSpec:
    """A house losing 200 W + 100 W/°C, storing 4 kWh/°C (40 h), with a
    heat pump giving up to 6 kW of heat."""
    values = {
        "indoor": 20.0,
        "target": 20.0,
        "floor": 18.0,
        "top": 21.5,
        "loss_base_w": 200.0,
        "loss_w_per_c": 100.0,
        "capacity_wh_per_c": 4000.0,
        "max_heat_w": 6000.0,
        "outdoor": (outdoor,) * n,
        "cop": (cop,) * n,
    }
    return jp.ThermalSpec(**(values | extra))


def _thermal_plan(prices, comfort=5.0, preheat=True, **extra) -> jp._HeatPlan:
    thermal = _thermal(len(prices), **extra)
    inputs = jp.PlanInputs(
        _hours(prices), _battery(), heat=jp.HeatSpec(comfort, preheat, thermal)
    )
    return jp._heat_hours(inputs, prices, [_step()] * len(prices))


def test_thermal_loss_never_below_zero():
    thermal = _thermal(1, outdoor=30.0)
    assert thermal.loss_w(20.0, 0) == 0.0
    assert _thermal(1).loss_w(20.0, 0) == pytest.approx(2200)


def test_house_stores_heat_in_cheap_hours_for_the_dear_ones():
    """Cheap hours before dear ones: the house is heated above the target
    and coasts through the dear hours without the heat pump."""
    prices = [0.05, 0.05, 0.60, 0.60, 0.60, 0.10]
    plan = _thermal_plan(prices)
    assert plan.actions[0] is HeatingAction.PREHEAT
    assert max(plan.indoor[:2]) > 21.0
    assert plan.energy[2] < plan.energy[0] / 4
    assert HeatingAction.OFF in plan.actions[2:5]
    assert HeatingAction.NORMAL not in plan.actions[:2]
    assert all(t >= 18.0 for t in plan.indoor)
    assert all(t == round(t * 2) / 2 for t in plan.setpoints)
    # Flat prices: the target held all along, never preheated.
    flat = _thermal_plan([0.30] * 4)
    assert flat.actions == [HeatingAction.NORMAL] * 4
    assert flat.indoor == [20.0] * 4
    assert sum(flat.energy) == pytest.approx(4 * 2200 / 3)


def test_house_coasts_below_the_target_by_the_comfort_setting():
    """Cost first lets the house cool towards the floor in dear hours;
    comfort first keeps the target. Without preheating it never goes above
    the target."""
    prices = [0.60] * 6 + [0.05]
    cost = _thermal_plan(prices, comfort=0.0)
    assert min(cost.indoor) < 19.0
    assert HeatingAction.ECO in cost.actions or HeatingAction.OFF in cost.actions
    comfort = _thermal_plan(prices, comfort=10.0)
    assert min(comfort.indoor) >= 20.0 - jp.SETPOINT_TOLERANCE_C
    flat = _thermal_plan([0.05, 0.05, 0.60, 0.60], preheat=False)
    assert max(flat.indoor) <= 20.0


def test_house_heats_flat_out_when_it_cannot_hold():
    """Too cold for the heat pump to hold even the floor: flat out, and
    the temperature it starts at."""
    plan = _thermal_plan([0.30] * 2, indoor=17.0, max_heat_w=500.0)
    assert plan.energy == pytest.approx([500 / 3, 500 / 3])
    assert plan.indoor[0] == pytest.approx(17.0)
    # A warm house above the top coasts down to it.
    warm = _thermal_plan([0.30] * 3, indoor=23.0)
    assert warm.indoor[0] < 23.0
    assert warm.actions[0] is HeatingAction.OFF
    assert warm.energy[0] < 2200 / 3 / 4


def test_comfort_penalty_grows_with_the_comfort_level():
    thermal = _thermal(2)
    prices = [0.30, 0.30]
    low = jp.comfort_penalty(jp.HeatSpec(1.0), thermal, prices)
    high = jp.comfort_penalty(jp.HeatSpec(10.0), thermal, prices)
    assert jp.comfort_penalty(jp.HeatSpec(0.0), thermal, prices) == 0.0
    assert 0 < low < high
    assert high == pytest.approx(3 * 10 / 0.5 * 0.30 * 0.1 / 3)


def test_thermal_plan_hours_carry_setpoints():
    prices = [0.05, 0.60]
    thermal = _thermal(2)
    plan = jp.solve(
        jp.PlanInputs(_hours(prices), _battery(), heat=jp.HeatSpec(5.0, True, thermal))
    )
    first = plan.hours[0]
    assert first.setpoint is not None and first.indoor is not None
    assert first.as_dict()["setpoint"] == first.setpoint
    slots = plan.as_plan(T0).slots
    assert slots[0].setpoint_c == first.setpoint
    assert slots[0].as_dict()["setpoint"] == first.setpoint


# ── The plan ─────────────────────────────────────────────────────────────


def test_battery_car_and_heat_pump_planned_together():
    """The car charges in the night's cheapest hours with solar left over
    first, the heat pump heats in cheap hours, and the plan beats not
    steering."""
    imports = [0.35, 0.30, 0.38, 0.40, 0.22, 0.18, 0.17, 0.25]
    solar = [3000, 2000, 0, 0, 0, 0, 0, 0]
    heat = [(300.0, 1000.0, 1400.0)] * 8
    inputs = jp.PlanInputs(
        _hours(imports, [p - 0.15 for p in imports], solar, heat=heat),
        _battery(grid_charge=True),
        car=jp.CarSpec(CAR, need_wh=14000, top_w=7000, min_w=4000, ready_index=8),
        heat=jp.HeatSpec(comfort=5),
        import_limit_w=11000,
    )
    plan = jp.solve(inputs)
    assert plan.car_planned_wh == 14000
    assert plan.car_short_wh == 0
    car_hours = [h.start.hour - 12 for h in plan.hours if h.car_wh]
    assert car_hours == [5, 6]
    assert plan.loads == (
        LoadWindow(
            CAR, T0 + timedelta(hours=5), T0 + timedelta(hours=7), LoadSource.GRID
        ),
    )
    heating = [h.heating for h in plan.hours]
    assert HeatingAction.ECO in heating
    assert heating.count(HeatingAction.ECO) < 8
    assert plan.cost < plan.unmanaged_cost
    assert "car charges in 2 h" in plan.summary()

    slots = plan.as_plan(T0)
    assert slots.created == T0
    assert slots.expected_cost == round(plan.cost, 2)
    assert slots.loads == plan.loads
    assert [s.heating for s in slots.slots] == heating
    row = plan.hours[0].as_dict()
    assert row["start"] == T0.isoformat()
    assert set(row) == {
        "start",
        "battery",
        "battery_w",
        "soc",
        "grid_kwh",
        "car_kwh",
        "heating",
        "heat_kwh",
        "marginal_price",
        "cost",
        "setpoint",
        "indoor",
        "house_kwh",
        "solar_kwh",
    }
    assert row["house_kwh"] == 0.4


def test_plan_slots_carry_the_power_and_a_discharge_cap():
    created = T0
    hour = jp.HourPlan(
        T0,
        T0 + timedelta(hours=1),
        BatteryAction.CHARGE,
        2000,
        60,
        0,
        0,
        None,
        0,
        0.1,
        0,
    )
    capped = jp.HourPlan(
        T0 + timedelta(hours=1),
        T0 + timedelta(hours=2),
        BatteryAction.SELF_CONSUME,
        -600,
        55,
        0,
        7000,
        None,
        0,
        0.1,
        0,
    )
    idle = jp.HourPlan(
        T0 + timedelta(hours=2),
        T0 + timedelta(hours=3),
        BatteryAction.HOLD,
        10,
        55,
        0,
        0,
        None,
        0,
        0.1,
        0,
    )
    plan = jp.JointPlan((hour, capped, idle), 1.0, 1.0).as_plan(created)
    assert [(s.power_w, s.discharge_cap_w) for s in plan.slots] == [
        (2000, None),
        (None, 600),
        (None, None),
    ]
    assert (
        plan.summary
        == "Expected cost 1.00 EUR, 0.00 EUR less than without steering. Battery charges in 1 h, car charges in 1 h."
    )


def test_solar_car_window_and_plain_summary():
    """A car charged from solar the battery doesn't need gets a solar
    window; a plan doing nothing special says only its cost."""
    hours = _hours([0.30, 0.30], [0.05, 0.05], solar=[9000, 0])
    plan = jp.solve(
        jp.PlanInputs(
            hours,
            _battery(soc=90),
            car=jp.CarSpec(CAR, need_wh=5000, top_w=7000, min_w=1400, ready_index=2),
        )
    )
    assert plan.loads[0].source is LoadSource.SOLAR
    quiet = jp.solve(jp.PlanInputs(_hours([0.3, 0.3]), _battery()))
    assert quiet.summary().endswith("without steering.")


def test_no_hours_no_plan():
    plan = jp.solve(jp.PlanInputs((), _battery()))
    assert not plan.hours
    assert plan.cost == 0


def test_unmanaged_cost_charges_the_car_now_and_heats_to_target():
    heat = [(0.0, 1000.0, 1000.0)] * 2
    inputs = jp.PlanInputs(
        _hours([0.30, 0.10], [0.0, 0.0], solar=[2000, 0], heat=heat),
        _battery(soc=10),
        car=jp.CarSpec(CAR, need_wh=7000, top_w=7000, min_w=1400, ready_index=2),
        heat=jp.HeatSpec(5),
    )
    # Hour 0: 400 + 1000 + 7000 - 2000 = 6400 Wh bought at 0.30, the
    # battery empty. Hour 1: 1400 Wh at 0.10.
    assert jp.unmanaged_cost(inputs) == pytest.approx(6.4 * 0.30 + 1.4 * 0.10)
    sunny = jp.PlanInputs(_hours([0.30, 0.30], [0.0, 0.0], solar=[2000, 0]), _battery())
    # The surplus is stored and covers the next hour.
    assert jp.unmanaged_cost(sunny) < 0


def test_merge_joins_back_to_back_windows_of_one_source():
    t = [T0 + timedelta(hours=i) for i in range(4)]
    windows = [
        LoadWindow(CAR, t[0], t[1], LoadSource.SOLAR),
        LoadWindow(CAR, t[1], t[2], LoadSource.SOLAR),
        LoadWindow(CAR, t[2], t[3], LoadSource.GRID),
    ]
    assert jp._merge(windows) == [
        LoadWindow(CAR, t[0], t[2], LoadSource.SOLAR),
        LoadWindow(CAR, t[2], t[3], LoadSource.GRID),
    ]


def test_rounds_stop_when_the_loads_keep_moving(monkeypatch):
    """When the car's and heat pump's hours don't settle, planning stops
    after ROUNDS rounds with the last."""
    calls = []
    real = jp._car_hours

    def moving(inputs, path, other):
        calls.append(1)
        energy, short = real(inputs, path, other)
        energy[len(calls) % 2] += 1
        return energy, short

    monkeypatch.setattr(jp, "_car_hours", moving)
    jp.solve(
        jp.PlanInputs(
            _hours([0.3, 0.2]),
            _battery(),
            car=jp.CarSpec(CAR, 1000, 7000, 1000, 2),
        )
    )
    assert len(calls) == jp.ROUNDS
