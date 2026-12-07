"""Integration tests for reading Home Assistant's Energy dashboard: the
settings it suggests to the Energy Manager, the large loads picked from the
monitored devices' history, and its solar forecast."""

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.hyxi_cloud_dev import energy_dashboard
from custom_components.hyxi_cloud_dev.const import (
    CONF_EM_BIG_LOAD_ENTITIES,
    CONF_EM_FORECAST_ENTITY,
    CONF_EM_P1_ENTITY,
    CONF_EM_TARIFF_FEED_IN_ENTITY,
    CONF_EM_TARIFF_PRICE_ENTITY,
)

FORECAST_ENTRY = "forecast_entry"


def _store(hass_storage: dict, data: dict) -> None:
    """Save Energy dashboard settings, as the dashboard does."""
    hass_storage["energy"] = {
        "version": 1,
        "minor_version": 5,
        "key": "energy",
        "data": data,
    }


def _grid(**extra) -> dict:
    return {
        "type": "grid",
        "stat_energy_from": "sensor.grid_import",
        "stat_energy_to": "sensor.grid_export",
        "stat_cost": None,
        "entity_energy_price": "sensor.price_import",
        "number_energy_price": None,
        "stat_compensation": None,
        "entity_energy_price_export": "sensor.price_export",
        "number_energy_price_export": None,
        **extra,
    }


SOLAR = {
    "type": "solar",
    "stat_energy_from": "sensor.solar_energy",
    "config_entry_solar_forecast": [FORECAST_ENTRY],
}
DEVICES = [
    # A power sensor set in the dashboard.
    {"stat_consumption": "sensor.ev_energy", "stat_rate": "sensor.ev_power"},
    # No power sensor in the dashboard: the device's own one is used.
    {"stat_consumption": "sensor.heat_pump_energy"},
    # Counted inside the heat pump: left out.
    {
        "stat_consumption": "sensor.compressor_energy",
        "stat_rate": "sensor.compressor_power",
        "included_in_stat": "sensor.heat_pump_energy",
    },
    # A small steady load.
    {"stat_consumption": "sensor.fridge_energy", "stat_rate": "sensor.fridge_power"},
    # A short peak.
    {"stat_consumption": "sensor.kettle_energy", "stat_rate": "sensor.kettle_power"},
    # No power sensor anywhere.
    {"stat_consumption": "sensor.lamp_energy"},
    # An external statistic, not an entity.
    {"stat_consumption": "meter:washer"},
    # The same power sensor twice: listed once.
    {"stat_consumption": "sensor.ev_energy_2", "stat_rate": "sensor.ev_power"},
]


def _register_devices(hass: HomeAssistant) -> None:
    """The heat pump and the lamp as devices with their sensors."""
    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(hass)
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    heat_pump = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "heat_pump")}
    )
    entities.async_get_or_create(
        "sensor",
        "test",
        "hp_energy",
        suggested_object_id="heat_pump_energy",
        device_id=heat_pump.id,
        original_device_class="energy",
    )
    entities.async_get_or_create("switch", "test", "hp_switch", device_id=heat_pump.id)
    entities.async_get_or_create(
        "sensor",
        "test",
        "hp_power",
        suggested_object_id="heat_pump_power",
        device_id=heat_pump.id,
        original_device_class="power",
    )
    lamp = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "lamp")}
    )
    entities.async_get_or_create(
        "sensor",
        "test",
        "lamp_energy",
        suggested_object_id="lamp_energy",
        device_id=lamp.id,
    )
    # An energy sensor without a device.
    entities.async_get_or_create(
        "sensor", "test", "kettle_energy", suggested_object_id="kettle_energy"
    )


def _register_forecast(hass: HomeAssistant) -> None:
    """A solar forecast entry with its sensors."""
    MockConfigEntry(domain="forecast_solar", entry_id=FORECAST_ENTRY).add_to_hass(hass)
    entities = er.async_get(hass)
    entities.async_get_or_create(
        "sensor",
        "forecast_solar",
        f"{FORECAST_ENTRY}_power_production_now",
        config_entry=hass.config_entries.async_get_entry(FORECAST_ENTRY),
        suggested_object_id="power_production_now",
    )
    entities.async_get_or_create(
        "sensor",
        "forecast_solar",
        f"{FORECAST_ENTRY}_energy_production_today_remaining",
        config_entry=hass.config_entries.async_get_entry(FORECAST_ENTRY),
        suggested_object_id="energy_production_today_remaining",
    )


def _import_hours(hass: HomeAssistant, statistic_id: str, kwh: list[float]) -> None:
    """Hourly energy use, in kWh per hour, ending an hour ago."""
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(
        hours=len(kwh)
    )
    total = 0.0
    rows = []
    for hour, used in enumerate(kwh):
        total += used
        rows.append(
            {"start": start + timedelta(hours=hour), "state": total, "sum": total}
        )
    async_import_statistics(
        hass,
        {
            "mean_type": StatisticMeanType.NONE,
            "has_sum": True,
            "name": None,
            "source": "recorder",
            "statistic_id": statistic_id,
            "unit_class": "energy",
            "unit_of_measurement": "kWh",
        },
        rows,
    )


@pytest.mark.asyncio
async def test_suggestions_come_from_the_dashboard_and_the_history(
    recorder_mock, hass: HomeAssistant, hass_storage: dict
):
    """The grid power and price sensors, the forecast's remaining-today
    sensor and the devices that used 1 kWh or more in one hour."""
    _store(
        hass_storage,
        {
            "energy_sources": [_grid(stat_rate="sensor.grid_power"), SOLAR],
            "device_consumption": DEVICES,
        },
    )
    _register_devices(hass)
    _register_forecast(hass)
    _import_hours(hass, "sensor.ev_energy", [0.2, 7.4, 3.0])
    _import_hours(hass, "sensor.heat_pump_energy", [1.2, 0.8])
    _import_hours(hass, "sensor.compressor_energy", [1.1, 0.7])
    _import_hours(hass, "sensor.fridge_energy", [0.1] * 24)
    _import_hours(hass, "sensor.kettle_energy", [0.15, 0.0, 0.2])
    _import_hours(hass, "sensor.ev_energy_2", [2.0])
    await async_wait_recording_done(hass)

    assert await energy_dashboard.async_suggestions(hass) == {
        CONF_EM_P1_ENTITY: "sensor.grid_power",
        CONF_EM_BIG_LOAD_ENTITIES: ["sensor.ev_power", "sensor.heat_pump_power"],
        CONF_EM_FORECAST_ENTITY: "sensor.energy_production_today_remaining",
        CONF_EM_TARIFF_PRICE_ENTITY: "sensor.price_import",
        CONF_EM_TARIFF_FEED_IN_ENTITY: "sensor.price_export",
    }


@pytest.mark.asyncio
async def test_without_the_dashboard_nothing_is_suggested(hass: HomeAssistant):
    """No Energy dashboard settings: no suggestions."""
    assert await energy_dashboard.async_suggestions(hass) == {}
    assert await energy_dashboard.async_solar_forecast(hass) == {}


@pytest.mark.asyncio
async def test_unreadable_settings_suggest_nothing(hass: HomeAssistant):
    """Settings that can't be read are treated as none."""
    with patch(
        "homeassistant.components.energy.data.async_get_manager",
        AsyncMock(side_effect=RuntimeError("broken")),
    ):
        assert await energy_dashboard.async_preferences(hass) == {}


@pytest.mark.asyncio
async def test_without_the_recorder_no_device_is_a_large_load(
    hass: HomeAssistant, hass_storage: dict
):
    """Without history nothing shows a device is a large load."""
    _store(hass_storage, {"energy_sources": [], "device_consumption": DEVICES})
    assert await energy_dashboard.async_suggestions(hass) == {}


def test_settings_of_older_versions_are_read():
    """Grid settings kept in lists, as older Home Assistant versions do."""
    prefs = {
        "energy_sources": [
            {"type": "grid", "power": [{"stat_rate": "meter:grid"}]},
            {
                "type": "grid",
                "flow_from": [{"entity_energy_price": "sensor.price_import"}],
                "flow_to": [{"entity_energy_price": "sensor.price_export"}],
                "power": [{"stat_rate": "sensor.grid_power"}],
            },
        ]
    }
    assert energy_dashboard.grid_power_entity(prefs) == "sensor.grid_power"
    assert energy_dashboard.price_entities(prefs) == (
        "sensor.price_import",
        "sensor.price_export",
    )
    assert energy_dashboard.grid_power_entity({"energy_sources": []}) is None


def test_solar_forecast_entries_are_listed_once():
    """Two solar sources sharing a forecast list it once."""
    prefs = {
        "energy_sources": [
            {**SOLAR, "config_entry_solar_forecast": ["a", "b"]},
            {**SOLAR, "config_entry_solar_forecast": ["b"]},
            {**SOLAR, "config_entry_solar_forecast": None},
        ]
    }
    assert energy_dashboard.solar_forecast_entries(prefs) == ["a", "b"]


@pytest.mark.asyncio
async def test_the_solar_forecasts_are_added_up(
    hass: HomeAssistant, hass_storage: dict
):
    """The forecasts of the dashboard's forecast entries, per hour; missing
    entries, other integrations and empty forecasts add nothing."""
    _store(
        hass_storage,
        {
            "energy_sources": [
                {
                    **SOLAR,
                    "config_entry_solar_forecast": [
                        "east",
                        "west",
                        "empty",
                        "other",
                        "gone",
                    ],
                }
            ],
            "device_consumption": [],
        },
    )
    for entry_id in ("east", "west", "empty"):
        MockConfigEntry(domain="forecast_solar", entry_id=entry_id).add_to_hass(hass)
    MockConfigEntry(domain="other", entry_id="other").add_to_hass(hass)
    forecasts = {
        "east": {"wh_hours": {"2026-12-07T10:00:00+00:00": 300}},
        "west": {
            "wh_hours": {
                "2026-12-07T10:00:00+00:00": 200,
                "2026-12-07T11:00:00+00:00": 100,
            }
        },
        "empty": None,
    }

    async def forecast(_hass, entry_id):
        return forecasts[entry_id]

    with patch(
        "homeassistant.components.energy.websocket_api.async_get_energy_platforms",
        AsyncMock(return_value={"forecast_solar": forecast}),
    ):
        assert await energy_dashboard.async_solar_forecast(hass) == {
            "2026-12-07T10:00:00+00:00": 500.0,
            "2026-12-07T11:00:00+00:00": 100.0,
        }
