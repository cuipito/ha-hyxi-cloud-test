"""The simulated Modbus device through a real Home Assistant: setting one
up, switching an entry to it on reconfigure and back, and its entities."""

from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.hyxi_cloud_dev.const import DOMAIN, device_unique_id

FLOW = "custom_components.hyxi_cloud_dev.config_flow.HyxiConfigFlow"
SIZE = {"sim_pv_peak": 5000, "sim_battery_kwh": 8, "sim_base_load": 300}


async def _start_simulated_setup(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"transport": "modbus"}
    )
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"modbus_type": "simulated"}
    )


def _state_by_unique_id(hass, platform: str, unique_id: str):
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)
    assert entity_id is not None, unique_id
    return hass.states.get(entity_id)


@pytest.mark.asyncio
async def test_set_up_a_simulated_device_and_its_entities(hass):
    result = await _start_simulated_setup(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "modbus_simulated"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"sim_model": "HYX-H8K-HTA", **SIZE}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "HYXI Modbus (simulated HYX-H8K-HTA)"
    entry = result["result"]
    assert entry.unique_id == "simulated:1"
    assert entry.data == {
        "transport": "modbus",
        "modbus_type": "simulated",
        "modbus_unit": 1,
        "modbus_family": "hybrid",
        "sim_model": "HYX-H8K-HTA",
        **SIZE,
    }
    assert entry.state is ConfigEntryState.LOADED

    connection = _state_by_unique_id(
        hass, "sensor", f"{entry.entry_id}_modbus_connection_type"
    )
    assert connection.state == "simulated"
    connectivity = _state_by_unique_id(
        hass, "binary_sensor", f"{entry.entry_id}_connectivity"
    )
    assert connectivity.attributes["connection_target"] == "simulator"

    (device_sn,) = entry.runtime_data.data
    p1 = _state_by_unique_id(
        hass, "sensor", device_unique_id(entry, device_sn, "sim_p1_power")
    )
    assert p1.attributes["unit_of_measurement"] == "W"
    assert (
        float(p1.state) == entry.runtime_data.data[device_sn]["metrics"]["sim_p1_power"]
    )

    coordinator = entry.runtime_data
    (device,) = coordinator.data.values()
    assert device["model"] == "HYX-H8K-HTA"
    assert device["metrics"]["batSoc"] == 60

    # Only one simulated device.
    result = await _start_simulated_setup(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"sim_model": "HYX-H10K-HT", **SIZE}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.asyncio
async def test_a_simulated_halo_uses_the_halo_client(hass):
    result = await _start_simulated_setup(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"sim_model": "HYX-MS3000AC", **SIZE}
    )
    await hass.async_block_till_done()

    entry = result["result"]
    assert entry.data["modbus_family"] == "halo"
    (device,) = entry.runtime_data.data.values()
    assert device["device_type_code"] == "MICRO_STORAGE_ALL_IN_ONE"
    assert device["model"] == "HYX-MS3000AC"


async def _start_reconfigure(hass, entry, modbus_type: str):
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"modbus_type": modbus_type}
    )


@pytest.mark.asyncio
async def test_reconfigure_a_gateway_entry_to_the_simulator_and_back(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="192.168.1.50:502:1",
        data={
            "transport": "modbus",
            "modbus_type": "tcp",
            "modbus_host": "192.168.1.50",
            "modbus_port": 502,
            "modbus_unit": 1,
            "modbus_family": "hybrid",
        },
    )
    entry.add_to_hass(hass)

    result = await _start_reconfigure(hass, entry, "simulated")
    assert result["step_id"] == "reconfigure_simulated"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"sim_model": "HYX-H12K-HT", **SIZE}
    )
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert entry.unique_id == "simulated:1"
    assert entry.data["modbus_type"] == "simulated"
    assert "modbus_host" not in entry.data
    assert entry.title == "HYXI Modbus (simulated HYX-H12K-HT)"
    assert entry.state is ConfigEntryState.LOADED

    # Resizing keeps the entry's own unique id, so it doesn't abort.
    result = await _start_reconfigure(hass, entry, "simulated")
    schema = result["data_schema"].schema
    defaults = {str(key): key.default() for key in schema}
    assert defaults["sim_model"] == "HYX-H12K-HT"
    assert defaults["sim_pv_peak"] == 5000
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**defaults, "sim_battery_kwh": 15}
    )
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["sim_battery_kwh"] == 15

    # Back to a gateway: the simulated entry has no bus to share, so the
    # standalone probe checks the new address.
    result = await _start_reconfigure(hass, entry, "tcp")
    with (
        patch(
            f"{FLOW}._probe_and_detect_modbus_tcp", return_value=(None, "halo", "rtu")
        ),
        patch("custom_components.hyxi_cloud_dev.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"modbus_host": "192.168.1.60", "modbus_port": 502, "modbus_unit": 1},
        )
        await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert entry.unique_id == "192.168.1.60:502:1"
    assert entry.data["modbus_type"] == "tcp"
    assert "sim_model" not in entry.data
