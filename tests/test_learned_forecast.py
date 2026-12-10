"""Tests for learned_forecast: the house's use and the solar correction."""

from datetime import datetime, timedelta

import pytest

from custom_components.hyxi_cloud_dev import learned_forecast as lf

# A Monday.
NOW = datetime(2026, 12, 7, 12, 0)


def test_house_use_per_hour_with_weekdays_and_weekends_apart():
    samples = []
    for day in range(1, 15):
        start = NOW - timedelta(days=day)
        weekend = start.weekday() >= 5
        for hour in range(24):
            moment = start.replace(hour=hour)
            samples.append((moment, 900.0 if weekend else 300.0 + hour))
    use = lf.house_use(samples, NOW)
    assert use is not None
    assert use.days == 14
    saturday = datetime(2026, 12, 12, 9, 0)
    assert use.at(saturday) == pytest.approx(900)
    assert use.at(NOW.replace(hour=9)) == pytest.approx(309)
    # Over every day the weekend counts in too.
    assert 309 < use.by_hour[9] < 900
    assert use.as_dict()["days"] == 14
    assert use.as_dict()["by_hour_w"][9] == round(use.by_hour[9])


def test_house_use_weighs_recent_days_more():
    old = (NOW - timedelta(days=14), 1000.0)
    new = (NOW - timedelta(days=7), 200.0)
    use = lf.house_use([old, new], NOW)
    # 14 days old counts half as much as 7 days old: (1000 + 2*200) / 3.
    assert use is not None
    assert use.at(NOW) == pytest.approx(1400 / 3)


def test_house_use_falls_back_to_any_day_then_nothing():
    # One sample is too few for its own weekday bucket.
    use = lf.house_use([(NOW - timedelta(days=1), 500.0)], NOW)
    assert use is not None
    assert not use.by_day_kind
    assert use.at(NOW) == 500
    assert use.at(NOW.replace(hour=3)) is None
    assert lf.house_use([], NOW) is None


def test_solar_correction_per_hour_drawn_towards_the_overall_factor():
    pairs = [
        # Mornings in the shade: half the forecast.
        *((NOW.replace(hour=9) - timedelta(days=d), 2000.0, 1000.0) for d in range(5)),
        # Noon as forecast.
        *((NOW - timedelta(days=d), 4000.0, 4000.0) for d in range(5)),
        # Dawn says little: left out.
        (NOW.replace(hour=7), 40.0, 400.0),
    ]
    correction = lf.solar_correction(pairs)
    assert correction is not None
    assert correction.hours == 10
    overall = (25000 + lf.SOLAR_PRIOR_WH) / (30000 + lf.SOLAR_PRIOR_WH)
    assert correction.overall == pytest.approx(overall)
    morning = correction.factor(9)
    assert morning == pytest.approx(
        (5000 + lf.SOLAR_PRIOR_WH * overall) / (10000 + lf.SOLAR_PRIOR_WH)
    )
    assert 0.5 < morning < 0.6
    assert correction.factor(12) > 0.95
    # An hour never compared takes the overall factor.
    assert correction.factor(7) == correction.overall
    assert correction.as_dict()["by_hour"][9] == round(morning, 2)
    assert correction.as_dict()["hours_compared"] == 10


def test_solar_correction_stays_within_its_limits():
    many = [(NOW - timedelta(days=d), 1000.0, 10.0) for d in range(30)]
    low = lf.solar_correction(many)
    assert low is not None
    assert low.overall == lf.FACTOR_MIN
    assert low.factor(12) == lf.FACTOR_MIN
    high = lf.solar_correction(
        [(NOW - timedelta(days=d), 1000.0, 5000.0) for d in range(30)]
    )
    assert high is not None
    assert high.factor(12) == lf.FACTOR_MAX
    assert lf.solar_correction([(NOW, 10.0, 5.0)]) is None
