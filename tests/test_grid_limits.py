"""Tests for the Energy Manager's grid limits."""

import pytest

from custom_components.hyxi_cloud_dev.grid_limits import (
    PeakWindow,
    import_limit_w,
    phase_limit_a,
)


def test_empty_window():
    window = PeakWindow()
    assert window.average_w(1000) == 0
    assert window.projected_w(1000) == 0


def test_average_and_projection_within_a_window():
    window = PeakWindow(window_s=900)
    window.add(0, 1000)
    assert window.average_w(0) == 1000
    window.add(300, 4000)
    # 300 s at 1000 W, then 4000 W.
    assert window.average_w(300) == pytest.approx(1000)
    assert window.average_w(450) == pytest.approx((300 * 1000 + 150 * 4000) / 450)
    assert window.projected_w(300) == pytest.approx((300 * 1000 + 600 * 4000) / 900)


def test_export_counts_as_zero():
    window = PeakWindow(window_s=900)
    window.add(0, -3000)
    assert window.projected_w(100) == 0


def test_new_window_starts_fresh_with_last_reading():
    window = PeakWindow(window_s=900)
    window.add(0, 5000)
    window.add(950, 1000)
    # 50 s of the new window at the previous 5000 W reading.
    assert window.average_w(950) == pytest.approx(5000)
    assert window.projected_w(950) == pytest.approx((50 * 5000 + 850 * 1000) / 900)
    # A reading older than now does not add energy.
    window.add(940, 1000)


def test_stale_window_reports_nothing_and_last_power():
    window = PeakWindow(window_s=900)
    window.add(0, 2000)
    assert window.average_w(2000) == 0
    assert window.projected_w(2000) == 2000


def test_fuse_limits():
    assert import_limit_w(25, 3) == pytest.approx(25 * 3 * 230 * 0.9)
    assert import_limit_w(40, 1, voltage=240, margin=0) == 9600
    assert phase_limit_a(25) == pytest.approx(22.5)
