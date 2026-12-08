"""The Comfort and cost preview sensor the dashboard card (card.py) reads:
the coming prices and what every slider position would do
(comfort_preview.py), and the slider entities the card drives.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import Event, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import (
    EventStateChangedData,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from . import ai_plan, card, comfort_preview
from .ai_entities import planner_of
from .const import (
    DOMAIN,
    EM_AI_DEFAULT_HORIZON,
    device_unique_id,
    ev_charger_configured,
)

# How often the preview moves on with the clock, besides price updates.
REFRESH = timedelta(minutes=5)


class ComfortPreviewSensor(SensorEntity):
    """The coming hours and what every slider position would do, for the
    dashboard card; its state is how many coming hours have a price."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:tune-variant"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _unrecorded_attributes = frozenset({"hours", "heat_pump", "ev"})

    def __init__(self, coordinator, sn: str, device_info: DeviceInfo) -> None:
        """Initialize."""
        self._coordinator = coordinator
        self._sn = sn
        self._attr_unique_id = device_unique_id(
            coordinator.entry, sn, "em_comfort_preview"
        )
        self._attr_translation_key = "em_comfort_preview"
        self._attr_device_info = device_info
        self._preview: dict[str, Any] = {}

    def _setting_entity(self, key: str) -> str | None:
        """The entity_id of one of the Energy Manager's number entities."""
        unique_id = device_unique_id(self._coordinator.entry, self._sn, f"em_{key}")
        return er.async_get(self.hass).async_get_entity_id("number", DOMAIN, unique_id)

    async def async_added_to_hass(self) -> None:
        """Follow the prices, the planner, the target temperature and the
        clock."""
        tariff = self._coordinator.tariff
        tariff.register_update_callback(self._refresh)
        self.async_on_remove(lambda: tariff.unregister_update_callback(self._refresh))
        planner = planner_of(self._coordinator)
        if planner is not None:
            planner.register_update_callback(self._refresh)
            self.async_on_remove(
                lambda: planner.unregister_update_callback(self._refresh)
            )
            watched = [
                entity_id
                for entity_id in (
                    planner.climate_entity,
                    self._setting_entity("ai_target_temperature"),
                )
                if entity_id
            ]
            if watched:
                self.async_on_remove(
                    async_track_state_change_event(
                        self.hass, watched, self._state_changed
                    )
                )
        self.async_on_remove(async_track_time_interval(self.hass, self._tick, REFRESH))
        self._update_preview()
        entity_id = self.entity_id
        await card.async_show_panel(self.hass, entity_id)
        self.async_on_remove(lambda: card.hide_panel(self.hass, entity_id))

    @callback
    def _state_changed(self, _event: Event[EventStateChangedData]) -> None:
        self._refresh()

    @callback
    def _tick(self, _now: datetime) -> None:
        self._refresh()

    @callback
    def _refresh(self) -> None:
        self._update_preview()
        self.async_write_ha_state()

    def _update_preview(self, now: datetime | None = None) -> None:
        now = now or dt_util.utcnow()
        planner = planner_of(self._coordinator)
        horizon = (
            planner.horizon
            if planner is not None
            else timedelta(hours=EM_AI_DEFAULT_HORIZON)
        )
        rows = ai_plan.hourly_prices(
            self._coordinator.tariff.import_slots,
            [],
            now,
            horizon,
            dt_util.get_default_time_zone(),
        )
        prices = [row["import"] for row in rows]
        preview: dict[str, Any] = {
            "card": card.CARD_ELEMENT,
            "hours": comfort_preview.hours(rows),
        }
        inputs = planner.heating_preview_inputs() if planner is not None else None
        if inputs is not None:
            target, minimum, rated_w = inputs
            preview["heat_pump"] = {
                "setting_entity": self._setting_entity("ai_comfort"),
                "comfort_end": "low"
                if ai_plan.SLIDER_COMFORT_END == ai_plan.COMFORT_MIN
                else "high",
                "target": target,
                "minimum": minimum,
                "rated_w": rated_w,
                "levels": comfort_preview.heating_levels(
                    prices, target, minimum, rated_w
                ),
            }
        ev = self._ev()
        if ev is not None:
            top_w = ev.config.watts(ev.config.top_current_a)
            preview["ev"] = {
                "setting_entity": self._setting_entity("ev_charge_level"),
                "top_w": round(top_w),
                "levels": comfort_preview.ev_levels(prices, top_w, ev.grid_allowance_w),
            }
        self._preview = preview

    def _ev(self):
        engine = self._coordinator.engine
        return engine.ev if engine else None

    @property
    def native_value(self) -> int:
        """How many coming hours have a price."""
        return len(self._preview.get("hours", []))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The preview the card draws."""
        return self._preview


def card_sensors(coordinator, sn: str, device_info: DeviceInfo) -> list[SensorEntity]:
    """The preview sensor, when the Energy Manager reads prices and has a
    heat pump or an EV charger to show."""
    if getattr(coordinator, "tariff", None) is None:
        return []
    planner = planner_of(coordinator)
    heat_pump = planner is not None and planner.has_heat_pump
    if not (heat_pump or ev_charger_configured(coordinator.entry.options)):
        return []
    return [ComfortPreviewSensor(coordinator, sn, device_info)]
