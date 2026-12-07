"""The simulated HYXI devices: the plant model behind the registers, and the
real Modbus clients driving it."""

from datetime import datetime, timedelta, timezone

import pytest

from custom_components.hyxi_cloud_dev.modbus.sim_models import (
    DEFAULT_SIMULATED_MODEL,
    FAMILY_HALO,
    SIMULATED_MODELS,
    simulated_model,
)
from custom_components.hyxi_cloud_dev.modbus.simulator import (
    MAX_STEP_S,
    HaloSimulator,
    HybridSimulator,
    Plant,
    build_simulator,
)

CEST = timezone(timedelta(hours=2))
SERIAL = "1099000000000001"


class Clock:
    """A clock the test moves by hand."""

    def __init__(self, when: datetime) -> None:
        self.when = when

    def __call__(self) -> datetime:
        return self.when

    def move(self, **delta) -> None:
        self.when += timedelta(**delta)


def _noon() -> Clock:
    # Minute 10 of the hour: no kettle running (it runs minutes 0-2 of
    # every 40 since the epoch).
    return Clock(datetime(2026, 6, 21, 12, 10, tzinfo=CEST))


async def _metrics(client) -> dict:
    devices = await client.async_read_all()
    return devices[SERIAL]["metrics"]


def test_model_list_covers_both_families_and_falls_back_to_the_default():
    names = [model.name for model in SIMULATED_MODELS]
    assert "HYX-H10K-HT" in names
    assert "HYX-H6K-HTA" in names
    assert "HYX-H15K-HTAC" in names
    assert "HYX-MS3000AC" in names
    assert len(names) == len(set(names))
    assert simulated_model("HYX-MS3000AC").family == FAMILY_HALO
    assert simulated_model(None).name == DEFAULT_SIMULATED_MODEL
    assert simulated_model("HYX-NOPE").name == DEFAULT_SIMULATED_MODEL


def test_build_simulator_picks_the_family_class():
    clock = _noon()
    assert isinstance(build_simulator("HYX-H5K-HT", now=clock), HybridSimulator)
    assert isinstance(build_simulator("HYX-MS3000AC", now=clock), HaloSimulator)
    assert isinstance(build_simulator(None, now=clock), HybridSimulator)


def test_battery_power_is_limited_by_rating_and_capacity():
    clock = _noon()
    assert build_simulator("HYX-H20K-HT", now=clock).max_battery_w == 10000
    assert (
        build_simulator(
            "HYX-H20K-HT", now=clock, plant=Plant(battery_kwh=25)
        ).max_battery_w
        == 20000
    )
    assert build_simulator("HYX-MS3000AC", now=clock).max_battery_w == 3000


def test_solar_follows_the_sun_and_the_house_has_peaks():
    sim = build_simulator(
        DEFAULT_SIMULATED_MODEL, now=_noon(), plant=Plant(pv_peak_w=6000)
    )
    night = datetime(2026, 6, 21, 3, 10, tzinfo=CEST)
    noon = datetime(2026, 6, 21, 13, 10, tzinfo=CEST)
    assert sim.solar_w(night) == 0
    assert 4000 < sim.solar_w(noon) <= 6000
    evening = datetime(2026, 6, 21, 18, 30, 30, tzinfo=CEST)
    assert sim.house_w(evening) > sim.house_w(night) + 1000

    # The kettle: minutes 0-2 of every 40 since the epoch.
    kettle = datetime.fromtimestamp(40 * 60 * 1000000, tz=CEST)
    after = kettle + timedelta(minutes=5)
    assert sim.house_w(kettle) > sim.house_w(after) + 1500


@pytest.mark.asyncio
async def test_hybrid_reads_like_a_device_in_self_use():
    sim = build_simulator("HYX-H10K-HT", now=_noon(), plant=Plant(pv_peak_w=6000))
    devices = await sim.client().async_read_all()

    device = devices[SERIAL]
    assert device["model"] == "HYX-H10K-HT"
    assert device["device_type_code"] == "HYBRID_INVERTER"
    metrics = device["metrics"]
    assert metrics["batSn"] == "SIMBAT0001"
    assert metrics["batSoc"] == 60
    assert metrics["currentOperatingMode"] == HybridSimulator.MODE_SELF_USE
    # Self-use at noon: the surplus goes into the battery, nothing to the grid.
    assert metrics["ppv"] > metrics["home_load"]
    assert metrics["batP"] == pytest.approx(
        metrics["home_load"] - metrics["ppv"], abs=3
    )
    assert metrics["gridP"] == pytest.approx(0, abs=0.01)
    assert metrics["ph2v"] > 0  # three phase


@pytest.mark.asyncio
async def test_hybrid_follows_scheduling_commands():
    clock = _noon()
    sim = build_simulator("HYX-H10K-HT", now=clock, plant=Plant(battery_kwh=10))
    client = sim.client()
    await client.async_read_all()

    await client.set_mode_charge(SERIAL, 2000)
    clock.move(minutes=5)
    metrics = await _metrics(client)
    assert metrics["batP"] == -2000
    assert metrics["currentOperatingMode"] == HybridSimulator.MODE_CHARGING
    # 2 kW for 5 minutes at 95% into 10 kWh.
    assert sim.soc == pytest.approx(60 + 2000 * 0.95 / 12 / 100, abs=0.01)
    assert metrics["bat_charge_today"] == pytest.approx(0.2, abs=0.05)

    await client.set_mode_discharge(SERIAL, 1500)
    clock.move(minutes=1)
    metrics = await _metrics(client)
    assert metrics["batP"] == 1500
    assert metrics["currentOperatingMode"] == HybridSimulator.MODE_DISCHARGING
    # Exporting: the P1 view reads negative.
    assert metrics["sim_p1_power"] == round(-metrics["gridP"] * 1000) < 0
    # Discharging into a sunny noon exports it all.
    assert metrics["grid_export"] > 0

    await client.set_mode_idle(SERIAL)
    clock.move(minutes=1)
    metrics = await _metrics(client)
    assert metrics["batP"] == 0
    assert metrics["currentOperatingMode"] == HybridSimulator.MODE_IDLE

    await client.set_mode_self_consume(SERIAL)
    clock.move(minutes=1)
    metrics = await _metrics(client)
    assert metrics["currentOperatingMode"] == HybridSimulator.MODE_SELF_USE


@pytest.mark.asyncio
async def test_hybrid_stops_at_full_and_at_its_floor():
    clock = _noon()
    sim = build_simulator("HYX-H10K-HT", now=clock, plant=Plant(soc=100))
    client = sim.client()
    await client.set_mode_charge(SERIAL, 2000)
    clock.move(minutes=1)
    assert (await _metrics(client))["batP"] == 0

    sim.soc = HybridSimulator.SCHEDULED_MIN_SOC
    await client.set_mode_discharge(SERIAL, 2000)
    clock.move(minutes=1)
    assert (await _metrics(client))["batP"] == 0


@pytest.mark.asyncio
async def test_night_self_use_covers_the_house_from_the_battery():
    clock = Clock(datetime(2026, 6, 21, 23, 10, tzinfo=CEST))
    sim = build_simulator("HYX-H10K-HT", now=clock)
    metrics = await _metrics(sim.client())
    assert metrics["ppv"] == 0
    assert metrics["batP"] == pytest.approx(metrics["home_load"], abs=3)
    assert metrics["gridP"] == pytest.approx(0, abs=0.01)


def test_the_model_steps_at_most_once_a_second_and_caps_long_gaps():
    clock = _noon()
    sim = build_simulator("HYX-H10K-HT", now=clock)
    sim.unit.holding[3000] = 1  # scheduling on, setpoint 0
    sim.unit.holding[3015] = 0xF830  # -2000 W, low word
    sim.unit.holding[3016] = 0xFFFF
    sim.advance()

    clock.move(milliseconds=500)
    sim.advance()
    assert sim.totals["charge"] == 0

    clock.move(hours=3)
    sim.advance()
    assert sim.totals["charge"] == pytest.approx(2 * MAX_STEP_S / 3600)


def test_daily_counters_reset_at_local_midnight():
    clock = Clock(datetime(2026, 6, 21, 23, 58, tzinfo=CEST))
    sim = build_simulator("HYX-H10K-HT", now=clock)
    clock.move(minutes=1)
    sim.advance()
    assert sim.today["load"] > 0
    total = sim.totals["load"]

    clock.move(minutes=2)
    sim.advance()
    # Only the two minutes after midnight are today's.
    assert sim.today["load"] == pytest.approx(sim.totals["load"] - total)
    assert sim.totals["load"] > total


@pytest.mark.asyncio
async def test_halo_reads_like_a_device_and_follows_vpp_dispatch():
    clock = _noon()
    sim = build_simulator("HYX-MS3000AC", now=clock, plant=Plant(battery_kwh=5))
    client = sim.client()
    device = (await client.async_read_all())[SERIAL]
    assert device["model"] == "HYX-MS3000AC"
    assert device["device_type_code"] == "MICRO_STORAGE_ALL_IN_ONE"
    metrics = device["metrics"]
    assert metrics["workMode"] == HaloSimulator.WORK_MODE_SELF_USE
    assert metrics["vppMode"] == "off"
    # Surplus beyond the 3 kW rating goes to the grid.
    assert metrics["batP"] == -3000
    assert metrics["gridP"] > 0

    await client.set_mode_charge(SERIAL, 1000)
    clock.move(minutes=1)
    metrics = await _metrics(client)
    assert metrics["batP"] == -1000
    assert metrics["workMode"] == HaloSimulator.WORK_MODE_VPP
    # The P1 view of the same grid power: import positive, in W.
    assert metrics["sim_p1_power"] == round(-metrics["gridP"] * 1000)

    await client.set_mode_discharge(SERIAL, 800)
    clock.move(minutes=1)
    assert (await _metrics(client))["batP"] == 800

    await client.set_mode_idle(SERIAL)
    clock.move(minutes=1)
    assert (await _metrics(client))["batP"] == 0

    await client.set_mode_self_consume(SERIAL)
    clock.move(minutes=1)
    metrics = await _metrics(client)
    assert metrics["vppMode"] == 3
    assert metrics["batP"] == pytest.approx(
        max(metrics["home_load"] - sim.pv_w, -3000), abs=3
    )

    await client.set_dispatch_enabled(False)
    clock.move(minutes=1)
    assert (await _metrics(client))["workMode"] == HaloSimulator.WORK_MODE_SELF_USE
