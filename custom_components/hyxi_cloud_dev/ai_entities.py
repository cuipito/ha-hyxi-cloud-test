"""The Energy Manager's AI planner entities, fed by its AIPlanner."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .ai_plan import BatteryAction, HeatingAction
from .ai_planner import STATUSES
from .const import CONF_EM_AI_ENABLED, device_unique_id


def planner_of(coordinator):
    """The coordinator's AIPlanner, when the AI planner is on."""
    if coordinator.entry.options.get(CONF_EM_AI_ENABLED) is not True:
        return None
    return getattr(coordinator, "ai_planner", None)


class AIPlannerEntity(Entity):
    """Follows the Energy Manager's AIPlanner."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, coordinator, sn: str, key: str, device_info: DeviceInfo) -> None:
        """Initialize the entity for one of the planner's values."""
        self._coordinator = coordinator
        self._attr_unique_id = device_unique_id(coordinator.entry, sn, f"em_{key}")
        self._attr_translation_key = f"em_{key}"
        self._attr_device_info = device_info

    @property
    def _planner(self):
        return self._coordinator.ai_planner

    async def async_added_to_hass(self) -> None:
        """Follow the planner's updates."""
        self._planner.register_update_callback(self._updated)

    async def async_will_remove_from_hass(self) -> None:
        """Stop following the planner."""
        self._planner.unregister_update_callback(self._updated)

    @callback
    def _updated(self) -> None:
        self.async_write_ha_state()


class AIPlanSensor(AIPlannerEntity, SensorEntity):
    """The last run's outcome, with the plan as attributes."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_icon = "mdi:robot-outline"
    # The plan is long and changes every run; keep it out of history.
    _unrecorded_attributes = frozenset(
        {"slots", "loads", "summary", "explanation", "joint", "wish"}
    )

    def __init__(self, coordinator, sn: str, device_info: DeviceInfo) -> None:
        """Initialize."""
        super().__init__(coordinator, sn, "ai_plan", device_info)
        self._attr_options = list(STATUSES)

    @property
    def native_value(self) -> str:
        """The status of the last run."""
        return self._planner.status

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The plan and the last run."""
        return self._planner.plan_attributes()


class AIBatteryActionSensor(AIPlannerEntity, SensorEntity):
    """The plan's battery action for now."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_icon = "mdi:battery-sync"

    def __init__(self, coordinator, sn: str, device_info: DeviceInfo) -> None:
        """Initialize."""
        super().__init__(coordinator, sn, "ai_battery_action", device_info)
        self._attr_options = [action.value for action in BatteryAction]

    @property
    def native_value(self) -> str | None:
        """The battery action of the slot for now."""
        slot = self._planner.current_slot()
        return slot.battery.value if slot else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The slot's planned power and the reason given."""
        slot = self._planner.current_slot()
        if slot is None:
            return {}
        return {"power_w": slot.as_dict()["power_w"], "note": slot.note}


class AIHeatingActionSensor(AIPlannerEntity, SensorEntity):
    """The plan's heat pump action for now."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_icon = "mdi:heat-pump-outline"

    def __init__(self, coordinator, sn: str, device_info: DeviceInfo) -> None:
        """Initialize."""
        super().__init__(coordinator, sn, "ai_heating_action", device_info)
        self._attr_options = [action.value for action in HeatingAction]

    @property
    def native_value(self) -> str | None:
        """The heating action of the slot for now."""
        action = self._planner.heating_action()
        return action.value if action else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Whether now is worth heating in by the comfort setting, and the
        setpoint the thermostat got, while the AI steers heating."""
        return {
            "worth_heating": self._planner.worth_heating_now,
            "setpoint": self._planner.sent_setpoint,
        }


class AIReplanButton(AIPlannerEntity, ButtonEntity):
    """Plans again now, and has the AI helper summarize the new plan."""

    _attr_icon = "mdi:robot-confused-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, sn: str, device_info: DeviceInfo) -> None:
        """Initialize."""
        super().__init__(coordinator, sn, "ai_replan", device_info)

    async def async_added_to_hass(self) -> None:
        """Nothing to follow."""

    async def async_will_remove_from_hass(self) -> None:
        """Nothing to stop following."""

    async def async_press(self) -> None:
        """Plan again."""
        self._planner.request_run()


def ai_sensors(coordinator, sn: str, device_info: DeviceInfo) -> list[SensorEntity]:
    """The planner's sensors, when the AI planner is on."""
    planner = planner_of(coordinator)
    if planner is None:
        return []
    sensors: list[SensorEntity] = [
        AIPlanSensor(coordinator, sn, device_info),
        AIBatteryActionSensor(coordinator, sn, device_info),
    ]
    if planner.has_heat_pump:
        sensors.append(AIHeatingActionSensor(coordinator, sn, device_info))
    return sensors


def ai_buttons(coordinator, sn: str, device_info: DeviceInfo) -> list[ButtonEntity]:
    """The planner's button, when the AI planner is on."""
    if planner_of(coordinator) is None:
        return []
    return [AIReplanButton(coordinator, sn, device_info)]
