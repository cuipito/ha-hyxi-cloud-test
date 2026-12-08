"""Tests for comfort_preview: what every slider position would do."""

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
