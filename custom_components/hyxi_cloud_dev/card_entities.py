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
# How much of the heat pump's power history its usage guess is made from,
# and how often that guess is made again.
USAGE_HISTORY = timedelta(days=7)
USAGE_RELOAD = timedelta(hours=1)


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
        self._usage_profile: dict[int, float] = {}
        self._usage_model: comfort_preview.UsageModel | None = None
        self._outdoor_forecast: dict[datetime, float] = {}
        self._usage_loaded: datetime | None = None
        self._unwatch: Any = None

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
        await self._async_load_usage()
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
            watched += [ev.config.car_soc_entity, self._setting_entity("ev_target_soc")]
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
            "number."
        ):
            self._watch()
            self._refresh()

    @callback
    def _state_changed(self, _event: Event[EventStateChangedData]) -> None:
        self._refresh()

    async def _tick(self, now: datetime) -> None:
        if self._usage_loaded is None or now - self._usage_loaded >= USAGE_RELOAD:
            await self._async_load_usage()
        self._refresh()

    async def _async_load_usage(self) -> None:
        """Make the heat pump's usage guess from its history over
        USAGE_HISTORY: its hourly mean power per hour of the day, and, with
        an outdoor temperature sensor, how its power follows the gap between
        indoor and outdoor temperature (comfort_preview.fit_usage), with the
        weather forecast to apply that to."""
        now = dt_util.utcnow()
        self._usage_loaded = now
        planner = planner_of(self._coordinator)
        power = planner.heat_pump_power_entity if planner is not None else None
        if planner is None or not power:
            return
        self._outdoor_forecast = await planner.async_outdoor_forecast(now)
        outdoor, indoor = planner.outdoor_entity, planner.indoor_entity
        cop = planner.heat_pump_cop_entity
        history = await self._async_hourly_means(
            now, {power: "W", outdoor: "°C", indoor: "°C", cop: ""}
        )
        self._usage_profile = comfort_preview.usage_profile(
            (dt_util.as_local(start), mean) for start, mean in history[power].items()
        )
        target = planner.heating_preview_inputs()
        # Without indoor history the house is taken to have been at its
        # target.
        indoor_history = history[indoor] if indoor else {}
        self._usage_model = comfort_preview.fit_usage(
            (
                mean,
                indoor_history.get(start, target[0] if target else 0.0),
                history[outdoor][start],
                history[cop].get(start) if cop else None,
            )
            for start, mean in history[power].items()
            if outdoor
            and start in history[outdoor]
            and (target or start in indoor_history)
        )

    async def _async_hourly_means(
        self, now: datetime, units: dict[str | None, str]
    ) -> dict[str | None, dict[datetime, float]]:
        """The recorder's hourly means of the given entities, by hour start
        (UTC); empty for an entity without history or when it can't be
        read."""
        entities = {entity_id: unit for entity_id, unit in units.items() if entity_id}
        means: dict[str | None, dict[datetime, float]] = {
            entity_id: {} for entity_id in units
        }
        # Imported here: the recorder isn't loaded where Home Assistant runs
        # without it.
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import (
            statistics_during_period,
        )

        try:
            rows = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period,
                self.hass,
                now - USAGE_HISTORY,
                None,
                set(entities),
                "hour",
                {"power": "W", "temperature": "°C"},
                {"mean"},
            )
        # The guess is only a convenience: any failure means no guess.
        except Exception:  # pylint: disable=broad-exception-caught
            _LOGGER.debug("Heat pump history unavailable", exc_info=True)
            return means
        for entity_id, hours in rows.items():
            means[entity_id] = {
                dt_util.utc_from_timestamp(row["start"]): mean
                for row in hours
                if (mean := row.get("mean")) is not None
            }
        return means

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
            usage = comfort_preview.guessed_usage(starts, self._usage_profile)
            outdoor = self._outdoor(planner, starts)
            model = self._usage_model if outdoor is not None else None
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
                if starts and all(start in self._outdoor_forecast for start in starts)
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
            if (car := self._car(ev.config)) is not None:
                preview["ev"]["car"] = {
                    "target_entity": self._setting_entity("ev_target_soc"),
                    **comfort_preview.car_charge(prices, top_w, car),
                }
        preview["battery"] = self._battery(planner, starts, rows, now)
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

    def _outdoor(self, planner, starts: list[datetime]) -> list[float] | None:
        """The outdoor temperature of each coming hour: the forecast's, else
        the outdoor sensor's now; None when one is missing."""
        now = planner.outdoor_now()
        temps = [self._outdoor_forecast.get(start, now) for start in starts]
        if not temps or any(temp is None for temp in temps):
            return None
        return [float(temp) for temp in temps if temp is not None]

    def _car(self, config) -> comfort_preview.CarBattery | None:
        """The car's battery, from its charge level sensor, its capacity and
        the target charge level; None without them."""
        capacity = config.car_capacity_kwh
        state = (
            self.hass.states.get(config.car_soc_entity)
            if config.car_soc_entity and capacity
            else None
        )
        if state is None:
            return None
        level = comfort_preview.car_level_kwh(
            state.state, state.attributes.get("unit_of_measurement"), capacity
        )
        if level is None:
            return None
        target = self._coordinator.engine.em_param("ev_target_soc")
        return comfort_preview.CarBattery(capacity, level, float(target))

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
