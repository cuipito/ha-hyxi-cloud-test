"""Tests for comfort_preview: what every slider position would do."""

from datetime import datetime

import pytest

from custom_components.hyxi_cloud_dev import comfort_preview


def test_heating_levels_run_from_comfort_to_cost():
    prices = [0.30, 0.10, 0.20, -0.01]
    levels = comfort_preview.heating_levels(prices, 21, 17, 2000)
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
    levels = comfort_preview.heating_levels([], 20, 18, 1000)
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
        {"start": "2026-12-08T16:00:00+01:00", "price": 0.2}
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
    levels = comfort_preview.heating_levels([0.3, 0.1], 21, 17, 2000, [1.5, 0.5])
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
