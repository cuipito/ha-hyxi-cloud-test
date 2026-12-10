"""Integration tests for the Energy Manager's options."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant import data_entry_flow
from homeassistant.core import HomeAssistant

from custom_components.hyxi_cloud_dev.const import (
    CONF_EM_AI_LOAD_ENTITIES,
    CONF_EM_BIG_LOAD_ENTITIES,
    CONF_EM_DRY_RUN,
    CONF_EM_EXTRA_PV_ENTITIES,
    CONF_EM_FORECAST_ENTITY,
    CONF_EM_FORECAST_POWER_ENTITY,
    CONF_EM_INVERTER_SN,
    CONF_EM_P1_ENTITY,
    default_entry_options,
)
from tests.integration.entries import cloud_entry, serve_devices

HYBRID = {
    "device_name": "Inverter",
    "model": "HYX-H10K-HT",
    "device_type_code": "HYBRID_INVERTER",
    "metrics": {"batSoc": "50"},
}


@pytest.fixture
def client():
    """The mocked HyxiApiClient the entry gets."""
    with patch("custom_components.hyxi_cloud_dev.HyxiApiClient") as client_class:
        mock_client = AsyncMock()
        mock_client.compute_derived_metrics = MagicMock(return_value={})
        mock_client.list_subscriptions.return_value = []
        client_class.return_value = mock_client
        yield mock_client


async def _open_energy_manager(hass: HomeAssistant, entry) -> dict:
    """Open the options and turn the Energy Manager on, returning its form."""
    form = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(
        form["flow_id"], form["data_schema"]({"enable_energy_manager": True})
    )
    assert form["step_id"] == "energy_manager"
    return form


def _suggested(form: dict, field: str):
    return next(
        (key.description or {}).get("suggested_value")
        for key in form["data_schema"].schema
        if key == field
    )


async def _submit_energy_manager(
    hass: HomeAssistant,
    form: dict,
    other_pv: list[str],
    big_loads: list[str] | None = None,
):
    """Submit the Energy Manager's settings, leaving the forecast empty."""
    result = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            CONF_EM_P1_ENTITY: "sensor.p1_meter",
            CONF_EM_EXTRA_PV_ENTITIES: other_pv,
            CONF_EM_BIG_LOAD_ENTITIES: big_loads or [],
            CONF_EM_INVERTER_SN: "SN_HYB",
            CONF_EM_DRY_RUN: True,
        },
    )
    await hass.async_block_till_done()
    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control")
async def test_other_pv_inverters_are_saved_and_reach_the_engine(
    hass: HomeAssistant, client
):
    """Other PV inverters chosen in the Energy Manager's options reach its
    engine, the form suggests them again, and clearing them removes them;
    the form saves with the optional forecast left empty."""
    entry = cloud_entry(hass)
    hass.config_entries.async_update_entry(
        entry, options={"enable_battery_control": True}
    )
    serve_devices(client, {"SN_HYB": HYBRID})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    form = await _open_energy_manager(hass, entry)
    assert _suggested(form, CONF_EM_EXTRA_PV_ENTITIES) is None
    await _submit_energy_manager(hass, form, ["sensor.solaredge_power"])

    assert entry.options[CONF_EM_EXTRA_PV_ENTITIES] == ["sensor.solaredge_power"]
    assert entry.runtime_data.engine._extra_pv_entities == ("sensor.solaredge_power",)

    form = await _open_energy_manager(hass, entry)
    assert _suggested(form, CONF_EM_EXTRA_PV_ENTITIES) == ["sensor.solaredge_power"]
    await _submit_energy_manager(hass, form, [])

    assert CONF_EM_EXTRA_PV_ENTITIES not in entry.options
    assert entry.runtime_data.engine._extra_pv_entities == ()


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control")
async def test_large_loads_are_saved_and_reach_the_engine(hass: HomeAssistant, client):
    """Large loads chosen in the Energy Manager's options reach its engine,
    the form suggests them again, and clearing them removes them."""
    entry = cloud_entry(hass)
    hass.config_entries.async_update_entry(
        entry, options={"enable_battery_control": True}
    )
    serve_devices(client, {"SN_HYB": HYBRID})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    loads = ["sensor.ev_charger_power", "sensor.heat_pump_power"]
    form = await _open_energy_manager(hass, entry)
    assert _suggested(form, CONF_EM_BIG_LOAD_ENTITIES) is None
    await _submit_energy_manager(hass, form, [], loads)

    assert entry.options[CONF_EM_BIG_LOAD_ENTITIES] == loads
    assert entry.runtime_data.engine._big_load_entities == tuple(loads)

    form = await _open_energy_manager(hass, entry)
    assert _suggested(form, CONF_EM_BIG_LOAD_ENTITIES) == loads
    await _submit_energy_manager(hass, form, [])

    assert CONF_EM_BIG_LOAD_ENTITIES not in entry.options
    assert entry.runtime_data.engine._big_load_entities == ()


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control")
async def test_empty_fields_are_filled_in_from_the_energy_dashboard(
    hass: HomeAssistant, client
):
    """The Energy dashboard's settings fill in the empty fields; saved
    settings win. The large loads field takes several sensors of any kind."""
    entry = cloud_entry(hass)
    hass.config_entries.async_update_entry(
        entry, options={"enable_battery_control": True}
    )
    serve_devices(client, {"SN_HYB": HYBRID})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    dashboard = {
        CONF_EM_P1_ENTITY: "sensor.grid_power",
        CONF_EM_BIG_LOAD_ENTITIES: ["sensor.ev_power", "sensor.heat_pump_power"],
        CONF_EM_FORECAST_ENTITY: "sensor.solar_remaining_today",
    }

    with patch(
        "custom_components.hyxi_cloud_dev.energy_dashboard.async_suggestions",
        AsyncMock(return_value=dashboard),
    ) as suggestions:
        form = await _open_energy_manager(hass, entry)
        assert _suggested(form, CONF_EM_P1_ENTITY) == "sensor.grid_power"
        assert _suggested(form, CONF_EM_BIG_LOAD_ENTITIES) == [
            "sensor.ev_power",
            "sensor.heat_pump_power",
        ]
        assert (
            _suggested(form, CONF_EM_FORECAST_ENTITY) == "sensor.solar_remaining_today"
        )
        large_loads = next(
            value
            for key, value in form["data_schema"].schema.items()
            if key == CONF_EM_BIG_LOAD_ENTITIES
        )
        assert large_loads.config["multiple"] is True
        assert large_loads.config["domain"] == ["sensor"]
        assert "device_class" not in large_loads.config
        await _submit_energy_manager(hass, form, [], ["sensor.ev_power"])

        form = await _open_energy_manager(hass, entry)
        assert _suggested(form, CONF_EM_P1_ENTITY) == "sensor.p1_meter"
        assert _suggested(form, CONF_EM_BIG_LOAD_ENTITIES) == ["sensor.ev_power"]
    assert entry.options[CONF_EM_BIG_LOAD_ENTITIES] == ["sensor.ev_power"]
    assert suggestions.await_count == 2


@pytest.mark.asyncio
async def test_migration_removes_the_former_forecast_power_option(
    hass: HomeAssistant, client
):
    """Migrating an entry from 2.1 removes the former "Solar Forecast Current
    Power" option, keeping its other options, before the coordinator reads
    them."""
    entry = cloud_entry(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_EM_FORECAST_POWER_ENTITY: "sensor.power_production_now",
            "update_interval": 5,
        },
        version=2,
        minor_version=1,
    )
    serve_devices(client, {"SN_HYB": HYBRID})

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert (entry.version, entry.minor_version) == (2, 4)
    assert entry.options == {
        **default_entry_options(modbus=False),
        "update_interval": 5,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("large_loads", "planner_loads", "expected"),
    [
        (
            ["sensor.ev_power"],
            ["sensor.ev_power", "sensor.dryer_power", "switch.dryer"],
            ["sensor.ev_power", "sensor.dryer_power"],
        ),
        (None, ["sensor.oven_power"], ["sensor.oven_power"]),
        (None, ["switch.dryer"], None),
        (None, None, None),
    ],
)
async def test_migration_moves_the_planner_loads_into_the_large_loads(
    hass: HomeAssistant, client, large_loads, planner_loads, expected
):
    """Migrating an entry from 2.3 moves the AI planner's "Other loads" power
    sensors into the Energy Manager's large loads, once each, drops its
    switches and removes the planner's list, before the coordinator reads
    the options."""
    options: dict = {"update_interval": 5}
    if large_loads is not None:
        options[CONF_EM_BIG_LOAD_ENTITIES] = large_loads
    if planner_loads is not None:
        options[CONF_EM_AI_LOAD_ENTITIES] = planner_loads
    entry = cloud_entry(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={**default_entry_options(modbus=False), **options},
        version=2,
        minor_version=3,
    )
    serve_devices(client, {"SN_HYB": HYBRID})

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert (entry.version, entry.minor_version) == (2, 4)
    assert CONF_EM_AI_LOAD_ENTITIES not in entry.options
    assert entry.options.get(CONF_EM_BIG_LOAD_ENTITIES) == expected
    assert entry.options["update_interval"] == 5
