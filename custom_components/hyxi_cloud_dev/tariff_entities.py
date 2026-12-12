"""The Energy Manager's price entities, fed by its TariffManager."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo

from .const import device_unique_id

PRICE_UNIT = "EUR/kWh"


class TariffSensor(SensorEntity):
    """A sensor that reads the Energy Manager's TariffManager."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    # The price list changes every slot and is long; keep it out of history.
    _unrecorded_attributes = frozenset({"prices"})

    def __init__(self, coordinator, sn: str, key: str, device_info: DeviceInfo) -> None:
        """Initialize the sensor for one of the manager's values."""
        self._coordinator = coordinator
        self._attr_unique_id = device_unique_id(coordinator.entry, sn, f"em_{key}")
        self._attr_translation_key = f"em_{key}"
        self._attr_device_info = device_info

    async def async_added_to_hass(self) -> None:
        """Follow the manager's updates."""
        self._coordinator.tariff.register_update_callback(self._updated)

    async def async_will_remove_from_hass(self) -> None:
        """Stop following the manager."""
        self._coordinator.tariff.unregister_update_callback(self._updated)

    @callback
    def _updated(self) -> None:
        self.async_write_ha_state()


class ElectricityPriceSensor(TariffSensor):
    """The all-in import price now, with the coming prices as attributes."""

    _attr_native_unit_of_measurement = PRICE_UNIT
    _attr_suggested_display_precision = 4
    _attr_icon = "mdi:cash-clock"

    def __init__(self, coordinator, sn: str, device_info: DeviceInfo) -> None:
        """Initialize."""
        super().__init__(coordinator, sn, "electricity_price", device_info)

    @property
    def native_value(self) -> float | None:
        """The price now."""
        return self._coordinator.tariff.current_price()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The coming prices and today's figures."""
        return self._coordinator.tariff.price_attributes()


class FeedInPriceSensor(TariffSensor):
    """The feed-in price now, with the coming prices as attributes. While net
    metering lasts the feed-in price is the import price, so it shows no
    value (status net_metering) rather than a copy of Electricity Price."""

    _attr_native_unit_of_measurement = PRICE_UNIT
    _attr_suggested_display_precision = 4
    _attr_icon = "mdi:cash-plus"

    def __init__(self, coordinator, sn: str, device_info: DeviceInfo) -> None:
        """Initialize."""
        super().__init__(coordinator, sn, "feed_in_price", device_info)

    @property
    def native_value(self) -> float | None:
        """The feed-in price now; none while it is the import price."""
        tariff = self._coordinator.tariff
        if tariff.feed_in_copies_import():
            return None
        return tariff.current_feed_in_price()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The coming feed-in prices and today's figures."""
        return self._coordinator.tariff.feed_in_attributes()


def tariff_sensors(coordinator, sn: str, device_info: DeviceInfo) -> list[SensorEntity]:
    """The price entities, when the Energy Manager reads prices."""
    if getattr(coordinator, "tariff", None) is None:
        return []
    return [
        ElectricityPriceSensor(coordinator, sn, device_info),
        FeedInPriceSensor(coordinator, sn, device_info),
    ]
