"""Tests for comfort_preview: what every slider position would do."""

from datetime import datetime

import pytest

from custom_components.hyxi_cloud_dev import comfort_preview


def test_heating_levels_run_from_comfort_to_cost():
    prices = [0.30, 0.10, 0.20, -0.01]
    levels = comfort_preview.heating_levels(
        prices, comfort_preview.HeatingInputs(21, 17, 2000)
    )
    assert [level["setting"] for level in levels] == list(range(11))
    comfort, balanced, cost = levels[0], levels[5], levels[10]
    assert comfort["heat"] == [1, 1, 1, 1]
    assert comfort["floor"] == 21
    assert comfort["max_price"] is None
    assert comfort["hours"] == 4
    assert comfort["kwh"] == 8.0
    assert comfort["cost"] == pytest.approx(2 * (0.30 + 0.10 + 0.20 - 0.01))
    # The cheapest half, and halfway down to the minimum.
    assert balanced["heat"] == [0, 1, 0, 1]
    assert balanced["floor"] == 19
    assert balanced["max_price"] == 0.10
    assert cost["heat"] == [0, 0, 0, 1]
    assert cost["floor"] == 17
    assert cost["max_price"] == 0.0
    assert cost["cost"] == -0.02
    # Every step towards cost heats in no more hours.
    hours = [level["hours"] for level in levels]
    assert hours == sorted(hours, reverse=True)


def test_heating_levels_without_prices():
    levels = comfort_preview.heating_levels(
        [], comfort_preview.HeatingInputs(20, 18, 1000)
    )
    assert all(level["heat"] == [] for level in levels)
    assert levels[10]["cost"] == 0


def test_ev_levels_scale_the_grid_allowance():
    levels = comfort_preview.ev_levels([0.2, 0.4], 11000, lambda level: 1100 * level)
    assert levels[0] == {
        "setting": 0,
        "allowance_w": 0,
        "share": 0.0,
        "cost_per_hour": 0.0,
        "max_cost_per_hour": 0.0,
    }
    assert levels[10]["share"] == 1.0
    assert levels[10]["cost_per_hour"] == pytest.approx(11 * 0.3)
    assert levels[10]["max_cost_per_hour"] == pytest.approx(11 * 0.4)


def test_ev_levels_without_prices_or_power():
    levels = comfort_preview.ev_levels([], 0, lambda level: 0.0)
    assert levels[5]["share"] == 0.0
    assert levels[5]["cost_per_hour"] == 0.0


def test_hours():
    rows = [{"start": "2026-12-08T16:00:00+01:00", "import": 0.2, "export": None}]
    assert comfort_preview.hours(rows) == [
        {"start": "2026-12-08T16:00:00+01:00", "price": 0.2, "feed_in": None}
    ]


def test_usage_profile_averages_each_hour_of_the_day():
    rows = [
        (datetime(2026, 12, 6, 7), 1000.0),
        (datetime(2026, 12, 7, 7), 2000.0),
        (datetime(2026, 12, 7, 8), 500.0),
    ]
    assert comfort_preview.usage_profile(rows) == {7: 1.5, 8: 0.5}


def test_guessed_usage_needs_every_coming_hour():
    starts = [datetime(2026, 12, 8, 7), datetime(2026, 12, 8, 8)]
    assert comfort_preview.guessed_usage(starts, {7: 1.5, 8: 0.5}) == [1.5, 0.5]
    assert comfort_preview.guessed_usage(starts, {7: 1.5}) is None
    assert comfort_preview.guessed_usage([], {7: 1.5}) is None


def test_heating_levels_cost_the_guessed_use():
    levels = comfort_preview.heating_levels(
        [0.3, 0.1], comfort_preview.HeatingInputs(21, 17, 2000, [1.5, 0.5])
    )
    assert levels[0]["kwh"] == 2.0
    assert levels[0]["cost"] == pytest.approx(0.5)
    # Cost first heats only in free hours, and there are none here.
    assert levels[10]["kwh"] == 0
    assert levels[5]["kwh"] == 0.5


def test_best_windows_find_the_cheapest_run_of_hours():
    prices = [0.3, 0.1, 0.2, 0.05, 0.4]
    windows = comfort_preview.best_windows(prices, 11000)
    assert [window["hours"] for window in windows] == [1, 2, 3, 4, 5]
    assert windows[0] == {
        "hours": 1,
        "start": 3,
        "average": 0.05,
        "kwh": 11.0,
        "cost": 0.55,
        "now_cost": 3.3,
        "saving": 2.75,
    }
    # 0.1 + 0.2 + 0.05 beats the rest; 0.2 + 0.05 is the cheapest pair.
    assert windows[1]["start"] == 2
    assert windows[2]["start"] == 1
    assert windows[2]["average"] == pytest.approx(0.1167, abs=1e-4)


def test_best_windows_stop_at_eight_hours_and_take_the_earliest():
    windows = comfort_preview.best_windows([0.2] * 12, 3680)
    assert len(windows) == comfort_preview.EV_MAX_HOURS
    assert all(window["start"] == 0 for window in windows)
    assert not comfort_preview.best_windows([], 3680)


def _samples(base, slope, gaps, indoor=20.0, cop=None):
    return [(base + slope * gap, indoor, indoor - gap, cop) for gap in gaps]


def test_fit_line_and_its_limits():
    line = comfort_preview.fit_line([(x, 3 + 2 * x) for x in range(30)])
    assert (line.base, line.slope, line.r2) == pytest.approx((3, 2, 1))
    assert line.at(10) == pytest.approx(23)
    assert comfort_preview.fit_line([(x, x) for x in range(10)]) is None
    assert comfort_preview.fit_line([(5.0, x) for x in range(30)]) is None
    flat = comfort_preview.fit_line([(x, 4.0) for x in range(30)])
    assert flat.slope == 0
    assert flat.r2 == 0


def test_fit_usage_on_electric_power():
    model = comfort_preview.fit_usage(_samples(300, 80, range(30)))
    assert model.cop is None
    assert model.demand.base == pytest.approx(300)
    assert model.demand.slope == pytest.approx(80)
    assert model.hours == 30
    assert model.kwh(20, 10) == pytest.approx(1.1)
    assert model.cop_at(5) is None
    assert model.as_dict() == {
        "basis": "electric",
        "base_w": 300,
        "w_per_degree": 80.0,
        "hours": 30,
        "r2": 1.0,
        "cop": None,
    }
    # Never a negative use.
    negative = comfort_preview.UsageModel(comfort_preview.Line(-500, 10, 0.5), 30)
    assert negative.kwh(20, 10) == 0


def test_fit_usage_needs_a_heating_response():
    assert comfort_preview.fit_usage(_samples(300, 80, range(10))) is None
    assert comfort_preview.fit_usage(_samples(300, -20, range(30))) is None


def test_fit_usage_with_cop_splits_heat_demand_and_cop():
    # The house needs 100 W of heat per degree of gap; the COP is 3 at 0 °C
    # and rises 0.1 per degree outside.
    samples = []
    for outdoor in range(-5, 15):
        for indoor in (19.0, 21.0):
            cop = 3 + 0.1 * outdoor
            samples.append((100 * (indoor - outdoor) / cop, indoor, outdoor, cop))
    model = comfort_preview.fit_usage(samples)
    assert model.cop is not None
    assert model.demand.slope == pytest.approx(100)
    assert model.demand.base == pytest.approx(0, abs=1e-6)
    assert model.cop_at(0) == pytest.approx(3)
    # Colder: more heat needed and a lower COP.
    assert model.kwh(20, 0) == pytest.approx(2.0 / 3)
    assert model.kwh(20, -10) == pytest.approx(3.0 / 2)
    data = model.as_dict()
    assert data["basis"] == "heat"
    assert data["cop"] == {"at_0": 3.0, "at_7": 3.7, "per_degree": 0.1, "r2": 1.0}


def test_fit_usage_with_a_steady_outdoor_temperature_takes_the_average_cop():
    samples = [
        (100 * (indoor - 5) / 3.5, indoor, 5.0, 3.5)
        for indoor in [18.0, 19.0, 20.0, 21.0, 22.0] * 6
    ]
    model = comfort_preview.fit_usage(samples)
    assert model.cop.slope == 0
    assert model.cop_at(-10) == pytest.approx(3.5)


def test_fit_usage_ignores_idle_hours_for_the_cop():
    # Too few hours ran with a COP: fitted on the electric power instead.
    samples = _samples(300, 80, range(30), cop=0.0)
    assert comfort_preview.fit_usage(samples).cop is None


def test_heating_levels_from_the_model_cost_every_hour():
    model = comfort_preview.UsageModel(comfort_preview.Line(200, 100, 0.9), 48)
    levels = comfort_preview.heating_levels(
        [0.3, 0.1],
        comfort_preview.HeatingInputs(21, 17, 2000, model=model, outdoor=[1, 11]),
    )
    comfort, balanced, cost = levels[0], levels[5], levels[10]
    assert comfort["usage"] == [2.2, 1.2]
    assert comfort["kwh"] == 3.4
    # Comfort first heats like no steering at all: it saves nothing.
    assert comfort["saving"] == 0
    assert cost["saving"] == pytest.approx(0.3 * 0.4 + 0.1 * 0.4)
    assert comfort["cost"] == pytest.approx(0.3 * 2.2 + 0.1 * 1.2)
    # Halfway: the dear hour keeps the 19 °C floor.
    assert balanced["usage"] == [2.0, 1.2]
    assert cost["usage"] == [1.8, 0.8]
    # Without an outdoor temperature for every hour, the model isn't used.
    fallback = comfort_preview.heating_levels(
        [0.3, 0.1],
        comfort_preview.HeatingInputs(21, 17, 2000, model=model, outdoor=[1]),
    )
    assert "usage" not in fallback[0]


def test_battery_hours_add_up_per_hour():
    starts = [datetime(2026, 12, 8, 1), datetime(2026, 12, 8, 2)]
    battery = comfort_preview.battery_hours(
        starts,
        [
            (datetime(2026, 12, 8, 1), "charge", 1.0, 0.10),
            (datetime(2026, 12, 8, 1, 15), "charge", 1.0, 0.12),
            (datetime(2026, 12, 8, 2, 30), "export", 2.0, 0.40),
            # Outside the coming hours, or nothing.
            (datetime(2026, 12, 8, 5), "export", 2.0, 0.40),
            (datetime(2026, 12, 8, 2), "charge", 0.0, 0.40),
        ],
    )
    assert battery == {
        "hours": [
            {"index": 0, "action": "charge", "kwh": 2.0, "amount": 0.22},
            {"index": 1, "action": "export", "kwh": 2.0, "amount": 0.8},
        ],
        "charge_kwh": 2.0,
        "charge_cost": 0.22,
        "export_kwh": 2.0,
        "export_earnings": 0.8,
        "net": 0.58,
    }


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        ("50", "%", 30.0),
        ("12.5", "kWh", 12.5),
        ("12500", "Wh", 12.5),
        # Held to the battery's capacity.
        ("120", "%", 60.0),
        ("-3", "kWh", 0.0),
        # Unreadable.
        ("unavailable", "%", None),
        (None, "%", None),
        ("50", "km", None),
        ("50", None, None),
    ],
)
def test_car_level_kwh(value, unit, expected):
    assert comfort_preview.car_level_kwh(value, unit, 60.0) == expected


def test_car_charge_picks_the_cheapest_hours_for_the_need():
    car = comfort_preview.CarBattery(capacity_kwh=50, level_kwh=20, target_pct=80)
    assert car.need_kwh == 20
    charge = comfort_preview.car_charge([0.3, 0.1, 0.2, 0.4], 10000, car)
    grid = 20 / comfort_preview.EV_CHARGE_EFFICIENCY
    assert charge == {
        "capacity_kwh": 50,
        "level_kwh": 20,
        "soc": 40,
        "target": 80,
        "need_kwh": 20,
        "grid_kwh": round(grid, 1),
        "window": {
            "hours": 3,
            "start": 0,
            "average": 0.2,
            "kwh": round(grid, 1),
            "fits": True,
            "cost": round(grid / 3 * 0.6, 2),
            "now_cost": round(grid / 3 * 0.6, 2),
            "saving": 0,
        },
    }


def test_car_charge_that_does_not_fit_or_isnt_needed():
    car = comfort_preview.CarBattery(capacity_kwh=80, level_kwh=0, target_pct=100)
    # 88.9 kWh from the grid doesn't fit in two hours at 11 kW.
    assert comfort_preview.car_charge([0.3, 0.1], 11000, car)["window"] == {
        "hours": 2,
        "start": 0,
        "average": 0.2,
        "kwh": 88.9,
        "fits": False,
        "cost": 17.78,
        "now_cost": 17.78,
        "saving": 0,
    }
    full = comfort_preview.CarBattery(capacity_kwh=80, level_kwh=70, target_pct=80)
    assert full.need_kwh == 0
    assert comfort_preview.car_charge([0.3], 11000, full)["window"] is None
    assert comfort_preview.car_charge([], 11000, car)["window"] is None
