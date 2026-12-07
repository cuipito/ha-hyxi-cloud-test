"""Tests for reading external optimizers' plans."""

from custom_components.hyxi_cloud_dev.external_plan import (
    battery_mode,
    battery_setpoint_w,
    is_fresh,
    load_target_w,
    power_w,
)


def test_power_units_and_bad_states():
    assert power_w("1500", "W") == 1500
    assert power_w("1.5", "kW") == 1500
    assert power_w("700", None) == 700
    assert power_w(None, "W") is None
    assert power_w("unavailable", "W") is None
    assert power_w("nan", "W") is None


def test_battery_setpoint_sign():
    # EMHASS: positive is discharge.
    assert battery_setpoint_w("2000", "W", positive_is_charge=False) == -2000
    assert battery_setpoint_w("-2000", "W", positive_is_charge=False) == 2000
    assert battery_setpoint_w("3", "kW", positive_is_charge=True) == 3000
    assert battery_setpoint_w("unknown", "W", positive_is_charge=True) is None


def test_battery_mode_mapping():
    mapping = {"Aan": "charge", "Uit": "self_consume", "Oops": "explode"}
    assert battery_mode("Aan", mapping) == "charge"
    assert battery_mode("Uit", mapping) == "self_consume"
    assert battery_mode("Oops", mapping) is None
    assert battery_mode("Other", mapping) is None
    assert battery_mode(None, mapping) is None


def test_load_target():
    assert load_target_w("on", None, 2000) == 2000
    assert load_target_w("Off", None, 2000) == 0
    assert load_target_w("16", "A", 0, voltage=230, phases=3) == 16 * 230 * 3
    assert load_target_w("-4", "A", 0) == 0
    assert load_target_w("2.5", "kW", 0) == 2500
    assert load_target_w("-50", "W", 0) == 0
    assert load_target_w(None, "W", 0) is None
    assert load_target_w("unavailable", None, 2000) is None


def test_freshness():
    assert is_fresh(100, 200, 300)
    assert not is_fresh(100, 500, 300)
    assert not is_fresh(None, 500, 300)
    assert not is_fresh(600, 500, 300)
