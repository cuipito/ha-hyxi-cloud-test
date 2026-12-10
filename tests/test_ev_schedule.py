"""Tests for charging the car by its ready time (ev_schedule.py): the
cheapest hours before it, hours without a price yet, and charging now when
the time left leaves no choice."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hyxi_cloud_dev import ev_schedule as es

T0 = datetime(2026, 12, 9, 18, 0, tzinfo=UTC)
TOP_W = 11000.0


def _prices(values, start=T0) -> list[es.PriceHour]:
    return [
        es.PriceHour(start + timedelta(hours=i), start + timedelta(hours=i + 1), p)
        for i, p in enumerate(values)
    ]


def test_next_ready_is_the_next_time_the_clock_reaches_the_hour():
    assert es.next_ready(T0, 7) == datetime(2026, 12, 10, 7, tzinfo=UTC)
    assert es.next_ready(T0, 20) == datetime(2026, 12, 9, 20, tzinfo=UTC)
    # The hour itself is past: tomorrow's.
    assert es.next_ready(T0, 18) == datetime(2026, 12, 10, 18, tzinfo=UTC)
    assert es.next_ready(T0, 31) == datetime(2026, 12, 10, 7, tzinfo=UTC)


def test_the_cheapest_hours_before_the_ready_time_at_top_power():
    """15 kWh at 11 kW takes two hours: the two cheapest before the ready
    time, never the cheaper one after it."""
    prices = _prices([0.30, 0.20, 0.10, 0.25, 0.12, 0.05])
    ready = T0 + timedelta(hours=5)
    plan = es.schedule(prices, T0, ready, 15000, TOP_W)

    assert [h.start for h in plan.hours] == [
        T0 + timedelta(hours=2),
        T0 + timedelta(hours=4),
    ]
    assert plan.hours[0].energy_wh == TOP_W
    assert plan.hours[1].energy_wh == pytest.approx(4000)
    assert plan.short_wh == 0
    assert not plan.must_charge_now
    assert not plan.done
    assert plan.energy_wh == pytest.approx(15000)
    assert plan.cost == pytest.approx(11 * 0.10 + 4 * 0.12)
    assert plan.charging_at(T0 + timedelta(hours=2, minutes=30))
    assert not plan.charging_at(T0 + timedelta(hours=1))
    assert plan.as_dict() == {
        "ready": ready.isoformat(),
        "need_kwh": 15.0,
        "planned_kwh": 15.0,
        "short_kwh": 0.0,
        "cost": 1.58,
        "must_charge_now": False,
        "done": False,
        "hours": [
            {
                "start": (T0 + timedelta(hours=2)).isoformat(),
                "end": (T0 + timedelta(hours=3)).isoformat(),
                "kwh": 11.0,
                "price": 0.1,
                "estimated": False,
            },
            {
                "start": (T0 + timedelta(hours=4)).isoformat(),
                "end": (T0 + timedelta(hours=5)).isoformat(),
                "kwh": 4.0,
                "price": 0.12,
                "estimated": False,
            },
        ],
    }


def test_the_current_hour_counts_only_from_now():
    """The hour under way has only its rest left; equal prices go to the
    earliest."""
    now = T0 + timedelta(minutes=30)
    plan = es.schedule(
        _prices([0.1, 0.1, 0.1]), now, T0 + timedelta(hours=3), 11000, TOP_W
    )

    assert plan.hours[0].start == now
    assert plan.hours[0].energy_wh == pytest.approx(5500)
    assert plan.hours[1].start == T0 + timedelta(hours=1)
    assert plan.hours[1].energy_wh == pytest.approx(5500)


def test_hours_without_a_price_count_at_the_average():
    """Prices known until 20:00 only: the dear known hour is skipped for the
    unknown night hours at the average price, and those are marked."""
    prices = _prices([0.40, 0.20])
    ready = T0 + timedelta(hours=4, minutes=30)
    plan = es.schedule(prices, T0, ready, 20000, TOP_W)

    assert [(h.start, h.estimated) for h in plan.hours] == [
        (T0 + timedelta(hours=1), False),
        (T0 + timedelta(hours=2), True),
    ]
    assert plan.hours[1].price == pytest.approx(0.30)
    # The last span stops at the ready time.
    late = es.schedule(prices, T0, ready, 100000, TOP_W)
    assert late.hours[-1].end == ready
    assert late.short_wh == pytest.approx(100000 - TOP_W * 4.5)
    assert late.must_charge_now


def test_without_prices_only_the_time_left_decides():
    """No prices: no hours to choose, so it charges only once the time left
    is no more than the charge takes, with the margin."""
    ready = T0 + timedelta(hours=5)
    early = es.schedule([], T0, ready, 22000, TOP_W)
    assert not early.hours
    assert early.short_wh == 22000
    assert not early.must_charge_now
    assert not early.charging_at(T0)

    # Two hours of charge with half an hour of margin: from 02:30 before.
    late = es.schedule([], ready - timedelta(hours=2, minutes=30), ready, 22000, TOP_W)
    assert late.must_charge_now
    assert late.charging_at(T0)


def test_a_car_at_its_target_is_done():
    plan = es.schedule(_prices([0.1]), T0, T0 + timedelta(hours=1), 20, TOP_W)
    assert plan.done
    assert not plan.hours
    assert not plan.must_charge_now
    assert not plan.charging_at(T0)
    assert es.schedule(_prices([0.1]), T0, T0, -5, TOP_W).need_wh == 0


def test_a_charger_without_power_never_fits():
    plan = es.schedule(_prices([0.1]), T0, T0 + timedelta(hours=1), 5000, 0)
    assert not plan.hours
    assert plan.short_wh == 5000
    assert plan.must_charge_now
