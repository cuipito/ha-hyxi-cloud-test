"""The Comfort and cost preview sensor the dashboard card (card.py) reads:
the coming prices and what every slider position would do
(comfort_preview.py), and the slider entities the card drives.
"""

from __future__ import annotations

import logging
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
from .ai_plan import BatteryAction
from .const import (
    DOMAIN,
    EM_AI_DEFAULT_HORIZON,
    device_unique_id,
)
from .tariff import Advice

_LOGGER = logging.getLogger(__name__)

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
    _unrecorded_attributes = frozenset({"hours", "heat_pump", "ev", "plan"})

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
        self._unwatch: Any = None

    def _setting_entity(self, key: str, platform: str = "number") -> str | None:
        """The entity_id of one of the Energy Manager's number (or other
        platform's) entities."""
        unique_id = device_unique_id(self._coordinator.entry, self._sn, f"em_{key}")
        return er.async_get(self.hass).async_get_entity_id(platform, DOMAIN, unique_id)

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
        self._watch()
        # The settings' number entities are added after this sensor on a
        # first setup; follow them once they are registered.
        self.async_on_remove(
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, self._registry_updated
            )
        )
        self.async_on_remove(self._stop_watching)
        self.async_on_remove(async_track_time_interval(self.hass, self._tick, REFRESH))
        await self._async_load_usage(dt_util.utcnow())
        self._update_preview()
        entity_id = self.entity_id
        await card.async_show_panel(self.hass, entity_id)
        self.async_on_remove(lambda: card.hide_panel(self.hass, entity_id))

    def _watch(self) -> None:
        """Follow the thermostat, the car and the settings' entities."""
        self._stop_watching()
        planner = planner_of(self._coordinator)
        watched: list[str | None] = []
        if planner is not None:
            watched += [
                planner.climate_entity,
                self._setting_entity("ai_target_temperature"),
            ]
        ev = self._ev()
        if ev is not None and ev.config.car_soc_entity:
            watched += [
                ev.config.car_soc_entity,
                ev.config.connected_entity,
                self._setting_entity("ev_target_soc"),
                self._setting_entity("ev_ready_by"),
                self._setting_entity("ev_ready_by_enabled", "switch"),
            ]
        if entity_ids := [entity_id for entity_id in watched if entity_id]:
            self._unwatch = async_track_state_change_event(
                self.hass, entity_ids, self._state_changed
            )

    @callback
    def _stop_watching(self) -> None:
        if self._unwatch is not None:
            self._unwatch()
            self._unwatch = None

    @callback
    def _registry_updated(
        self, event: Event[er.EventEntityRegistryUpdatedData]
    ) -> None:
        if event.data["action"] == "create" and event.data["entity_id"].startswith(
            ("number.", "switch.")
        ):
            self._watch()
            self._refresh()

    @callback
    def _state_changed(self, _event: Event[EventStateChangedData]) -> None:
        self._refresh()

    async def _tick(self, now: datetime) -> None:
        planner = planner_of(self._coordinator)
        if planner is not None:
            await planner.usage.async_refresh(now)
        self._refresh()

    async def _async_load_usage(self, now: datetime) -> None:
        """Make the heat pump's usage guess (heat_usage.py)."""
        planner = planner_of(self._coordinator)
        if planner is not None:
            await planner.usage.async_load(now)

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
        tariff = self._coordinator.tariff
        rows = ai_plan.hourly_prices(
            tariff.import_slots,
            tariff.export_slots,
            now,
            horizon,
            dt_util.get_default_time_zone(),
        )
        starts = [datetime.fromisoformat(row["start"]) for row in rows]
        prices = [row["import"] for row in rows]
        preview: dict[str, Any] = {
            "card": card.CARD_ELEMENT,
            "hours": comfort_preview.hours(rows),
        }
        inputs = planner.heating_preview_inputs() if planner is not None else None
        if inputs is not None:
            target, minimum, rated_w = inputs
            heat_usage = planner.usage
            usage = comfort_preview.guessed_usage(starts, heat_usage.profile)
            outdoor = heat_usage.outdoor(starts)
            model = heat_usage.model if outdoor is not None else None
            preview["heat_pump"] = {
                "setting_entity": self._setting_entity("ai_comfort"),
                "comfort_end": "low"
                if ai_plan.SLIDER_COMFORT_END == ai_plan.COMFORT_MIN
                else "high",
                "target": target,
                "minimum": minimum,
                "rated_w": rated_w,
                "usage": usage,
                "usage_source": "temperature"
                if model is not None
                else "history"
                if usage is not None
                else "rated",
                "model": model.as_dict() if model is not None else None,
                "outdoor": outdoor if model is not None else None,
                "outdoor_source": "forecast"
                if starts
                and all(start in heat_usage.outdoor_forecast for start in starts)
                else "now",
                "levels": comfort_preview.heating_levels(
                    prices,
                    comfort_preview.HeatingInputs(
                        target, minimum, rated_w, usage, model, outdoor
                    ),
                ),
            }
        ev = self._ev()
        if ev is not None:
            top_w = ev.config.watts(ev.config.top_current_a)
            preview["ev"] = {
                "setting_entity": self._setting_entity("ev_charge_level"),
                "top_w": round(top_w),
                "levels": comfort_preview.ev_levels(prices, top_w, ev.grid_allowance_w),
                "best": comfort_preview.best_windows(prices, top_w),
            }
            if (car := ev.car()) is not None:
                preview["ev"]["car"] = {
                    "target_entity": self._setting_entity("ev_target_soc"),
                    **comfort_preview.car_charge(prices, top_w, car),
                }
            if ev.config.car_soc_entity:
                preview["ev"]["ready_by"] = self._ready_by(ev, planner, starts, now)
        preview["battery"] = self._battery(planner, starts, rows, now)
        if planner is not None and (joint := planner.joint_attributes()) is not None:
            preview["plan"] = {
                **joint,
                "follow": bool(self._coordinator.engine.em_param("ai_follow_plan")),
            }
        self._preview = preview

    def _battery(
        self, planner, starts: list[datetime], rows: list[dict[str, Any]], now: datetime
    ) -> dict[str, Any]:
        """When the battery charges from the grid and sells to it over the
        coming hours: by the AI plan while the Energy Manager follows it,
        else by the price advice (which the Energy Manager doesn't act on by
        itself)."""
        engine = self._coordinator.engine
        tariff = self._coordinator.tariff
        econ = tariff.economics
        plan = planner.plan if planner is not None else None
        follow = plan is not None and bool(engine.em_param("ai_follow_plan"))
        if follow:
            entries = self._plan_entries(plan, engine, rows, econ)
        else:
            entries = [
                (
                    slot.start,
                    "charge" if slot.advice is Advice.GRID_CHARGE else "export",
                    slot.energy_wh / 1000,
                    slot.price,
                )
                for slot in tariff.battery_schedule(now)
            ]
        return {
            "source": "ai_plan" if follow else "advice",
            "acted_on": follow,
            "grid_charge": econ.grid_charge,
            "export": econ.export,
            **comfort_preview.battery_hours(starts, entries),
        }

    @staticmethod
    def _plan_entries(
        plan, engine, rows, econ
    ) -> list[tuple[datetime, str, float, float]]:
        """The AI plan's grid charging (charge slots, when charging from the
        grid is allowed) and selling (discharge slots, when selling is
        allowed), at the plan's power or the battery's top power."""
        battery = engine.battery_view()
        prices = {
            datetime.fromisoformat(row["start"]): (row["import"], row["export"])
            for row in rows
        }
        entries = []
        for slot in plan.slots:
            hours = (slot.end - slot.start).total_seconds() / 3600
            import_price, export_price = prices.get(slot.start, (None, None))
            if slot.battery is BatteryAction.CHARGE and econ.grid_charge:
                action, top_w, price = "charge", battery.max_charge_w, import_price
            elif slot.battery is BatteryAction.DISCHARGE and econ.export:
                action, top_w, price = "export", battery.max_discharge_w, export_price
            else:
                continue
            if price is None:
                continue
            kwh = min(slot.power_w or top_w, top_w) * hours / 1000
            entries.append((slot.start, action, kwh, price))
        return entries

    def _ready_by(
        self, ev, planner, starts: list[datetime], now: datetime
    ) -> dict[str, Any]:
        """Charging the car by its ready time: the switch, the ready time,
        whether a car is connected, and the hours it charges in (indexes
        into the coming hours): the followed plan's when it places the car,
        else the cheapest hours before the ready time (ev_schedule.py)."""
        engine = self._coordinator.engine
        schedule = ev.ready_schedule(now)
        follows_plan = (
            planner is not None
            and planner.plans_car
            and planner.plan is not None
            and bool(engine.em_param("ai_follow_plan"))
        )
        if follows_plan:
            spans = [
                (window.start, window.end)
                for window in planner.plan.loads
                if window.entity_id == ev.config.switch_entity
            ]
        else:
            spans = [
                (hour.start, hour.end) for hour in (schedule.hours if schedule else ())
            ]
        charge_hours = [
            index
            for index, start in enumerate(starts)
            if any(begin < start + ai_plan.SLOT and end > start for begin, end in spans)
        ]
        return {
            "switch_entity": self._setting_entity("ev_ready_by_enabled", "switch"),
            "ready_entity": self._setting_entity("ev_ready_by"),
            "enabled": ev.ready_by_enabled,
            "ready": ev.ready_time(now).isoformat(),
            "connected": ev.connected(),
            "source": "plan" if follows_plan else "prices",
            "schedule": schedule.as_dict() if schedule is not None else None,
            "charge_hours": charge_hours,
        }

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
    """The preview sensor, when the Energy Manager reads prices: there is
    always the battery to show, and the heat pump and the EV charger when
    they are set up."""
    if getattr(coordinator, "tariff", None) is None:
        return []
    return [ComfortPreviewSensor(coordinator, sn, device_info)]
