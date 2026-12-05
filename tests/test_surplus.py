"""Tests for the usable-surplus calculation and its on/off hysteresis."""

import logging
from types import SimpleNamespace

import pytest

from custom_components.hyxi_cloud_dev import surplus as surplus_mod
from custom_components.hyxi_cloud_dev.surplus import (
    Hysteresis,
    SurplusInputs,
    SurplusSwitch,
    SurplusTracker,
    battery_hold_back_w,
    net_surplus_w,
)


def _inputs(**overrides) -> SurplusInputs:
    values = {
        "grid_w": -2000.0,
        "battery_w": 0.0,
        "soc": 60.0,
        "soc_max": 90.0,
        "night_soc_target": 40.0,
        "max_charge": 3000.0,
        "battery_reserve": 0.0,
    }
    values.update(overrides)
    return SurplusInputs(**values)


# ── Hold-back and net surplus ──────────────────────────────────────────


def test_hold_back_full_charge_below_night_target():
    """Below the night reserve the battery keeps its whole charge power."""
    assert battery_hold_back_w(_inputs(soc=30)) == 3000


def test_hold_back_reserve_between_target_and_max():
    """Between the night target and soc_max only the reserve is held back."""
    assert battery_hold_back_w(_inputs(battery_reserve=800)) == 800


def test_hold_back_reserve_capped_at_max_charge():
    """A reserve above the battery's charge power can't be absorbed anyway."""
    assert battery_hold_back_w(_inputs(battery_reserve=9000)) == 3000


def test_hold_back_none_when_full():
    """A full battery holds nothing back, whatever the reserve."""
    assert battery_hold_back_w(_inputs(soc=90, battery_reserve=800)) == 0


def test_hold_back_never_negative():
    """Negative settings can't turn into extra surplus."""
    assert battery_hold_back_w(_inputs(soc=30, max_charge=-5)) == 0
    assert battery_hold_back_w(_inputs(battery_reserve=-500)) == 0


def test_net_surplus_counts_export_and_battery_charge():
    """Export plus battery charge power is spare once the reserve is met."""
    assert net_surplus_w(_inputs(grid_w=-1200, battery_w=1500)) == 2700


def test_net_surplus_battery_first_below_night_target():
    """Below the night target the battery's full charge power comes first."""
    assert net_surplus_w(_inputs(grid_w=-1200, battery_w=1500, soc=30)) == -300
    assert net_surplus_w(_inputs(grid_w=-4000, battery_w=3000, soc=30)) == 4000


def test_net_surplus_battery_discharge_is_not_surplus():
    """Battery power going to the grid isn't solar surplus."""
    assert net_surplus_w(_inputs(grid_w=-1000, battery_w=-1000)) == 0
    assert net_surplus_w(_inputs(grid_w=0, battery_w=-700)) == -700


def test_net_surplus_import_is_negative():
    """Importing from the grid is a shortfall."""
    assert net_surplus_w(_inputs(grid_w=400, battery_w=0)) == -400


# ── Switch hysteresis ──────────────────────────────────────────────────

H = Hysteresis(on_threshold=1500, off_threshold=-200, on_delay=60, off_delay=120)


def test_switch_turns_on_after_delay():
    """On needs the surplus to hold for the whole on delay."""
    sw = SurplusSwitch()
    assert sw.update(1600, H, now=0) is False
    assert sw.update(1600, H, now=59) is False
    assert sw.update(1600, H, now=60) is True


def test_switch_dip_restarts_on_delay():
    """A dip below the on threshold restarts the on delay."""
    sw = SurplusSwitch()
    sw.update(1600, H, now=0)
    sw.update(1000, H, now=30)
    assert sw.update(1600, H, now=61) is False
    assert sw.update(1600, H, now=121) is True


def test_switch_stays_on_inside_band():
    """Between the thresholds an on switch stays on: the band is the point."""
    sw = SurplusSwitch()
    sw.update(1600, H, now=0)
    sw.update(1600, H, now=60)
    assert sw.update(0, H, now=1000) is True
    assert sw.update(-199, H, now=2000) is True


def test_switch_turns_off_after_off_delay():
    """Off needs the shortfall to hold for the whole off delay."""
    sw = SurplusSwitch()
    sw.update(1600, H, now=0)
    sw.update(1600, H, now=60)
    assert sw.update(-500, H, now=100) is True
    assert sw.update(-500, H, now=219) is True
    assert sw.update(-500, H, now=220) is False


def test_switch_zero_delay_flips_at_once():
    """Zero delays make it a plain two-threshold switch."""
    h = Hysteresis(on_threshold=1000, off_threshold=0, on_delay=0, off_delay=0)
    sw = SurplusSwitch()
    assert sw.update(1000, h, now=0) is True
    assert sw.update(-1, h, now=0) is False


def test_switch_off_threshold_above_on_is_clamped():
    """An off threshold set above the on threshold acts as equal to it."""
    h = Hysteresis(on_threshold=1000, off_threshold=3000, on_delay=0, off_delay=0)
    sw = SurplusSwitch()
    assert sw.update(1500, h, now=0) is True
    assert sw.update(1500, h, now=1) is True
    assert sw.update(999, h, now=2) is False


def test_switch_reset():
    """reset() goes off and drops a pending edge."""
    sw = SurplusSwitch()
    sw.update(1600, H, now=0)
    sw.reset()
    assert sw.is_on is False
    assert sw.update(1600, H, now=59) is False


# ── Tracker against an engine ──────────────────────────────────────────


class FakeEngine:  # pylint: disable=too-many-instance-attributes
    """The engine surface SurplusTracker reads."""

    def __init__(self, **overrides):
        self.is_stale = False
        self.has_p1_samples = True
        self.p1_avg = -2500.0
        self.p1_now = 999.0
        self.metrics = {"bat_charging": 500.0, "bat_discharging": 0.0}
        self.soc = 60.0
        self.soc_max = 90.0
        self.night_target = 40.0
        self.params = {
            "max_charge_power": 3000,
            "surplus_battery_reserve": 0,
            "surplus_on_threshold": 1500,
            "surplus_off_threshold": -200,
            "surplus_on_delay": 0,
            "surplus_off_delay": 0,
        }
        for name, value in overrides.items():
            setattr(self, name, value)

    def _get_p1(self):
        return self.p1_now

    def _get_coordinator_metric(self, key, default=0.0):
        return self.metrics.get(key, default)

    def _get_soc(self):
        return self.soc

    def _get_protection_param(self, key, default):
        assert key == "soc_max"
        return self.soc_max

    def _soc_needed_for_night(self):
        return self.night_target

    def _get_param(self, key):
        return self.params[key]


def test_tracker_uses_p1_average_and_battery_power():
    """The tracker feeds the smoothed P1 and signed battery power in."""
    engine = FakeEngine()
    tracker = SurplusTracker(engine)
    assert tracker.update(now=0) is True
    assert tracker.net_w == 3000
    assert tracker.usable_w == 3000
    assert tracker.available is True
    # Nothing changed: no update to push.
    assert tracker.update(now=1) is False


def test_tracker_falls_back_to_instant_p1():
    """Without P1 samples yet the live P1 reading is used."""
    engine = FakeEngine(has_p1_samples=False, p1_now=300.0)
    engine.metrics = {"bat_charging": 0.0, "bat_discharging": 200.0}
    tracker = SurplusTracker(engine)
    tracker.update(now=0)
    assert tracker.net_w == -500
    assert tracker.usable_w == 0
    assert tracker.available is False


def test_tracker_stale_reads_as_no_surplus():
    """Stale data drops the surplus to zero and switches off."""
    engine = FakeEngine()
    tracker = SurplusTracker(engine)
    tracker.update(now=0)
    engine.is_stale = True
    assert tracker.update(now=1) is True
    assert tracker.usable_w == 0
    assert tracker.available is False


def test_tracker_failed_read_reads_as_no_surplus(caplog, monkeypatch):
    """A reading that raises is logged at debug and counts as no surplus."""
    engine = FakeEngine()
    tracker = SurplusTracker(engine)
    tracker.update(now=0)

    def boom():
        raise ValueError("no SOC")

    monkeypatch.setattr(engine, "_get_soc", boom)
    with caplog.at_level(logging.DEBUG):
        assert tracker.update(now=1) is True
    assert tracker.available is False
    assert tracker.usable_w == 0
    assert "surplus inputs unavailable" in caplog.text


def test_tracker_uses_monotonic_clock_by_default(monkeypatch):
    """Without an explicit time the switch runs on time.monotonic()."""
    engine = FakeEngine()
    engine.params = {**engine.params, "surplus_on_delay": 100}
    tracker = SurplusTracker(engine)
    clock = iter([10.0, 50.0, 111.0])
    monkeypatch.setattr(
        surplus_mod, "time", SimpleNamespace(monotonic=lambda: next(clock))
    )
    tracker.update()
    tracker.update()
    assert tracker.available is False
    tracker.update()
    assert tracker.available is True


@pytest.mark.parametrize("soc", [30.0, 60.0, 95.0])
def test_tracker_usable_never_negative(soc):
    """The usable figure is clamped at zero whatever the battery does."""
    engine = FakeEngine(soc=soc, p1_avg=2000.0)
    tracker = SurplusTracker(engine)
    tracker.update(now=0)
    assert tracker.usable_w >= 0
