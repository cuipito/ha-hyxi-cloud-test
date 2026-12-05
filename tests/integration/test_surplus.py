"""Integration tests for the Energy Manager's usable-surplus entities."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.hyxi_cloud_dev.const import (
    CONF_EM_DRY_RUN,
    CONF_EM_ENABLED,
    CONF_EM_INVERTER_SN,
    CONF_EM_P1_ENTITY,
)
from tests.integration.entries import cloud_entry, lookup_entity_id, serve_devices

SN = "SN_HYB"


@pytest.fixture
def client():
    """The mocked HyxiApiClient the entry gets."""
    with patch("custom_components.hyxi_cloud_dev.HyxiApiClient") as client_class:
        mock_client = AsyncMock()
        mock_client.compute_derived_metrics = MagicMock(return_value={})
        mock_client.list_subscriptions.return_value = []
        client_class.return_value = mock_client
        yield mock_client


async def _set_number(hass: HomeAssistant, entry, key: str, value: float) -> None:
    entity_id = lookup_entity_id(hass, entry, "number", SN, f"em_{key}")
    assert entity_id is not None, key
    await hass.services.async_call(
        "number", "set_value", {"entity_id": entity_id, "value": value}, blocking=True
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control")
async def test_usable_surplus_and_surplus_available_follow_the_grid(
    hass: HomeAssistant, client
):
    """The EM publishes the power left after the battery's share as a power
    sensor, and a binary sensor that switches with hysteresis on it."""
    hass.states.async_set("sensor.p1_meter", "0", {"unit_of_measurement": "W"})
    entry = cloud_entry(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={
            "enable_battery_control": True,
            CONF_EM_ENABLED: True,
            CONF_EM_INVERTER_SN: SN,
            CONF_EM_P1_ENTITY: "sensor.p1_meter",
            CONF_EM_DRY_RUN: True,
            # Large enough that the night reserve is met at 60% SOC.
            "em_battery_capacity_override": True,
            "em_battery_capacity_wh": 50000,
        },
    )
    serve_devices(
        client,
        {
            SN: {
                "device_name": "Inverter",
                "model": "HYX-H10K-HT",
                "device_type_code": "HYBRID_INVERTER",
                "metrics": {"batSoc": "60", "bat_charging": "800"},
            }
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    engine = entry.runtime_data.engine
    usable_id = lookup_entity_id(hass, entry, "sensor", SN, "em_usable_surplus")
    available_id = lookup_entity_id(
        hass, entry, "binary_sensor", SN, "em_surplus_available"
    )
    assert usable_id and available_id
    assert hass.states.get(usable_id).attributes["unit_of_measurement"] == "W"

    await _set_number(hass, entry, "surplus_on_delay", 0)
    await _set_number(hass, entry, "surplus_off_delay", 0)
    await _set_number(hass, entry, "surplus_on_threshold", 2000)
    await _set_number(hass, entry, "surplus_off_threshold", -300)

    # Exporting 1.5 kW while the battery charges with 0.8 kW: 2.3 kW spare.
    hass.states.async_set("sensor.p1_meter", "-1500", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    engine._loop_tick(None)
    await hass.async_block_till_done()
    assert float(hass.states.get(usable_id).state) == pytest.approx(2300)
    assert hass.states.get(available_id).state == "on"

    # The load starts and eats the export: inside the band, it stays on.
    engine._p1_buffer.clear()
    hass.states.async_set("sensor.p1_meter", "200", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    engine._loop_tick(None)
    await hass.async_block_till_done()
    assert float(hass.states.get(usable_id).state) == pytest.approx(600)
    assert hass.states.get(available_id).state == "on"

    # A battery reserve takes the battery's charge back out of the surplus,
    # and the shortfall below the off threshold switches it off.
    await _set_number(hass, entry, "surplus_battery_reserve", 1500)
    engine._loop_tick(None)
    await hass.async_block_till_done()
    assert float(hass.states.get(usable_id).state) == 0
    assert hass.states.get(available_id).state == "off"
