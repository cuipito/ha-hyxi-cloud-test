"""Integration tests for the learned forecasts: the house's use per hour and
the solar forecast's correction, learned from the recorder's history and
fed into the built-in planner."""

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.hyxi_cloud_dev import ai_planner, learned_forecast, tariff
from custom_components.hyxi_cloud_dev.const import (
    CONF_EM_AI_HOUSE_POWER_ENTITY,
    CONF_EM_AI_LEARN_DAYS,
    CONF_EM_AI_PV_POWER_ENTITIES,
    CONF_EM_AI_SOLAR_CORRECTION,
    CONF_EM_AI_SOLAR_ENTITY,
    CONF_EM_EXTRA_PV_ENTITIES,
)
from tests.integration.entries import lookup_entity_id

# Shared with the joint planner's tests; house is their fixture with the
# heat pump, the wallbox and the car.
from tests.integration.test_joint_planner import (  # noqa: F401  # pylint: disable=unused-import
    EV,
    HEATING,
    PLANNER,
    PRICES,
    _entity,
    _setup,
    house,
)

FORECAST = "sensor.solar_forecast"
OPTIONS = {
    **PRICES,
    **PLANNER,
    CONF_EM_AI_HOUSE_POWER_ENTITY: "sensor.house",
    CONF_EM_AI_PV_POWER_ENTITIES: ["sensor.pv"],
    CONF_EM_AI_SOLAR_ENTITY: FORECAST,
    CONF_EM_AI_LEARN_DAYS: 7,
}


def _import_means(hass: HomeAssistant, entity_id: str, unit: str, means: dict) -> None:
    async_import_statistics(
        hass,
        {
            "mean_type": StatisticMeanType.ARITHMETIC,
            "has_sum": False,
            "name": None,
            "source": "recorder",
            "statistic_id": entity_id,
            "unit_class": "power" if unit == "W" else None,
            "unit_of_measurement": unit,
        },
        [{"start": start, "mean": mean} for start, mean in means.items()],
    )


def _prices(entry, hour: datetime, hours: int = 24) -> None:
    rows = entry.runtime_data.tariff
    rows.import_slots = [
        tariff.PriceSlot(hour + timedelta(hours=i), hour + timedelta(hours=i + 1), 0.25)
        for i in range(hours)
    ]
    rows.export_slots = []


def _base(start: datetime) -> float:
    """The house's own use at a local hour: more in the evening."""
    return 300.0 + 50 * dt_util.as_local(start).hour


@pytest.mark.asyncio
@pytest.mark.usefixtures("recorder_mock", "cloud_battery_control", "house")
async def test_house_use_and_solar_correction_are_learned_and_planned_with(
    hass: HomeAssistant, client, hass_storage
):
    """The house's use per hour is its power sensor's history less the heat
    pump and the EV charger the planner plans itself; the solar forecast is
    scaled per hour of the day by how much of the kept forecasts came true,
    leaving out hours a full battery may have held the panels back. The
    plan, its sensor and the store follow."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    past = [hour - timedelta(hours=h) for h in range(1, 7 * 24)]
    sunny = [start for start in past if 10 <= dt_util.as_local(start).hour <= 13]
    entry = await _setup(hass, client, {**OPTIONS, **HEATING, **EV})
    planner = entry.runtime_data.ai_planner
    assert planner.learned.log.hours == {}
    # Forecasts kept from before: 2000 W in the sunny hours, an hour
    # without a measurement and an unreadable entry.
    unmeasured = next(s for s in past if dt_util.as_local(s).hour == 3)
    key = learned_forecast.store_key(entry.entry_id)
    hass_storage[key] = {
        "version": 1,
        "key": key,
        "data": {
            "solar_forecast": {
                **{start.isoformat(): 2000 for start in sunny},
                unmeasured.isoformat(): 500,
                "yesterday": 5,
            }
        },
    }
    await planner.learned.async_load_store()
    assert len(planner.learned.log.hours) == len(sunny) + 1

    charging = {start for start in past if dt_util.as_local(start).hour == 2}
    _import_means(hass, "sensor.hp_power", "W", dict.fromkeys(past, 200.0))
    _import_means(
        hass,
        "sensor.wallbox_power",
        "W",
        {start: 7000.0 if start in charging else 0.0 for start in past},
    )
    _import_means(
        hass,
        "sensor.house",
        "W",
        {
            start: _base(start) + 200 + (7000 if start in charging else 0)
            for start in past
        },
    )
    # The morning makes half its forecast; the last sunny hour made nothing
    # with the battery full.
    full = sunny[0]
    measured = {
        start: 1000.0 if dt_util.as_local(start).hour == 10 else 2000.0
        for start in sunny
    }
    measured[full] = 0.0
    _import_means(hass, "sensor.pv", "W", measured)
    soc = lookup_entity_id(hass, entry, "sensor", "SN_HYB", "batSoc")
    assert soc
    _import_means(
        hass, soc, "%", {start: 100.0 if start == full else 50.0 for start in sunny}
    )
    await async_wait_recording_done(hass)

    hass.states.async_set(
        FORECAST,
        "1",
        {"watts": {(hour + timedelta(hours=i)).isoformat(): 1000 for i in range(24)}},
    )
    _prices(entry, hour)
    await planner.async_run()
    assert planner.status == ai_planner.STATUS_OK, planner.error

    learned = planner.learned
    expected = learned_forecast.solar_correction(
        (dt_util.as_local(start), 2000.0, measured[start])
        for start in sunny
        if start != full
    )
    assert learned.solar == expected
    assert learned.solar.hours == len(sunny) - 1
    assert learned.solar.factor(10) < 0.7
    assert learned.house is not None
    assert learned.house.days >= 7

    joint = planner.joint
    for row in joint.hours[1:]:
        local = dt_util.as_local(row.start)
        assert row.house_wh == pytest.approx(_base(row.start), abs=0.5)
        assert row.solar_wh == pytest.approx(
            round(1000 * learned.solar.factor(local.hour)), abs=0.5
        )

    attributes = hass.states.get(_entity(hass, entry, "sensor", "ai_plan")).attributes
    forecasts = attributes["forecasts"]
    assert forecasts["learn_days"] == 7
    assert forecasts["solar_correction_on"] is True
    assert forecasts["solar_correction"]["hours_compared"] == len(sunny) - 1
    assert forecasts["house_use"]["by_hour_w"][2] == pytest.approx(400, abs=1)
    assert attributes["joint"]["hours"][1]["house_kwh"] == round(
        _base(joint.hours[1].start) / 1000, 2
    )

    # The raw forecast of the coming hours is kept for next time.
    assert learned.log.hours[hour] == 1000
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await hass.async_block_till_done()
    saved = hass_storage[learned_forecast.store_key(entry.entry_id)]["data"]
    assert saved["solar_forecast"][hour.isoformat()] == 1000

    # The correction can be turned off; learning only runs once an hour.
    learned.correct_solar = False
    rows = [{"start": hour.isoformat(), "solar_w": 1000}]
    assert learned.corrected(rows) == rows
    with patch.object(learned_forecast, "async_hourly_means") as means:
        await learned.async_refresh(learned.loaded + timedelta(minutes=30))
    means.assert_not_called()

    # Removing the entry deletes the kept forecasts.
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert learned_forecast.store_key(entry.entry_id) not in hass_storage


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "house")
async def test_inverter_sensors_by_default_and_the_night_use_without_history(
    hass: HomeAssistant, client
):
    """Without sensors of its own the planner learns from the inverter's
    house load, PV and the Energy Manager's other PV inverters; without
    history it plans with the average night use and the forecast as is."""
    entry = await _setup(
        hass,
        client,
        {
            **PRICES,
            **PLANNER,
            CONF_EM_EXTRA_PV_ENTITIES: ["sensor.garage_pv"],
            CONF_EM_AI_SOLAR_CORRECTION: False,
        },
    )
    planner = entry.runtime_data.ai_planner
    own = lookup_entity_id(hass, entry, "sensor", "SN_HYB", "home_load")
    pv = lookup_entity_id(hass, entry, "sensor", "SN_HYB", "ppv")
    assert planner.house_power_entity() == own
    assert planner.pv_power_entities() == [pv, "sensor.garage_pv"]
    assert planner.house_minus_entities() == []
    assert planner.learned.period == timedelta(days=14)
    assert planner.learned.correct_solar is False

    hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    _prices(entry, hour, 4)
    await planner.async_run()
    assert planner.status == ai_planner.STATUS_OK, planner.error
    assert planner.learned.house is None
    assert planner.learned.solar is None
    assert all(row.house_wh == pytest.approx(400) for row in planner.joint.hours[1:])

    # Without any sensor nothing is learned.
    engine = entry.runtime_data.engine
    with patch.object(engine, "own_sensor", return_value=None):
        assert planner.pv_power_entities() == ["sensor.garage_pv"]
        planner._engine._extra_pv_entities = ()
        await planner.learned.async_learn(dt_util.utcnow())
    assert planner.learned.house is None
    assert planner.learned.solar is None
