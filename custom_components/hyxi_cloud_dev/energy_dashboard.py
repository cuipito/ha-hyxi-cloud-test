"""Settings read from Home Assistant's own Energy dashboard.

The Energy Manager's options flow fills its empty fields from what the
Energy dashboard already holds: the grid power sensor, the power sensors of
the monitored devices whose history shows they are large loads, the solar
forecast and the price sensors. The AI
planner reads the dashboard's solar forecast when it has no forecast sensor
of its own.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant, valid_entity_id
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import (
    CONF_EM_BIG_LOAD_ENTITIES,
    CONF_EM_FORECAST_ENTITY,
    CONF_EM_P1_ENTITY,
    CONF_EM_TARIFF_FEED_IN_ENTITY,
    CONF_EM_TARIFF_PRICE_ENTITY,
)

_LOGGER = logging.getLogger(__name__)

# Unique-id endings of the "solar energy remaining today" sensors of the
# forecast integrations the Energy dashboard links to.
_REMAINING_TODAY_SUFFIXES = ("today_remaining", "remaining_today")

# A monitored device is suggested as a large load when it used this much
# energy (kWh) in one hour within this period.
LARGE_LOAD_KWH = 1.0
LARGE_LOAD_HISTORY = timedelta(days=30)


async def async_preferences(hass: HomeAssistant) -> Mapping[str, Any]:
    """The Energy dashboard's saved settings; empty when it isn't set up."""
    # Imported here: the energy integration loads the recorder's modules.
    from homeassistant.components.energy.data import (
        async_get_manager,
    )

    try:
        manager = await async_get_manager(hass)
    # The dashboard is only a convenience: any failure means no settings.
    except Exception:  # pylint: disable=broad-exception-caught
        _LOGGER.debug("Energy dashboard settings unavailable", exc_info=True)
        return {}
    return manager.data or {}


def _entity(value: Any) -> str | None:
    """An entity id, or None for an external statistic or nothing."""
    return value if isinstance(value, str) and valid_entity_id(value) else None


def _sources(prefs: Mapping[str, Any], kind: str) -> list[Mapping[str, Any]]:
    return [
        source
        for source in prefs.get("energy_sources", [])
        if source.get("type") == kind
    ]


def grid_power_entity(prefs: Mapping[str, Any]) -> str | None:
    """The grid's power sensor (positive while importing)."""
    for grid in _sources(prefs, "grid"):
        if entity := _entity(grid.get("stat_rate")):
            return entity
        # Older Home Assistant versions keep grid settings in lists.
        for power in grid.get("power", []):
            if entity := _entity(power.get("stat_rate")):
                return entity
    return None


def price_entities(prefs: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """The grid's import and export price sensors."""
    import_price = export_price = None
    for grid in _sources(prefs, "grid"):
        import_price = import_price or _entity(grid.get("entity_energy_price"))
        export_price = export_price or _entity(grid.get("entity_energy_price_export"))
        for flow in grid.get("flow_from", []):
            import_price = import_price or _entity(flow.get("entity_energy_price"))
        for flow in grid.get("flow_to", []):
            export_price = export_price or _entity(flow.get("entity_energy_price"))
    return import_price, export_price


def solar_forecast_entries(prefs: Mapping[str, Any]) -> list[str]:
    """Config entry ids of the solar forecasts the dashboard shows."""
    entries: list[str] = []
    for solar in _sources(prefs, "solar"):
        for entry_id in solar.get("config_entry_solar_forecast") or []:
            if entry_id not in entries:
                entries.append(entry_id)
    return entries


def _power_sensor_of_device(registry: er.EntityRegistry, entity_id: str) -> str | None:
    """A power sensor on the same device as an energy sensor."""
    entry = registry.async_get(entity_id)
    if entry is None or entry.device_id is None:
        return None
    for candidate in er.async_entries_for_device(registry, entry.device_id):
        if (
            candidate.domain == "sensor"
            and (candidate.device_class or candidate.original_device_class) == "power"
        ):
            return candidate.entity_id
    return None


def _device_power_entities(
    hass: HomeAssistant, prefs: Mapping[str, Any]
) -> list[tuple[str, str]]:
    """The dashboard's monitored devices: energy statistic and power sensor.

    A device counted inside another listed device is left out, so nothing
    is counted twice. A device without a power sensor in the dashboard gets
    the power sensor of the same device, when it has one.
    """
    devices = prefs.get("device_consumption", [])
    listed = {device.get("stat_consumption") for device in devices}
    registry = er.async_get(hass)
    found: list[tuple[str, str]] = []
    for device in devices:
        energy = device.get("stat_consumption")
        if not isinstance(energy, str) or device.get("included_in_stat") in listed:
            continue
        power = _entity(device.get("stat_rate"))
        if power is None and valid_entity_id(energy):
            power = _power_sensor_of_device(registry, energy)
        if power and all(power != known for _, known in found):
            found.append((energy, power))
    return found


async def _async_hourly_peaks(
    hass: HomeAssistant, statistic_ids: set[str]
) -> dict[str, float]:
    """The most energy (kWh) each statistic used in one hour lately."""
    # Imported here: the recorder isn't loaded where Home Assistant runs
    # without it.
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import (
        statistics_during_period,
    )

    try:
        rows = await get_instance(hass).async_add_executor_job(
            statistics_during_period,
            hass,
            dt_util.utcnow() - LARGE_LOAD_HISTORY,
            None,
            statistic_ids,
            "hour",
            {"energy": "kWh"},
            {"change"},
        )
    # The history is only a convenience: any failure means no history.
    except Exception:  # pylint: disable=broad-exception-caught
        _LOGGER.debug("Energy history unavailable", exc_info=True)
        return {}
    return {
        statistic_id: max((row.get("change") or 0.0 for row in hours), default=0.0)
        for statistic_id, hours in rows.items()
    }


async def async_large_load_entities(
    hass: HomeAssistant, prefs: Mapping[str, Any]
) -> list[str]:
    """Power sensors of the dashboard's devices that are large loads.

    A device is a large load when it used at least LARGE_LOAD_KWH in one
    hour of the last LARGE_LOAD_HISTORY: a steady draw of a kilowatt or more
    for a whole hour. Short peaks, such as a kettle's, and small steady
    loads, such as a fridge, stay below that.
    """
    devices = _device_power_entities(hass, prefs)
    if not devices:
        return []
    peaks = await _async_hourly_peaks(hass, {energy for energy, _ in devices})
    return [
        power for energy, power in devices if peaks.get(energy, 0.0) >= LARGE_LOAD_KWH
    ]


def forecast_remaining_entity(
    hass: HomeAssistant, prefs: Mapping[str, Any]
) -> str | None:
    """The "solar energy remaining today" sensor of the dashboard's forecast."""
    registry = er.async_get(hass)
    for entry_id in solar_forecast_entries(prefs):
        for entry in er.async_entries_for_config_entry(registry, entry_id):
            if entry.domain == "sensor" and entry.unique_id.endswith(
                _REMAINING_TODAY_SUFFIXES
            ):
                return entry.entity_id
    return None


async def async_suggestions(hass: HomeAssistant) -> dict[str, Any]:
    """Energy Manager settings taken from the Energy dashboard, by option key.

    Only settings the dashboard has are included.
    """
    prefs = await async_preferences(hass)
    import_price, export_price = price_entities(prefs)
    suggestions: dict[str, Any] = {
        CONF_EM_P1_ENTITY: grid_power_entity(prefs),
        CONF_EM_BIG_LOAD_ENTITIES: await async_large_load_entities(hass, prefs),
        CONF_EM_FORECAST_ENTITY: forecast_remaining_entity(hass, prefs),
        CONF_EM_TARIFF_PRICE_ENTITY: import_price,
        CONF_EM_TARIFF_FEED_IN_ENTITY: export_price,
    }
    return {key: value for key, value in suggestions.items() if value}


async def async_solar_forecast(hass: HomeAssistant) -> dict[str, float]:
    """The dashboard's solar forecast: Wh per hour by start time (ISO).

    Forecasts of several entries (such as two roof planes) are added up.
    Empty when the dashboard has no solar forecast.
    """
    entry_ids = solar_forecast_entries(await async_preferences(hass))
    if not entry_ids:
        return {}
    from homeassistant.components.energy.websocket_api import (
        async_get_energy_platforms,
    )

    platforms = await async_get_energy_platforms(hass)
    total: dict[str, float] = {}
    for entry_id in entry_ids:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain not in platforms:
            continue
        forecast = await platforms[entry.domain](hass, entry_id)
        if forecast is None:
            continue
        for start, wh in forecast["wh_hours"].items():
            total[start] = total.get(start, 0.0) + float(wh)
    return total
