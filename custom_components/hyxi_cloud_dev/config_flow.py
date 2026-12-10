"""Config flow for HYXI Cloud integration."""

import asyncio
import logging
from collections.abc import Callable, Mapping
from typing import Any, Literal

import probatio as vol
from aiohttp import ClientError
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from hyxi_cloud_api import HyxiApiClient, HyxiAuthError

from . import energy_dashboard
from .ai_plan import Backend
from .const import (
    BASE_URL_DEFAULT,
    CONF_ACCESS_KEY,
    CONF_BACK_DISCOVERY,
    CONF_EM_AI_API_KEY,
    CONF_EM_AI_BACKEND,
    CONF_EM_AI_CLIMATE_ENTITY,
    CONF_EM_AI_ENABLED,
    CONF_EM_AI_HORIZON,
    CONF_EM_AI_HOUSE_HOURS,
    CONF_EM_AI_HOUSE_POWER_ENTITY,
    CONF_EM_AI_HP_COP_ENTITY,
    CONF_EM_AI_HP_POWER_ENTITY,
    CONF_EM_AI_HP_RATED_W,
    CONF_EM_AI_IMPORT_LIMIT,
    CONF_EM_AI_INDOOR_ENTITY,
    CONF_EM_AI_INTERVAL,
    CONF_EM_AI_LEARN_DAYS,
    CONF_EM_AI_LOAD_ENTITIES,
    CONF_EM_AI_MIN_TEMP,
    CONF_EM_AI_MODEL,
    CONF_EM_AI_NOTES,
    CONF_EM_AI_OUTDOOR_ENTITY,
    CONF_EM_AI_PREHEAT_OFFSET,
    CONF_EM_AI_PV_POWER_ENTITIES,
    CONF_EM_AI_RUNS_PER_DAY,
    CONF_EM_AI_SOLAR_CORRECTION,
    CONF_EM_AI_SOLAR_ENTITY,
    CONF_EM_AI_TASK_ENTITY,
    CONF_EM_AI_URL,
    CONF_EM_AI_WEATHER_ENTITY,
    CONF_EM_BATTERY_CAPACITY,
    CONF_EM_BATTERY_OVERRIDE,
    CONF_EM_BIG_LOAD_ENTITIES,
    CONF_EM_DRY_RUN,
    CONF_EM_ENABLED,
    CONF_EM_EV_CAR_CAPACITY,
    CONF_EM_EV_CAR_SOC_ENTITY,
    CONF_EM_EV_CONNECTED_ENTITY,
    CONF_EM_EV_CONNECTED_STATES,
    CONF_EM_EV_CURRENT_ENTITY,
    CONF_EM_EV_ENABLED,
    CONF_EM_EV_MAIN_FUSE,
    CONF_EM_EV_MAX_CURRENT,
    CONF_EM_EV_MIN_CURRENT,
    CONF_EM_EV_PHASE_CURRENT_ENTITIES,
    CONF_EM_EV_PHASES,
    CONF_EM_EV_POWER_ENTITY,
    CONF_EM_EV_SWITCH_ENTITY,
    CONF_EM_EV_VOLTAGE,
    CONF_EM_EXTRA_PV_ENTITIES,
    CONF_EM_FORECAST_ENTITY,
    CONF_EM_INVERTER_SN,
    CONF_EM_LOOP_INTERVAL,
    CONF_EM_P1_ENTITY,
    CONF_EM_TARIFF_API_KEY,
    CONF_EM_TARIFF_AREA,
    CONF_EM_TARIFF_EFFICIENCY,
    CONF_EM_TARIFF_ENERGY_TAX,
    CONF_EM_TARIFF_EXPORT,
    CONF_EM_TARIFF_FEED_IN_ADJUST,
    CONF_EM_TARIFF_FEED_IN_ENTITY,
    CONF_EM_TARIFF_FEED_IN_FACTOR,
    CONF_EM_TARIFF_GRID_CHARGE,
    CONF_EM_TARIFF_MARKUP,
    CONF_EM_TARIFF_NET_METERING_UNTIL,
    CONF_EM_TARIFF_PRICE_ENTITY,
    CONF_EM_TARIFF_SOURCE,
    CONF_EM_TARIFF_SUPPLIER,
    CONF_EM_TARIFF_VAT,
    CONF_EM_TARIFF_WEAR_COST,
    CONF_ENABLE_PUSH,
    CONF_MODBUS_BAUDRATE,
    CONF_MODBUS_DEVICE,
    CONF_MODBUS_FAMILY,
    CONF_MODBUS_FRAMER,
    CONF_MODBUS_HOST,
    CONF_MODBUS_PORT,
    CONF_MODBUS_TYPE,
    CONF_MODBUS_UNIT,
    CONF_PUSH_RATE,
    CONF_PUSH_URL,
    CONF_REGION,
    CONF_SECRET_KEY,
    CONF_SIM_BASE_LOAD,
    CONF_SIM_BATTERY_KWH,
    CONF_SIM_MODEL,
    CONF_SIM_PV_PEAK,
    CONF_TRANSPORT,
    CONFIG_MINOR_VERSION,
    CONFIG_VERSION,
    DEFAULT_CLOUD_INTERVAL,
    DEFAULT_MODBUS_BAUDRATE,
    DEFAULT_MODBUS_FAMILY,
    DEFAULT_MODBUS_FRAMER,
    DEFAULT_MODBUS_INTERVAL,
    DEFAULT_MODBUS_PORT,
    DEFAULT_MODBUS_UNIT,
    DEFAULT_PUSH_RATE,
    DEFAULT_REGION,
    DEFAULT_SIM_BASE_LOAD,
    DEFAULT_SIM_BATTERY_KWH,
    DEFAULT_SIM_PV_PEAK,
    DEFAULT_TRANSPORT,
    DETECTION_CONNECT_TIMEOUT,
    DETECTION_MESSAGE_SPACING,
    DETECTION_TIMEOUT,
    DOMAIN,
    EM_AI_DEFAULT_HORIZON,
    EM_AI_DEFAULT_HOUSE_HOURS,
    EM_AI_DEFAULT_INTERVAL,
    EM_AI_DEFAULT_LEARN_DAYS,
    EM_AI_DEFAULT_MIN_TEMP,
    EM_AI_DEFAULT_PREHEAT_OFFSET,
    EM_AI_DEFAULT_RUNS_PER_DAY,
    EM_AI_OPTION_KEYS,
    EM_EV_DEFAULT_MAX_CURRENT,
    EM_EV_DEFAULT_MIN_CURRENT,
    EM_EV_DEFAULT_PHASES,
    EM_EV_DEFAULT_VOLTAGE,
    EM_EV_OPTION_KEYS,
    EM_OPTION_KEYS,
    EM_TARIFF_DEFAULT_EFFICIENCY,
    EM_TARIFF_DEFAULT_FEED_IN_FACTOR,
    EM_TARIFF_DEFAULT_WEAR_COST,
    EM_TARIFF_NL_NET_METERING_END,
    EM_TARIFF_OPTION_KEYS,
    ENTSOE_AREA_NL,
    HALO_SWITCH_SIGNATURE_MAX_RAW,
    HYBRID_PROTOCOL_SIGNATURE_MIN_RAW,
    MODBUS_FAMILY_HALO,
    MODBUS_FAMILY_HYBRID,
    MODBUS_FAMILY_SIGNATURES,
    MODBUS_TCP_FRAMERS,
    MODBUS_TYPE_SERIAL,
    MODBUS_TYPE_SIMULATED,
    MODBUS_TYPE_TCP,
    TRANSPORT_CLOUD,
    TRANSPORT_MODBUS,
    default_entry_options,
    default_region_for_country,
    device_type_of,
    is_control_capable_device_type,
    is_modbus_entry,
    is_simulated_entry,
    modbus_params,
    offers_device_control,
    region_for_base_url,
    resolve_base_url,
    wrong_key_error,
)
from .modbus.sim_models import (
    DEFAULT_SIMULATED_MODEL,
    SIMULATED_MODELS,
    simulated_model,
)
from .push_url import is_https_url, public_url_available
from .tariff import (
    SUPPLIER_NONE,
    SUPPLIER_OTHER,
    SUPPLIERS,
    SUPPLIERS_BY_KEY,
    PriceSource,
    integrations_for,
    sources_for,
)
from .tariff_manager import supplier_price_entity

TRANSPORT_OPTIONS: list[selector.SelectOptionDict] = [
    {"value": TRANSPORT_CLOUD, "label": "HYXI Cloud (online account)"},
    {"value": TRANSPORT_MODBUS, "label": "Local Modbus (RS485, no account)"},
]

MODBUS_TYPE_OPTIONS: list[selector.SelectOptionDict] = [
    {"value": MODBUS_TYPE_TCP, "label": "Modbus TCP gateway (RS485-to-Ethernet)"},
    {"value": MODBUS_TYPE_SERIAL, "label": "Serial port (USB RS485 adapter)"},
    {
        "value": MODBUS_TYPE_SIMULATED,
        "label": "Simulated HYXI device (development, no hardware)",
    },
]

REGION_OPTIONS: list[selector.SelectOptionDict] = [
    {"value": "eu", "label": "Europe"},
    {"value": "na", "label": "North America"},
    {"value": "cn", "label": "China"},
]

# Values are seconds (stored as int, displayed as-is); SDK call converts to ms
PUSH_RATE_OPTIONS: list[selector.SelectOptionDict] = [
    {"value": "5", "label": "5 seconds"},
    {"value": "10", "label": "10 seconds"},
    {"value": "30", "label": "30 seconds"},
    {"value": "60", "label": "1 minute"},
    {"value": "300", "label": "5 minutes"},
]

SUPPLIER_OPTIONS: list[selector.SelectOptionDict] = [
    {"value": SUPPLIER_NONE, "label": "No dynamic prices"},
    *(
        selector.SelectOptionDict(value=supplier.key, label=supplier.name)
        for supplier in SUPPLIERS
        if supplier.key != SUPPLIER_OTHER
    ),
    {"value": SUPPLIER_OTHER, "label": "Other supplier (not listed)"},
]

_LOGGER = logging.getLogger(__name__)


def _build_user_schema(
    default_region: str = DEFAULT_REGION, include_push: bool = False
) -> vol.Schema:
    """Build the credentials schema, optionally with the push toggle."""
    schema: dict[vol.Marker, object] = {
        vol.Required(CONF_ACCESS_KEY): str,
        vol.Required(CONF_SECRET_KEY): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        ),
        vol.Required(CONF_REGION, default=default_region): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=REGION_OPTIONS,
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        ),
    }
    if include_push:
        schema[vol.Optional(CONF_ENABLE_PUSH, default=False)] = (
            selector.BooleanSelector()
        )
    return vol.Schema(schema)


def _push_callback_reachable(hass, push_url: str) -> bool:
    """Whether HYXI's cloud could reach the push callback: the custom URL
    when one is given (it must be HTTPS), otherwise Home Assistant Cloud or
    Home Assistant's external HTTPS URL."""
    if push_url:
        return is_https_url(push_url)
    return public_url_available(hass)


def _build_transport_schema() -> vol.Schema:
    """Build the transport chooser shown before anything else.

    A select rather than a menu, because the cloud path is what almost every
    existing user wants and a menu cannot express a default.
    """
    return vol.Schema(
        {
            vol.Required(
                CONF_TRANSPORT, default=DEFAULT_TRANSPORT
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=TRANSPORT_OPTIONS,
                    mode=selector.SelectSelectorMode.LIST,
                )
            )
        }
    )


def _build_modbus_type_schema(*, default: str = MODBUS_TYPE_TCP) -> vol.Schema:
    """Build the Modbus connection-type chooser.

    `default` is the current entry's type on reconfigure, so switching from
    a USB adapter to a network gateway (or back) is offered as an edit
    rather than forcing a remove-and-re-add for that kind of change.
    """
    return vol.Schema(
        {
            vol.Required(CONF_MODBUS_TYPE, default=default): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=MODBUS_TYPE_OPTIONS,
                    mode=selector.SelectSelectorMode.LIST,
                )
            )
        }
    )


def _build_unit_field(current: Mapping[str, Any] | None = None) -> dict:
    """Build the slave-address field shared by both Modbus connection types."""
    current = current or {}
    return {
        vol.Required(
            CONF_MODBUS_UNIT, default=current.get(CONF_MODBUS_UNIT, DEFAULT_MODBUS_UNIT)
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=1, max=247, step=1, mode=selector.NumberSelectorMode.BOX
            )
        )
    }


def _build_modbus_tcp_schema(current: Mapping[str, Any] | None = None) -> vol.Schema:
    """Build the schema for an RS485-to-Ethernet gateway.

    `current` pre-fills from an existing entry's data on reconfigure;
    omitted (or a key missing from it) falls back to the same defaults
    used for a brand new entry.
    """
    current = current or {}
    host_field = (
        vol.Required(CONF_MODBUS_HOST, default=current[CONF_MODBUS_HOST])
        if CONF_MODBUS_HOST in current
        else vol.Required(CONF_MODBUS_HOST)
    )
    return vol.Schema(
        {
            host_field: str,
            vol.Required(
                CONF_MODBUS_PORT,
                default=current.get(CONF_MODBUS_PORT, DEFAULT_MODBUS_PORT),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=1, max=65535, step=1, mode=selector.NumberSelectorMode.BOX
                )
            ),
            **_build_unit_field(current),
        }
    )


def _build_modbus_serial_schema(current: Mapping[str, Any] | None = None) -> vol.Schema:
    """Build the schema for a directly attached USB RS485 adapter.

    See _build_modbus_tcp_schema for what `current` is for.
    """
    current = current or {}
    return vol.Schema(
        {
            vol.Required(
                CONF_MODBUS_DEVICE,
                default=current.get(CONF_MODBUS_DEVICE, "/dev/ttyUSB0"),
            ): str,
            vol.Required(
                CONF_MODBUS_BAUDRATE,
                # SelectSelector option values are strings; the entry stores
                # an int, so it must be coerced back for the default to match.
                default=str(current.get(CONF_MODBUS_BAUDRATE, DEFAULT_MODBUS_BAUDRATE)),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=["9600", "19200", "38400", "57600", "115200"],
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            **_build_unit_field(current),
        }
    )


def _build_simulated_schema(current: Mapping[str, Any] | None = None) -> vol.Schema:
    """Build the schema for the simulated device: the model, and the size
    of the solar array, battery and house around it."""
    current = current or {}

    def watts_or_kwh(key: str, default: int, maximum: int, step: float) -> dict:
        return {
            vol.Required(key, default=current.get(key, default)): (
                selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0,
                        max=maximum,
                        step=step,
                        mode=selector.NumberSelectorMode.BOX,
                    )
                )
            )
        }

    return vol.Schema(
        {
            vol.Required(
                CONF_SIM_MODEL,
                default=current.get(CONF_SIM_MODEL, DEFAULT_SIMULATED_MODEL),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[model.name for model in SIMULATED_MODELS],
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            **watts_or_kwh(CONF_SIM_PV_PEAK, DEFAULT_SIM_PV_PEAK, 50000, 100),
            **watts_or_kwh(CONF_SIM_BATTERY_KWH, DEFAULT_SIM_BATTERY_KWH, 100, 0.5),
            **watts_or_kwh(CONF_SIM_BASE_LOAD, DEFAULT_SIM_BASE_LOAD, 10000, 50),
        }
    )


# The options flow's field and menu option that return to the previous page.
GO_BACK = "go_back"


def _build_em_schema(
    options: Mapping[str, Any], sn_options: list[str], current_sn: str
) -> vol.Schema:
    """Build the Energy Manager schema."""
    return vol.Schema(
        {
            vol.Required(
                CONF_EM_P1_ENTITY,
                default=options.get(CONF_EM_P1_ENTITY, ""),
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor")),
            # No defaults for the optional entities: a default is validated
            # when the field is left empty, and "" isn't an entity. The
            # options flow suggests their saved values instead.
            vol.Optional(CONF_EM_EXTRA_PV_ENTITIES): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain="sensor", device_class="power", multiple=True
                )
            ),
            # Any sensor: device power sensors don't all set a device class.
            vol.Optional(CONF_EM_BIG_LOAD_ENTITIES): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", multiple=True)
            ),
            vol.Optional(CONF_EM_FORECAST_ENTITY): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor")
            ),
            vol.Required(
                CONF_EM_INVERTER_SN, default=current_sn
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=sn_options,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_EM_BATTERY_OVERRIDE,
                default=options.get(CONF_EM_BATTERY_OVERRIDE, False),
            ): selector.BooleanSelector(),
            vol.Optional(
                CONF_EM_BATTERY_CAPACITY,
                default=options.get(CONF_EM_BATTERY_CAPACITY, 2000),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=1000,
                    max=50000,
                    step=100,
                    unit_of_measurement="Wh",
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
            vol.Optional(
                CONF_EM_LOOP_INTERVAL,
                default=options.get(CONF_EM_LOOP_INTERVAL, 15),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=5,
                    max=60,
                    step=1,
                    unit_of_measurement="s",
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
            vol.Optional(
                CONF_EM_DRY_RUN,
                default=options.get(CONF_EM_DRY_RUN, False),
            ): selector.BooleanSelector(),
            vol.Optional(
                CONF_EM_TARIFF_SUPPLIER,
                default=options.get(CONF_EM_TARIFF_SUPPLIER, SUPPLIER_NONE),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=SUPPLIER_OPTIONS,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_EM_EV_ENABLED,
                default=options.get(CONF_EM_EV_ENABLED, False),
            ): selector.BooleanSelector(),
            vol.Optional(
                CONF_EM_AI_ENABLED,
                default=options.get(CONF_EM_AI_ENABLED, False),
            ): selector.BooleanSelector(),
        }
    )


def _amps(minimum: float, maximum: float) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=minimum,
            max=maximum,
            step=1,
            unit_of_measurement="A",
            mode=selector.NumberSelectorMode.BOX,
        )
    )


def _build_ev_charger_schema(options: Mapping[str, Any]) -> vol.Schema:
    """Build the EV charger page: its entities and electrical settings."""
    return vol.Schema(
        {
            # Optional, so the page can go back with them empty; the switch
            # and the power sensor are checked on saving.
            **_optional_entity(CONF_EM_EV_SWITCH_ENTITY, ["switch", "input_boolean"]),
            **_optional_entity(CONF_EM_EV_POWER_ENTITY, "sensor"),
            **_optional_entity(CONF_EM_EV_CURRENT_ENTITY, ["number", "input_number"]),
            vol.Required(
                CONF_EM_EV_MIN_CURRENT,
                default=options.get(CONF_EM_EV_MIN_CURRENT, EM_EV_DEFAULT_MIN_CURRENT),
            ): _amps(1, 32),
            vol.Required(
                CONF_EM_EV_MAX_CURRENT,
                default=options.get(CONF_EM_EV_MAX_CURRENT, EM_EV_DEFAULT_MAX_CURRENT),
            ): _amps(1, 80),
            vol.Required(
                CONF_EM_EV_PHASES,
                default=str(options.get(CONF_EM_EV_PHASES, EM_EV_DEFAULT_PHASES)),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=["1", "3"],
                    mode=selector.SelectSelectorMode.LIST,
                    translation_key="em_ev_phases",
                )
            ),
            vol.Required(
                CONF_EM_EV_VOLTAGE,
                default=options.get(CONF_EM_EV_VOLTAGE, EM_EV_DEFAULT_VOLTAGE),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=100,
                    max=260,
                    step=1,
                    unit_of_measurement="V",
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
            vol.Optional(CONF_EM_EV_MAIN_FUSE): _amps(6, 250),
            **_optional_entity(CONF_EM_EV_PHASE_CURRENT_ENTITIES, "sensor", True),
            **_optional_entity(
                CONF_EM_EV_CAR_SOC_ENTITY, ["sensor", "number", "input_number"]
            ),
            vol.Optional(CONF_EM_EV_CAR_CAPACITY): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=5,
                    max=250,
                    step=0.5,
                    unit_of_measurement="kWh",
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
            **_optional_entity(
                CONF_EM_EV_CONNECTED_ENTITY,
                [
                    "binary_sensor",
                    "sensor",
                    "input_boolean",
                    "switch",
                    "select",
                    "input_select",
                ],
            ),
            vol.Optional(CONF_EM_EV_CONNECTED_STATES): selector.TextSelector(),
        }
    )


def _price_number(
    minimum: float, maximum: float, step: float | Literal["any"], unit: str
) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=minimum,
            max=maximum,
            step=step,
            unit_of_measurement=unit,
            mode=selector.NumberSelectorMode.BOX,
        )
    )


def _optional_entity(key: str, domain: str | list[str], multiple: bool = False):
    return {
        vol.Optional(key): selector.EntitySelector(
            selector.EntitySelectorConfig(domain=domain, multiple=multiple)
        )
    }


# The AI planner's optional entity fields, by page.
AI_INPUT_ENTITY_KEYS = (
    CONF_EM_AI_SOLAR_ENTITY,
    CONF_EM_AI_WEATHER_ENTITY,
    CONF_EM_AI_OUTDOOR_ENTITY,
    CONF_EM_AI_LOAD_ENTITIES,
    CONF_EM_AI_HOUSE_POWER_ENTITY,
    CONF_EM_AI_PV_POWER_ENTITIES,
)
AI_HEATING_ENTITY_KEYS = (
    CONF_EM_AI_CLIMATE_ENTITY,
    CONF_EM_AI_INDOOR_ENTITY,
    CONF_EM_AI_HP_POWER_ENTITY,
    CONF_EM_AI_HP_COP_ENTITY,
)
# The heating settings only a thermostat to steer uses.
HEAT_PUMP_STEERING_KEYS = (
    CONF_EM_AI_INDOOR_ENTITY,
    CONF_EM_AI_HP_COP_ENTITY,
    CONF_EM_AI_HP_RATED_W,
    CONF_EM_AI_PREHEAT_OFFSET,
    CONF_EM_AI_MIN_TEMP,
    CONF_EM_AI_HOUSE_HOURS,
)


def _build_ai_inputs_schema(options: Mapping[str, Any]) -> vol.Schema:
    """How often and how far ahead to plan, and the planner's data. The
    built-in planner plans every 15 minutes and takes no notes, so it isn't
    asked how often or for notes."""
    model_only: dict[Any, Any] = {}
    if options.get(CONF_EM_AI_BACKEND) != Backend.OPTIMIZER:
        model_only = {
            vol.Required(
                CONF_EM_AI_INTERVAL,
                default=options.get(CONF_EM_AI_INTERVAL, EM_AI_DEFAULT_INTERVAL),
            ): _price_number(15, 1440, 15, "min"),
            vol.Required(
                CONF_EM_AI_RUNS_PER_DAY,
                default=options.get(
                    CONF_EM_AI_RUNS_PER_DAY, EM_AI_DEFAULT_RUNS_PER_DAY
                ),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=1, max=24, step=1, mode=selector.NumberSelectorMode.BOX
                )
            ),
        }
    schema: dict[Any, Any] = {
        **model_only,
        vol.Required(
            CONF_EM_AI_HORIZON,
            default=options.get(CONF_EM_AI_HORIZON, EM_AI_DEFAULT_HORIZON),
        ): _price_number(6, 48, 1, "h"),
        **_optional_entity(CONF_EM_AI_SOLAR_ENTITY, "sensor"),
        **_optional_entity(CONF_EM_AI_WEATHER_ENTITY, "weather"),
        **_optional_entity(CONF_EM_AI_OUTDOOR_ENTITY, "sensor"),
        **_optional_entity(
            CONF_EM_AI_LOAD_ENTITIES,
            ["sensor", "switch", "number", "select"],
            multiple=True,
        ),
        vol.Optional(CONF_EM_AI_IMPORT_LIMIT): _price_number(0, 50000, 100, "W"),
        **_optional_entity(CONF_EM_AI_HOUSE_POWER_ENTITY, "sensor"),
        **_optional_entity(CONF_EM_AI_PV_POWER_ENTITIES, "sensor", multiple=True),
        vol.Required(
            CONF_EM_AI_LEARN_DAYS,
            default=options.get(CONF_EM_AI_LEARN_DAYS, EM_AI_DEFAULT_LEARN_DAYS),
        ): _price_number(3, 60, 1, "d"),
        vol.Required(
            CONF_EM_AI_SOLAR_CORRECTION,
            default=options.get(CONF_EM_AI_SOLAR_CORRECTION, True),
        ): selector.BooleanSelector(),
    }
    if model_only:
        schema[vol.Optional(CONF_EM_AI_NOTES)] = selector.TextSelector(
            selector.TextSelectorConfig(multiline=True)
        )
    return vol.Schema(schema)


def _build_ai_heating_schema(options: Mapping[str, Any]) -> vol.Schema:
    """The heat pump's thermostat, its metrics and the temperature limits."""
    return vol.Schema(
        {
            **_optional_entity(CONF_EM_AI_CLIMATE_ENTITY, "climate"),
            **_optional_entity(CONF_EM_AI_INDOOR_ENTITY, "sensor"),
            **_optional_entity(CONF_EM_AI_HP_POWER_ENTITY, "sensor"),
            **_optional_entity(CONF_EM_AI_HP_COP_ENTITY, "sensor"),
            vol.Optional(CONF_EM_AI_HP_RATED_W): _price_number(0, 30000, 100, "W"),
            vol.Required(
                CONF_EM_AI_PREHEAT_OFFSET,
                default=options.get(
                    CONF_EM_AI_PREHEAT_OFFSET, EM_AI_DEFAULT_PREHEAT_OFFSET
                ),
            ): _price_number(0, 5, 0.5, "°C"),
            vol.Required(
                CONF_EM_AI_MIN_TEMP,
                default=options.get(CONF_EM_AI_MIN_TEMP, EM_AI_DEFAULT_MIN_TEMP),
            ): _price_number(5, 25, 0.5, "°C"),
            vol.Required(
                CONF_EM_AI_HOUSE_HOURS,
                default=options.get(CONF_EM_AI_HOUSE_HOURS, EM_AI_DEFAULT_HOUSE_HOURS),
            ): _price_number(5, 200, 1, "h"),
        }
    )


def _build_tariff_costs_schema(options: Mapping[str, Any]) -> vol.Schema:
    """The price components and battery trading choices."""
    eur_kwh = "EUR/kWh"
    return vol.Schema(
        {
            vol.Required(
                CONF_EM_TARIFF_MARKUP, default=options.get(CONF_EM_TARIFF_MARKUP, 0.0)
            ): _price_number(-1, 2, "any", eur_kwh),
            vol.Required(
                CONF_EM_TARIFF_ENERGY_TAX,
                default=options.get(CONF_EM_TARIFF_ENERGY_TAX, 0.0),
            ): _price_number(0, 2, "any", eur_kwh),
            vol.Required(
                CONF_EM_TARIFF_VAT, default=options.get(CONF_EM_TARIFF_VAT, 0.0)
            ): _price_number(0, 100, 0.1, "%"),
            vol.Optional(CONF_EM_TARIFF_NET_METERING_UNTIL): selector.DateSelector(),
            vol.Required(
                CONF_EM_TARIFF_FEED_IN_FACTOR,
                default=options.get(
                    CONF_EM_TARIFF_FEED_IN_FACTOR, EM_TARIFF_DEFAULT_FEED_IN_FACTOR
                ),
            ): _price_number(0, 200, 1, "%"),
            vol.Required(
                CONF_EM_TARIFF_FEED_IN_ADJUST,
                default=options.get(CONF_EM_TARIFF_FEED_IN_ADJUST, 0.0),
            ): _price_number(-2, 2, "any", eur_kwh),
            vol.Optional(CONF_EM_TARIFF_FEED_IN_ENTITY): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor")
            ),
            vol.Required(
                CONF_EM_TARIFF_EFFICIENCY,
                default=options.get(
                    CONF_EM_TARIFF_EFFICIENCY, EM_TARIFF_DEFAULT_EFFICIENCY
                ),
            ): _price_number(50, 100, 1, "%"),
            vol.Required(
                CONF_EM_TARIFF_WEAR_COST,
                default=options.get(
                    CONF_EM_TARIFF_WEAR_COST, EM_TARIFF_DEFAULT_WEAR_COST
                ),
            ): _price_number(0, 1, "any", eur_kwh),
            vol.Required(
                CONF_EM_TARIFF_GRID_CHARGE,
                default=options.get(CONF_EM_TARIFF_GRID_CHARGE, False),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_EM_TARIFF_EXPORT,
                default=options.get(CONF_EM_TARIFF_EXPORT, False),
            ): selector.BooleanSelector(),
        }
    )


class HyxiConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):  # type: ignore[call-arg]
    """Handle a config flow for HYXI Cloud."""

    VERSION = CONFIG_VERSION
    MINOR_VERSION = CONFIG_MINOR_VERSION

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Get the options flow for this handler."""
        return HyxiOptionsFlowHandler(config_entry)

    def __init__(self):
        """Initialize the flow."""
        self.reauth_entry = None
        self._modbus_type = MODBUS_TYPE_TCP
        # A new cloud entry's data, kept while the push step asks for its URL.
        self._cloud_data: dict = {}

    async def _validate_input(self, data, base_url: str = BASE_URL_DEFAULT):
        """Validate the user input allows us to connect."""
        session = async_get_clientsession(self.hass)

        client = HyxiApiClient(
            data[CONF_ACCESS_KEY],
            data[CONF_SECRET_KEY],
            base_url,
            session,
        )

        _LOGGER.debug("Validating HYXI credentials against %s", base_url)
        try:
            # Verify AK/SK before fetching devices.
            await client.ensure_token()
            if error := wrong_key_error(client.authorization_type):
                return error

            # Check if there are any devices/plants
            device_data = await client.get_all_device_data()
            if device_data is None:
                return "cannot_connect"

            if not device_data.get("data"):
                return "no_devices"
        except HyxiAuthError:
            return "invalid_auth"
        except (TimeoutError, ClientError) as e:
            _LOGGER.exception("Connection error during validation: %s", e)
            return "cannot_connect"
        except Exception:  # pylint: disable=broad-exception-caught
            _LOGGER.exception("Unexpected error during HYXI credential validation")
            return "unknown"

        return None

    async def _read_modbus_signature(
        self, unit, family: str, space: str, address: int, unit_id: int
    ) -> tuple[bool, int | None]:
        """Read one family signature, returning reachability and its value."""
        from modbus_connection import (
            GatewayPathUnavailableError,
            GatewayTargetError,
            ModbusExceptionError,
            ModbusProtocolError,
            ModbusTimeoutError,
        )

        read = (
            unit.read_input_registers
            if space == "input"
            else unit.read_holding_registers
        )
        try:
            result = await read(address, 1)
        except GatewayPathUnavailableError, GatewayTargetError:
            _LOGGER.debug(
                "Modbus probe: gateway for unit %s could not reach its target "
                "for %s register %s (family %s) -- treated as no answer, not "
                "proof a device is present",
                unit_id,
                space,
                address,
                family,
            )
            return False, None
        except ModbusExceptionError as err:
            _LOGGER.debug(
                "Modbus probe: unit %s rejected %s register %s (%s) for family "
                "%s -- device present, not this family",
                unit_id,
                space,
                address,
                type(err).__name__,
                family,
            )
            return True, None
        except ModbusProtocolError as err:
            # A reply that doesn't fit the request -- most often a zero-length
            # read result. Some inverters answer a register outside their map
            # this way instead of with an IllegalDataAddress exception (a HYX-H
            # hybrid does, for the HALO signature). It still means a device
            # replied, just not with this family's register.
            _LOGGER.debug(
                "Modbus probe: unit %s gave a malformed reply at %s register %s "
                "(%s) for family %s -- device present, not this family",
                unit_id,
                space,
                address,
                type(err).__name__,
                family,
            )
            return True, None
        except ModbusTimeoutError:
            _LOGGER.debug(
                "Modbus probe: no answer from unit %s at %s register %s (family %s)",
                unit_id,
                space,
                address,
                family,
            )
            return False, None

        return True, result[0]

    async def _detect_family_on_unit(
        self, unit, unit_id: int
    ) -> tuple[str | None, str]:
        """Confirm a device answers on `unit`, and guess its register map.

        Takes a ready unit -- from the probe's own short-lived connection
        (_probe_and_detect_modbus) or from Home Assistant's shared one
        (_probe_on_shared_bus) -- and does only the signature reads and the
        checks on what comes back.

        Returns (error, family). error is None on success; family is
        meaningless when error is set -- every error path still returns
        DEFAULT_MODBUS_FAMILY alongside it purely to keep the return type
        consistent, not because it's used for anything.

        A Modbus exception response still counts as the device being
        present -- it means something replied and simply does not carry
        that register. So does a malformed reply such as a zero-length
        read result (a HYX-H hybrid answers the HALO signature that way).
        The exception being a *gateway* target-failure
        (GatewayPathUnavailableError, GatewayTargetError) is the one case
        that doesn't count: that's the gateway saying it couldn't reach
        anything past itself, not a device rejecting this specific
        register, so it's treated the same as no answer at all. A real
        *value* at one of MODBUS_FAMILY_SIGNATURES is stronger evidence
        still: those two addresses were chosen because the HALO and
        hybrid documents' confirmed ranges don't overlap (hybrid tops out
        at 3121, HALO starts at 4000), so a value at either is direct
        evidence for that family, not just for "a device is here" --
        *if* the value itself is plausible. HALO's signature is a
        documented on/off flag, so a raw value outside 0-1 can't really
        be that field; it's some other device having *something* at that
        address, not HALO answering oddly, so it doesn't count as
        identifying evidence either (see HALO_SWITCH_SIGNATURE_MAX_RAW).
        The hybrid signature is a positive protocol version. Zero is treated
        as an unmapped/blank register rather than evidence of a hybrid
        inverter; this matters because HALO gateways commonly return zero at
        the hybrid-only address.

        HALO is checked first, and on switch_status rather than a BMS
        register: a HALO whose BMS is offline answers nothing in the BMS
        range while still answering the hybrid protocol-version register, so
        keying off the BMS -- or checking the hybrid signature first --
        mis-identifies it as a hybrid.

        Every signature is tried before giving up, rather than returning on
        the first exception, so a device that happens to reject its own
        family's earlier-tried signature but answer a later one is still
        identified correctly instead of falling through to a guess.

        A device that answers but confirms neither family is refused
        rather than defaulted to one of them -- these two signatures are
        the only thing standing between "definitely a HALO or hybrid
        inverter" and "some other Modbus device that happens to be on
        this bus", and guessing wrong here doesn't fail loudly: it
        creates an entry that reads (and writes) another device's
        registers under the wrong map, with nothing louder than a log
        line to say so.
        """
        reachable = False
        try:
            for family, space, address in MODBUS_FAMILY_SIGNATURES:
                signature_reachable, value = await self._read_modbus_signature(
                    unit, family, space, address, unit_id
                )
                reachable |= signature_reachable
                if value is None:
                    continue
                if (
                    family == MODBUS_FAMILY_HALO
                    and isinstance(value, int)
                    and not (0 <= value <= HALO_SWITCH_SIGNATURE_MAX_RAW)
                ):
                    # A value came back, but it can't be a real switch_status
                    # reading -- that field is a documented 0/1 on-off flag,
                    # so anything outside 0-1 isn't evidence of HALO, just
                    # evidence *something* answered (an unrelated device with
                    # something at this address, for instance). Unlike an
                    # exception response, this can't be trusted as identifying
                    # evidence, but it's still not nothing -- treated the same.
                    _LOGGER.debug(
                        "Modbus probe: unit %s returned an implausible "
                        "value %s for %s register %s (family %s, expected "
                        "0-%s as a switch_status reading) -- not treated as "
                        "identifying evidence",
                        unit_id,
                        value,
                        space,
                        address,
                        family,
                        HALO_SWITCH_SIGNATURE_MAX_RAW,
                    )
                    continue
                if (
                    family == MODBUS_FAMILY_HYBRID
                    and isinstance(value, int)
                    and (value < HYBRID_PROTOCOL_SIGNATURE_MIN_RAW)
                ):
                    _LOGGER.debug(
                        "Modbus probe: unit %s returned an implausible "
                        "value %s for %s register %s (family %s, expected "
                        "a positive protocol version) -- not treated as "
                        "identifying evidence",
                        unit_id,
                        value,
                        space,
                        address,
                        family,
                    )
                    continue
                _LOGGER.debug(
                    "Modbus probe: unit %s returned a value for %s register %s "
                    "-- detected as %s",
                    unit_id,
                    space,
                    address,
                    family,
                )
                return None, family

            if reachable:
                _LOGGER.warning(
                    "Modbus device on unit %s is reachable but answered no "
                    "known signature register with a value -- refusing to "
                    "guess which family it is",
                    unit_id,
                )
                return "unidentified_family", DEFAULT_MODBUS_FAMILY

            _LOGGER.debug(
                "Modbus probe: unit %s answered none of %d signature registers",
                unit_id,
                len(MODBUS_FAMILY_SIGNATURES),
            )
            return "no_device", DEFAULT_MODBUS_FAMILY
        except Exception:  # pylint: disable=broad-exception-caught
            _LOGGER.exception("Could not reach the Modbus device")
            return "cannot_connect", DEFAULT_MODBUS_FAMILY

    async def _probe_and_detect_modbus(
        self, params, unit_id: int
    ) -> tuple[str | None, str]:
        """Detect the family on a short-lived connection of the probe's own.

        Used for a fresh setup, and for a reconfigure that moves to a
        different bus. It needs DETECTION_TIMEOUT's shorter read wait and
        DETECTION_MESSAGE_SPACING's conservative pacing (see const.py),
        neither of which Home Assistant's shared connection exposes. A
        reconfigure that keeps a bus a coordinator is polling never reaches
        here while that connection is up -- _validate_modbus routes it
        through _probe_on_shared_bus instead, so no second master lands on
        a wire the coordinator is already driving.
        """
        try:
            from modbus_connection.tmodbus import ModbusConnection
        except ImportError:
            _LOGGER.error("modbus-connection is not installed")
            return "modbus_unavailable", DEFAULT_MODBUS_FAMILY

        connection = ModbusConnection(
            params, timeout=DETECTION_TIMEOUT, message_spacing=DETECTION_MESSAGE_SPACING
        )
        try:
            return await self._detect_family_on_unit(
                connection.for_unit(unit_id), unit_id
            )
        finally:
            await connection.close()

    async def _probe_on_shared_bus(
        self, params, unit_id: int, reconfigure_entry
    ) -> tuple[str | None, str] | None:
        """Detect the family on Home Assistant's shared connection to this bus.

        Returns (error, family) when detection ran on the shared connection,
        so no second master was put on a wire a coordinator is already
        driving. Returns None to defer to the standalone probe -- when this
        is not a reconfigure that keeps a bus a loaded entry is polling, or
        when the shared connection can't confirm a device is there at all
        (swapped device, changed gateway framer, silent link): there is then
        no healthy poll to protect, and the standalone probe's own
        connection and TCP framer sweep are the better tools.
        """
        if reconfigure_entry is None or is_simulated_entry(reconfigure_entry):
            # A simulated entry has no bus to share.
            return None

        from homeassistant.config_entries import ConfigEntryState

        if reconfigure_entry.state is not ConfigEntryState.LOADED:
            # No coordinator is actively polling anything -- whatever address
            # this reconfigure targets, the standalone probe is on its own
            # wire. A LOADED Modbus entry also means `modbus` is imported and
            # set up, so the import below cannot block the loop.
            return None

        from homeassistant.components.modbus import async_get_temporary_unit
        from homeassistant.exceptions import HomeAssistantError

        if modbus_params(reconfigure_entry.data).endpoint != params.endpoint:
            return None  # a different bus -- nothing to overlap with

        # Pacing is left exactly as it is: the connection already carries the
        # coordinator's per-slave gap (and any co-tenant's for its own
        # slave), and set_message_spacing has no read-back to restore from
        # afterwards. A probe that comes back too fast for the device -- a
        # HALO gap against a swapped-in hybrid, or an unpaced slave the
        # reconfigure just picked -- reads as no_device/cannot_connect and
        # falls through to the standalone probe, which paces itself.
        try:
            async with async_get_temporary_unit(self.hass, params, unit_id) as unit:
                if not unit.connected:
                    return None  # link down -- defer, see the docstring
                _LOGGER.debug(
                    "Modbus probe: detecting on the shared connection to "
                    "%s, unit %s (reconfigure keeps the bus)",
                    params.endpoint,
                    unit_id,
                )
                # Bound the reads: the shared connection's own timeout is
                # longer than DETECTION_TIMEOUT, so a device that goes silent
                # mid-reconfigure would otherwise hang the form.
                error, family = await asyncio.wait_for(
                    self._detect_family_on_unit(unit, unit_id),
                    timeout=len(MODBUS_FAMILY_SIGNATURES) * DETECTION_TIMEOUT,
                )
        except TimeoutError:
            error, family = "cannot_connect", DEFAULT_MODBUS_FAMILY
        except HomeAssistantError:
            # The bus is held under link settings that cannot share one
            # connection (a baud or framer change in this reconfigure). The
            # standalone probe opens its own at the new settings.
            return None

        if error in ("cannot_connect", "no_device"):
            return None  # device not answering here -- defer, see the docstring
        return error, family

    async def _tcp_reachable(self, host: str, port: int) -> bool:
        """A bare TCP connect, no Modbus involved -- just "is anything there".

        Exists to fail fast on a host that's simply unreachable (wrong IP,
        gateway powered off, wrong VLAN) before paying for a full framer
        probe. See DETECTION_CONNECT_TIMEOUT's definition for why this
        can't be folded into _probe_and_detect_modbus_tcp's own timeout.
        """
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=DETECTION_CONNECT_TIMEOUT
            )
        # TimeoutError (asyncio.wait_for's own) is already an OSError subclass.
        except OSError as err:
            _LOGGER.debug(
                "Modbus TCP reachability check failed for %s:%s: %s", host, port, err
            )
            return False
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass  # already gone; nothing left to clean up
        return True

    async def _probe_and_detect_modbus_tcp(
        self, host: str, port: int, unit_id: int
    ) -> tuple[str | None, str, str]:
        """Probe a TCP gateway, trying every wire framing it might speak.

        Returns (error, family, framer). error is None on success; framer
        is meaningless when error is set.

        Nothing in the setup form distinguishes a gateway that tunnels raw
        RTU frames over a plain TCP socket from one that speaks native
        Modbus-TCP/MBAP framing and translates to RTU on the wire itself
        (see MODBUS_TCP_FRAMERS's definition for concrete examples). A
        wrong framer is a hard framing mismatch, not a real exchange with
        the device -- every read behaves as if it weren't there at all (a
        timeout) or as a transport-level failure, exactly the signals
        _probe_and_detect_modbus already reports as "no_device" or
        "cannot_connect", so retrying under the next framer on either one
        is what actually distinguishes "wrong framer" from "no device at
        this address". "unidentified_family" is deliberately excluded
        from that retry: it requires a well-formed Modbus exception
        response, which only a *correctly* framed exchange can produce --
        retrying it under the other framer would not change the outcome.

        The dependency is checked before the bare TCP reachability check,
        not after -- a missing install must be reported as
        "modbus_unavailable" even when the configured host also happens to
        be unreachable, not masked behind "cannot_connect" (and the real
        socket attempt that implies) for a problem that has nothing to do
        with the network.
        """
        try:
            import modbus_connection.tmodbus  # noqa: F401  # pylint: disable=unused-import
        except ImportError:
            return "modbus_unavailable", DEFAULT_MODBUS_FAMILY, MODBUS_TCP_FRAMERS[-1]

        if not await self._tcp_reachable(host, port):
            # A dedicated key, not "cannot_connect" -- that string is
            # worded for the cloud path ("Failed to connect to HYXI
            # servers"), shared across every locale, and wrong for a local
            # gateway. See PR #675 review discussion.
            return "gateway_unreachable", DEFAULT_MODBUS_FAMILY, MODBUS_TCP_FRAMERS[-1]

        error, family = None, DEFAULT_MODBUS_FAMILY
        for framer in MODBUS_TCP_FRAMERS:
            params = modbus_params(
                {CONF_MODBUS_HOST: host, CONF_MODBUS_PORT: port}, framer=framer
            )
            error, family = await self._probe_and_detect_modbus(params, unit_id)
            if error not in ("cannot_connect", "no_device"):
                return error, family, framer
        return error, family, MODBUS_TCP_FRAMERS[-1]

    async def _validate_modbus(
        self, user_input, *, reconfigure_entry=None
    ) -> tuple[str | None, dict]:
        """Validate a Modbus connection and return (error, entry data).

        `reconfigure_entry` is the entry a reconfigure flow is editing (None
        for a fresh setup). The unique ID is connection-address-derived here
        (unlike the cloud path's account-key one), so editing an entry back
        to its own current address must not read as "already configured"
        against itself -- only a collision with a genuinely different entry
        should abort.
        """
        if self._modbus_type == MODBUS_TYPE_SIMULATED:
            return await self._validate_simulated(user_input, reconfigure_entry)
        unit_id = int(user_input[CONF_MODBUS_UNIT])
        _LOGGER.debug(
            "Config flow: validating %s Modbus connection, unit %s",
            self._modbus_type,
            unit_id,
        )
        # A plain local, not a repeated self._modbus_type comparison --
        # both branches below are separated by an await, and narrowing an
        # attribute read across one isn't something mypy can be relied on
        # to carry over.
        is_serial = self._modbus_type == MODBUS_TYPE_SERIAL
        if is_serial:
            device = user_input[CONF_MODBUS_DEVICE]
            baudrate = int(user_input[CONF_MODBUS_BAUDRATE])
            params = modbus_params({**user_input, CONF_MODBUS_TYPE: MODBUS_TYPE_SERIAL})
            unique_id = f"{device}:{unit_id}"
            title = f"HYXI Modbus ({device})"
            data = {
                CONF_MODBUS_DEVICE: device,
                CONF_MODBUS_BAUDRATE: baudrate,
            }
        else:
            host = user_input[CONF_MODBUS_HOST]
            port = int(user_input[CONF_MODBUS_PORT])
            unique_id = f"{host}:{port}:{unit_id}"
            title = f"HYXI Modbus ({host})"
            # The framer is detected, never asked. Carry the coordinator's
            # proven one forward for a reconfigure -- the shared-bus probe
            # binds `params` to its existing connection, and it is the value
            # kept when that probe is used. The standalone probe sweeps
            # framers and overwrites data[CONF_MODBUS_FRAMER] below.
            framer = (
                reconfigure_entry.data.get(CONF_MODBUS_FRAMER, DEFAULT_MODBUS_FRAMER)
                if reconfigure_entry
                else DEFAULT_MODBUS_FRAMER
            )
            data = {
                CONF_MODBUS_HOST: host,
                CONF_MODBUS_PORT: port,
                CONF_MODBUS_FRAMER: framer,
            }
            params = modbus_params(
                {
                    **user_input,
                    CONF_MODBUS_TYPE: MODBUS_TYPE_TCP,
                    CONF_MODBUS_FRAMER: framer,
                }
            )

        reconfiguring_entry_id = (
            reconfigure_entry.entry_id if reconfigure_entry else None
        )
        await self.async_set_unique_id(unique_id, raise_on_progress=False)
        existing = self.hass.config_entries.async_entry_for_domain_unique_id(
            self.handler, unique_id
        )
        if existing and existing.entry_id != reconfiguring_entry_id:
            # Definitely a different entry at this address -- raises AbortFlow,
            # same as the plain _abort_if_unique_id_configured() call this
            # replaces. Only reached when it will actually raise, so a
            # reconfigure that leaves the address unchanged never aborts
            # against its own entry.
            self._abort_if_unique_id_configured()

        shared = await self._probe_on_shared_bus(params, unit_id, reconfigure_entry)
        if shared is not None:
            # data[CONF_MODBUS_FRAMER] is already the carried-forward framer.
            error, family = shared
        elif is_serial:
            error, family = await self._probe_and_detect_modbus(params, unit_id)
        else:
            error, family, framer = await self._probe_and_detect_modbus_tcp(
                host, port, unit_id
            )
            data[CONF_MODBUS_FRAMER] = framer

        return error, {
            **data,
            CONF_TRANSPORT: TRANSPORT_MODBUS,
            CONF_MODBUS_TYPE: self._modbus_type,
            CONF_MODBUS_UNIT: unit_id,
            CONF_MODBUS_FAMILY: family,
            "_title": title,
        }

    async def _validate_simulated(
        self, user_input, reconfigure_entry
    ) -> tuple[str | None, dict]:
        """Accept the simulated device: nothing to probe, the chosen model
        sets the family, and it sits at slave address 1. Only one simulated
        entry can exist."""
        model = simulated_model(user_input[CONF_SIM_MODEL])
        unique_id = f"{MODBUS_TYPE_SIMULATED}:{DEFAULT_MODBUS_UNIT}"
        await self.async_set_unique_id(unique_id, raise_on_progress=False)
        existing = self.hass.config_entries.async_entry_for_domain_unique_id(
            self.handler, unique_id
        )
        if existing and (
            reconfigure_entry is None or existing.entry_id != reconfigure_entry.entry_id
        ):
            self._abort_if_unique_id_configured()
        return None, {
            CONF_TRANSPORT: TRANSPORT_MODBUS,
            CONF_MODBUS_TYPE: MODBUS_TYPE_SIMULATED,
            CONF_MODBUS_UNIT: DEFAULT_MODBUS_UNIT,
            CONF_MODBUS_FAMILY: model.family,
            CONF_SIM_MODEL: model.name,
            CONF_SIM_PV_PEAK: user_input[CONF_SIM_PV_PEAK],
            CONF_SIM_BATTERY_KWH: user_input[CONF_SIM_BATTERY_KWH],
            CONF_SIM_BASE_LOAD: user_input[CONF_SIM_BASE_LOAD],
            "_title": f"HYXI Modbus (simulated {model.name})",
        }

    async def async_step_user(self, user_input=None):
        """Choose between the cloud API and a local Modbus link."""
        _LOGGER.debug(
            "Config flow: entering step_user (input provided=%s)",
            user_input is not None,
        )
        if user_input is not None:
            if user_input[CONF_TRANSPORT] == TRANSPORT_MODBUS:
                return await self.async_step_modbus()
            return await self.async_step_cloud()

        return self.async_show_form(
            step_id="user", data_schema=_build_transport_schema()
        )

    async def async_step_modbus(self, user_input=None):
        """Choose how the RS485 bus is attached."""
        _LOGGER.debug(
            "Config flow: entering step_modbus (input provided=%s)",
            user_input is not None,
        )
        if user_input is not None:
            self._modbus_type = user_input[CONF_MODBUS_TYPE]
            if self._modbus_type == MODBUS_TYPE_SIMULATED:
                return await self.async_step_modbus_simulated()
            if self._modbus_type == MODBUS_TYPE_SERIAL:
                return await self.async_step_modbus_serial()
            return await self.async_step_modbus_tcp()

        return self.async_show_form(
            step_id="modbus", data_schema=_build_modbus_type_schema()
        )

    async def _async_modbus_connection_step(self, step_id, schema, user_input):
        """Validate a Modbus connection type step.

        Shared by both fresh setup and reconfigure -- the two differ only in
        what happens on success, so that is the only thing branched here.
        Reconfigure is detected from the flow's own source rather than a
        separate parameter, since HA already tracks that distinction and a
        second signal saying the same thing would just be a way for the two
        to quietly disagree later.
        """
        # self.context.get("source") rather than the real ConfigFlow's
        # .source property they are equivalent (that property is exactly
        # this) -- direct access matches how this file already reads
        # self.context["entry_id"] in async_step_reauth.
        reconfiguring = self.context.get("source") == config_entries.SOURCE_RECONFIGURE
        reconfigure_entry = self._get_reconfigure_entry() if reconfiguring else None

        errors = {}
        if user_input is not None:
            error, data = await self._validate_modbus(
                user_input, reconfigure_entry=reconfigure_entry
            )
            if not error:
                title = data.pop("_title")
                if reconfigure_entry is not None:
                    # _validate_modbus already set self.unique_id (via
                    # async_set_unique_id) to whatever the new address
                    # computes to -- passed through explicitly here, or
                    # the entry keeps its pre-edit unique_id forever: the
                    # old address stays reserved, and the new one was
                    # only ever checked for collisions, never actually
                    # persisted as this entry's identity.
                    return self.async_update_reload_and_abort(
                        reconfigure_entry,
                        title=title,
                        data=data,
                        unique_id=self.unique_id,
                    )
                return self.async_create_entry(
                    title=title, data=data, options=default_entry_options(modbus=True)
                )
            errors["base"] = error

        return self.async_show_form(step_id=step_id, data_schema=schema, errors=errors)

    async def async_step_modbus_tcp(self, user_input=None):
        """Configure an RS485-to-Ethernet gateway."""
        return await self._async_modbus_connection_step(
            "modbus_tcp", _build_modbus_tcp_schema(), user_input
        )

    async def async_step_modbus_serial(self, user_input=None):
        """Configure a directly attached USB RS485 adapter."""
        return await self._async_modbus_connection_step(
            "modbus_serial", _build_modbus_serial_schema(), user_input
        )

    async def async_step_modbus_simulated(self, user_input=None):
        """Size the simulated inverter, battery and house."""
        return await self._async_modbus_connection_step(
            "modbus_simulated", _build_simulated_schema(), user_input
        )

    async def async_step_reconfigure(self, user_input=None):
        """Change an existing Modbus entry's connection details.

        Scoped to connection details only -- host/port, device/baud, and the
        slave address -- not the transport itself. A cloud entry's unique ID
        is an account key; a Modbus entry's is a connection address. Those
        are different enough kinds of identity that "reconfigure into a
        different transport" would really be a different entry, not an edit
        of this one, so this step only ever runs for entries that were
        already Modbus.

        Re-runs the same probe-and-detect used at setup, on purpose: if the
        device at the new address is a different family than the one
        stored, that gets caught and corrected here rather than left wrong
        until someone notices the sensors look off.
        """
        entry = self._get_reconfigure_entry()
        self._modbus_type = entry.data.get(CONF_MODBUS_TYPE, MODBUS_TYPE_TCP)

        if user_input is not None:
            self._modbus_type = user_input[CONF_MODBUS_TYPE]
            if self._modbus_type == MODBUS_TYPE_SIMULATED:
                return await self.async_step_reconfigure_simulated()
            if self._modbus_type == MODBUS_TYPE_SERIAL:
                return await self.async_step_reconfigure_serial()
            return await self.async_step_reconfigure_tcp()

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_build_modbus_type_schema(default=self._modbus_type),
        )

    async def async_step_reconfigure_tcp(self, user_input=None):
        """Edit an RS485-to-Ethernet gateway's connection details."""
        entry = self._get_reconfigure_entry()
        return await self._async_modbus_connection_step(
            "reconfigure_tcp", _build_modbus_tcp_schema(entry.data), user_input
        )

    async def async_step_reconfigure_serial(self, user_input=None):
        """Edit a USB RS485 adapter's connection details."""
        entry = self._get_reconfigure_entry()
        return await self._async_modbus_connection_step(
            "reconfigure_serial", _build_modbus_serial_schema(entry.data), user_input
        )

    async def async_step_reconfigure_simulated(self, user_input=None):
        """Switch to, or resize, the simulated inverter and battery."""
        entry = self._get_reconfigure_entry()
        return await self._async_modbus_connection_step(
            "reconfigure_simulated", _build_simulated_schema(entry.data), user_input
        )

    async def async_step_cloud(self, user_input=None):
        """Handle credentials for the HYXI Cloud API."""
        _LOGGER.debug(
            "Config flow: entering step_cloud (input provided=%s)",
            user_input is not None,
        )
        errors = {}
        default_region = default_region_for_country(self.hass.config.country)

        if user_input is not None:
            # Prevent duplicate entries by using the Access Key as a Unique ID
            await self.async_set_unique_id(user_input[CONF_ACCESS_KEY])
            self._abort_if_unique_id_configured()

            credentials = dict(user_input)
            enable_push = credentials.pop(CONF_ENABLE_PUSH, False)
            base_url = resolve_base_url(credentials.get(CONF_REGION))
            error = await self._validate_input(credentials, base_url)
            if not error:
                data = {
                    **credentials,
                    "base_url": base_url,
                    CONF_TRANSPORT: TRANSPORT_CLOUD,
                }
                if enable_push:
                    self._cloud_data = data
                    return await self.async_step_cloud_push()
                return self.async_create_entry(
                    title="HYXI Cloud",
                    data=data,
                    options=default_entry_options(modbus=False),
                )

            errors["base"] = error

        return self.async_show_form(
            step_id="cloud",
            data_schema=_build_user_schema(default_region, include_push=True),
            errors=errors,
            description_placeholders={"link": BASE_URL_DEFAULT},
        )

    async def async_step_cloud_push(self, user_input=None):
        """Ask where HYXI's cloud should send push data, for a new entry
        with push turned on: Home Assistant Cloud or Home Assistant's
        external HTTPS URL when left empty, otherwise a custom HTTPS URL."""
        errors = {}
        if user_input is not None:
            push_url = (user_input.get(CONF_PUSH_URL) or "").strip()
            if _push_callback_reachable(self.hass, push_url):
                # Another flow for these keys may have finished meanwhile.
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="HYXI Cloud",
                    data=self._cloud_data,
                    options={
                        **default_entry_options(modbus=False),
                        CONF_ENABLE_PUSH: True,
                        **({CONF_PUSH_URL: push_url} if push_url else {}),
                    },
                )
            errors["base"] = "no_public_url"

        return self.async_show_form(
            step_id="cloud_push",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Optional(CONF_PUSH_URL): selector.TextSelector()}),
                user_input or {},
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data):
        """Trigger reauth flow when authentication fails."""
        _LOGGER.debug(
            "Config flow: entering step_reauth for entry %s",
            self.context.get("entry_id"),
        )
        self.reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Handle reauth confirmation.

        Also lets the user correct the server region -- useful if it was
        picked wrong at install time, or the account was migrated to a
        different HYXI regional server. Defaults to the entry's current
        region so most users can just re-enter credentials unchanged.
        """
        _LOGGER.debug(
            "Config flow: entering step_reauth_confirm (input provided=%s)",
            user_input is not None,
        )
        errors = {}
        entry = self.reauth_entry
        default_region = (
            (
                entry.data.get(CONF_REGION)
                or region_for_base_url(entry.data.get("base_url"))
            )
            if entry is not None
            else DEFAULT_REGION
        )

        if user_input is not None:
            if entry is None:
                raise ValueError("reauth_entry is not set")
            base_url = resolve_base_url(user_input.get(CONF_REGION))
            error = await self._validate_input(user_input, base_url)
            if not error:
                return self.async_update_reload_and_abort(
                    entry, data={**entry.data, **user_input, "base_url": base_url}
                )
            errors["base"] = error

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_build_user_schema(default_region),
            errors=errors,
            description_placeholders={"link": BASE_URL_DEFAULT},
        )


class HyxiOptionsFlowHandler(config_entries.OptionsFlowWithReload):
    """Handle HYXI optional settings (The Slider)."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        """Initialize options flow."""
        self._config_entry = config_entry
        self._options: dict = {}
        # The Energy dashboard's settings, read once per flow.
        self._dashboard: dict[str, Any] | None = None
        # The pages shown so far, for going back.
        self._history: list[str] = []

    @callback
    def async_show_form(
        self,
        *,
        step_id: str | None = None,
        data_schema: vol.Schema | None = None,
        **kwargs: Any,
    ) -> config_entries.ConfigFlowResult:
        """Show a page; every page after the first can go back."""
        if self._remember(step_id) and data_schema is not None:
            data_schema = data_schema.extend(
                {vol.Optional(GO_BACK, default=False): selector.BooleanSelector()}
            )
        return super().async_show_form(
            step_id=step_id, data_schema=data_schema, **kwargs
        )

    @callback
    def async_show_menu(
        self,
        *,
        step_id: str | None = None,
        menu_options: Any,
        **kwargs: Any,
    ) -> config_entries.ConfigFlowResult:
        """Show a menu; every menu after the first page can go back."""
        if self._remember(step_id):
            menu_options = [*menu_options, GO_BACK]
        return super().async_show_menu(
            step_id=step_id, menu_options=menu_options, **kwargs
        )

    def _remember(self, step_id: str | None) -> bool:
        """Note a page as shown; whether there's a page to go back to."""
        if step_id and (not self._history or self._history[-1] != step_id):
            self._history.append(step_id)
        return len(self._history) > 1

    async def async_step_go_back(self, user_input=None):
        """Show the previous page again, without saving the current one."""
        self._history.pop()
        return await getattr(self, f"async_step_{self._history[-1]}")()

    async def async_step_init(self, user_input=None):
        """Manage the options form."""
        if user_input is not None:
            return await self._process_options_input(user_input)

        return self._show_options_form()

    async def _process_options_input(self, user_input: dict):
        """Apply the submitted options form to self._options.

        Reloads this step to reveal newly-relevant fields when the user just
        turned on battery control or push, hands off to the Energy Manager
        step when EM is enabled, or otherwise persists the finished options.
        """
        # Preserve all existing options, update with new values
        self._options = (
            dict(self._options) if self._options else dict(self._config_entry.options)
        )
        self._options["update_interval"] = user_input.get(
            "update_interval", user_input.get("update_interval_modbus")
        )
        self._options[CONF_BACK_DISCOVERY] = user_input.get(CONF_BACK_DISCOVERY, False)

        was_battery_control_enabled = self._options.get("enable_battery_control", False)
        was_push_enabled = self._options.get(CONF_ENABLE_PUSH, False)

        if "enable_battery_control" in user_input:
            self._options["enable_battery_control"] = user_input[
                "enable_battery_control"
            ]

        self._apply_push_input(user_input)

        enable_em = self._options.get(CONF_EM_ENABLED, False)
        if "enable_energy_manager" in user_input:
            enable_em = user_input["enable_energy_manager"]

        # EM requires battery control — auto-enable if user turned on EM
        if enable_em and not self._options.get("enable_battery_control"):
            self._options["enable_battery_control"] = True

        # If user just enabled battery_control, but enable_energy_manager wasn't in user_input,
        # reload the step to reveal it (only if a control-capable device exists).
        if (
            self._has_control_capable_device()
            and self._options.get("enable_battery_control", False)
            and not was_battery_control_enabled
            and "enable_energy_manager" not in user_input
        ):
            return await self.async_step_init()

        # If user just enabled push, reload step to reveal rate/url input fields
        if (
            self._options.get(CONF_ENABLE_PUSH, False)
            and not was_push_enabled
            and CONF_PUSH_RATE not in user_input
        ):
            return await self.async_step_init()

        if (
            self._options.get(CONF_ENABLE_PUSH, False)
            and CONF_PUSH_RATE in user_input
            and not _push_callback_reachable(
                self.hass, self._options.get(CONF_PUSH_URL) or ""
            )
        ):
            return self._show_options_form(errors={"base": "no_public_url"})

        if enable_em:
            self._options[CONF_EM_ENABLED] = True
            return await self.async_step_energy_manager()

        self._drop_stale_em_and_push_keys()
        return self.async_create_entry(title="", data=self._options)

    def _apply_push_input(self, user_input: dict) -> None:
        """Copy the submitted push settings into self._options."""
        if CONF_ENABLE_PUSH in user_input:
            self._options[CONF_ENABLE_PUSH] = user_input[CONF_ENABLE_PUSH]
        if CONF_PUSH_RATE in user_input:
            # SelectSelector always returns strings; coerce back to int for SDK
            self._options[CONF_PUSH_RATE] = int(user_input[CONF_PUSH_RATE])
        if CONF_PUSH_URL in user_input:
            self._options[CONF_PUSH_URL] = (user_input[CONF_PUSH_URL] or "").strip()

    def _drop_stale_em_and_push_keys(self) -> None:
        """Remove EM keys (EM is disabled), and push keys too if push ended
        up disabled by this submission.
        """
        for key in EM_OPTION_KEYS:
            self._options.pop(key, None)

        # Push disabled — remove push keys if they were previously set
        if not self._options.get(CONF_ENABLE_PUSH, False):
            self._options.pop(CONF_PUSH_RATE, None)
            self._options.pop(CONF_PUSH_URL, None)

    def _show_options_form(self, errors: dict[str, str] | None = None):
        """Build and show the options form, pre-filled with current values."""
        # Pull current values or defaults
        options = self._options if self._options else self._config_entry.options
        is_modbus = is_modbus_entry(self._config_entry)
        # Modbus and cloud both store this as "update_interval", but a
        # rate-limited cloud API and a wire mean very different numbers
        # (minutes vs seconds -- see modbus_coordinator.py), so each
        # transport gets its own schema key with a label that says which,
        # rather than one field whose unit silently depends on transport.
        interval_key = "update_interval_modbus" if is_modbus else "update_interval"
        current_interval = options.get(
            "update_interval",
            DEFAULT_MODBUS_INTERVAL if is_modbus else DEFAULT_CLOUD_INTERVAL,
        )
        em_enabled = options.get(CONF_EM_ENABLED, False)
        has_control_capable = self._has_control_capable_device()
        device_control_offered = bool(
            self._get_sns_where(
                lambda device_type: offers_device_control(
                    self._config_entry, device_type
                )
            )
        )

        # Annotated explicitly -- without it, mypy narrows both the key and
        # value types to this first entry (Required, All) and rejects the
        # Optional keys and selector values added conditionally below.
        schema_dict: dict[vol.Marker, Any] = {
            # Slider for Interval
            vol.Required(interval_key, default=current_interval): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=60)
            ),
        }

        # Alarm-based discovery and real-time push are both cloud services:
        # discovery walks the account's alarm records, and push is a webhook
        # subscription registered with HYXI's servers. A point-to-point RS485
        # link has neither, so a Modbus entry never shows them.
        if not is_modbus_entry(self._config_entry):
            schema_dict[
                vol.Optional(
                    CONF_BACK_DISCOVERY,
                    default=options.get(CONF_BACK_DISCOVERY, False),
                )
            ] = selector.BooleanSelector()
            schema_dict[
                vol.Optional(
                    CONF_ENABLE_PUSH,
                    default=options.get(CONF_ENABLE_PUSH, False),
                )
            ] = selector.BooleanSelector()

        # If push is enabled, show the rate and url inputs
        if options.get(CONF_ENABLE_PUSH, False):
            schema_dict[
                vol.Required(
                    CONF_PUSH_RATE,
                    # default must be str to match SelectSelector string option values
                    default=str(options.get(CONF_PUSH_RATE, DEFAULT_PUSH_RATE)),
                )
            ] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=PUSH_RATE_OPTIONS,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            )
            schema_dict[
                vol.Optional(
                    CONF_PUSH_URL,
                    default=options.get(CONF_PUSH_URL, ""),
                )
            ] = selector.TextSelector()

        if device_control_offered:
            battery_control_on = options.get("enable_battery_control", False)
            schema_dict[
                vol.Optional(
                    "enable_battery_control",
                    default=battery_control_on,
                )
            ] = selector.BooleanSelector()
            # EM drives a controllable battery, so its toggle shows only
            # with one.
            if battery_control_on and has_control_capable:
                schema_dict[
                    vol.Optional("enable_energy_manager", default=em_enabled)
                ] = selector.BooleanSelector()

        return self.async_show_form(
            step_id="init", data_schema=vol.Schema(schema_dict), errors=errors
        )

    async def _async_with_dashboard(self, options: Mapping[str, Any]) -> dict[str, Any]:
        """The options, with empty Energy Manager fields filled in from Home
        Assistant's Energy dashboard."""
        if self._dashboard is None:
            self._dashboard = await energy_dashboard.async_suggestions(self.hass)
        merged = dict(options)
        for key, value in self._dashboard.items():
            if not merged.get(key):
                merged[key] = value
        return merged

    def _save_energy_manager_input(self, user_input: dict) -> None:
        """Save the energy manager user input."""
        self._options[CONF_EM_P1_ENTITY] = user_input[CONF_EM_P1_ENTITY]
        self._options[CONF_EM_INVERTER_SN] = user_input[CONF_EM_INVERTER_SN]
        # A cleared optional entity field is left out of user_input.
        for key in (
            CONF_EM_EXTRA_PV_ENTITIES,
            CONF_EM_BIG_LOAD_ENTITIES,
            CONF_EM_FORECAST_ENTITY,
        ):
            if user_input.get(key):
                self._options[key] = user_input[key]
            else:
                self._options.pop(key, None)
        self._options[CONF_EM_BATTERY_OVERRIDE] = user_input.get(
            CONF_EM_BATTERY_OVERRIDE, False
        )
        if user_input.get(CONF_EM_BATTERY_OVERRIDE):
            self._options[CONF_EM_BATTERY_CAPACITY] = user_input.get(
                CONF_EM_BATTERY_CAPACITY, 2000
            )
        else:
            self._options.pop(CONF_EM_BATTERY_CAPACITY, None)
        self._options[CONF_EM_LOOP_INTERVAL] = user_input.get(CONF_EM_LOOP_INTERVAL, 15)
        self._options[CONF_EM_DRY_RUN] = user_input.get(CONF_EM_DRY_RUN, False)
        self._options[CONF_EM_TARIFF_SUPPLIER] = user_input.get(
            CONF_EM_TARIFF_SUPPLIER, SUPPLIER_NONE
        )
        self._options[CONF_EM_AI_ENABLED] = user_input.get(CONF_EM_AI_ENABLED, False)
        self._options[CONF_EM_EV_ENABLED] = user_input.get(CONF_EM_EV_ENABLED, False)

    async def async_step_energy_manager(self, user_input=None):
        """Configure the Energy Manager -- P1 entity, forecast, inverter SN."""
        _LOGGER.debug(
            "Config flow: entering step_energy_manager (input provided=%s)",
            user_input is not None,
        )
        if user_input is not None and user_input.get(GO_BACK):
            return await self.async_step_go_back()
        if user_input is not None:
            self._save_energy_manager_input(user_input)
            if self._options[CONF_EM_EV_ENABLED]:
                return await self.async_step_em_ev_charger()
            for key in EM_EV_OPTION_KEYS:
                if key != CONF_EM_EV_ENABLED:
                    self._options.pop(key, None)
            return await self._async_after_ev_charger()

        # Build inverter SN options from coordinator data. EM drives the
        # battery through the same set_mode_* surface the manual mode buttons
        # use, so every control-capable device (including a HALO over local
        # Modbus) can run it.
        sn_options = self._get_control_capable_sns()
        current_sn = (self._options or self._config_entry.options).get(
            CONF_EM_INVERTER_SN, ""
        )
        if not current_sn and len(sn_options) == 1:
            current_sn = sn_options[0]

        suggested = await self._async_with_dashboard(
            self._options or self._config_entry.options
        )
        schema = self.add_suggested_values_to_schema(
            _build_em_schema(suggested, sn_options, current_sn), suggested
        )

        return self.async_show_form(step_id="energy_manager", data_schema=schema)

    async def async_step_em_ev_charger(self, user_input=None):
        """The EV charger the Energy Manager steers."""
        errors: dict[str, str] = {}
        if user_input is not None and user_input.get(GO_BACK):
            return await self.async_step_go_back()
        if user_input is not None:
            if not user_input.get(CONF_EM_EV_SWITCH_ENTITY):
                errors[CONF_EM_EV_SWITCH_ENTITY] = "ev_switch_required"
            elif not user_input.get(CONF_EM_EV_POWER_ENTITY):
                errors[CONF_EM_EV_POWER_ENTITY] = "ev_power_required"
            elif (
                user_input[CONF_EM_EV_MAX_CURRENT] < user_input[CONF_EM_EV_MIN_CURRENT]
            ):
                errors[CONF_EM_EV_MAX_CURRENT] = "ev_max_below_min"
            elif user_input.get(CONF_EM_EV_CAR_SOC_ENTITY) and not user_input.get(
                CONF_EM_EV_CAR_CAPACITY
            ):
                errors[CONF_EM_EV_CAR_CAPACITY] = "ev_capacity_required"
            else:
                for key in (
                    CONF_EM_EV_SWITCH_ENTITY,
                    CONF_EM_EV_CURRENT_ENTITY,
                    CONF_EM_EV_POWER_ENTITY,
                    CONF_EM_EV_MAIN_FUSE,
                    CONF_EM_EV_PHASE_CURRENT_ENTITIES,
                    CONF_EM_EV_CAR_SOC_ENTITY,
                    CONF_EM_EV_CAR_CAPACITY,
                    CONF_EM_EV_CONNECTED_ENTITY,
                    CONF_EM_EV_CONNECTED_STATES,
                ):
                    self._set_or_drop(key, user_input)
                for key in (
                    CONF_EM_EV_MIN_CURRENT,
                    CONF_EM_EV_MAX_CURRENT,
                    CONF_EM_EV_VOLTAGE,
                ):
                    self._options[key] = user_input[key]
                self._options[CONF_EM_EV_PHASES] = int(user_input[CONF_EM_EV_PHASES])
                return await self._async_after_ev_charger()
        options = self._options
        suggested = {
            key: options[key]
            for key in (
                CONF_EM_EV_SWITCH_ENTITY,
                CONF_EM_EV_CURRENT_ENTITY,
                CONF_EM_EV_POWER_ENTITY,
                CONF_EM_EV_MAIN_FUSE,
                CONF_EM_EV_PHASE_CURRENT_ENTITIES,
                CONF_EM_EV_CAR_SOC_ENTITY,
                CONF_EM_EV_CAR_CAPACITY,
                CONF_EM_EV_CONNECTED_ENTITY,
                CONF_EM_EV_CONNECTED_STATES,
            )
            if key in options
        }
        return self.async_show_form(
            step_id="em_ev_charger",
            data_schema=self.add_suggested_values_to_schema(
                _build_ev_charger_schema(options), suggested
            ),
            errors=errors,
        )

    async def _async_after_ev_charger(self):
        """The price pages when a supplier is picked; otherwise what comes
        after them."""
        if self._options[CONF_EM_TARIFF_SUPPLIER] != SUPPLIER_NONE:
            return await self.async_step_em_tariff_source()
        for key in EM_TARIFF_OPTION_KEYS:
            self._options.pop(key, None)
        return await self._async_after_tariffs()

    def _supplier(self):
        return SUPPLIERS_BY_KEY.get(
            self._options.get(CONF_EM_TARIFF_SUPPLIER, ""),
            SUPPLIERS_BY_KEY[SUPPLIER_OTHER],
        )

    def _tariff_placeholders(self) -> dict[str, str]:
        supplier = self._supplier()
        return {
            "supplier": supplier.name,
            "integrations": "\n".join(
                f"- [{integration.name}]({integration.url})"
                for integration in integrations_for(supplier)
            ),
        }

    async def async_step_em_tariff_source(self, user_input=None):
        """Choose where the supplier's prices come from."""
        return self.async_show_menu(
            step_id="em_tariff_source",
            menu_options=[
                f"em_tariff_{source.value}" for source in sources_for(self._supplier())
            ],
            description_placeholders=self._tariff_placeholders(),
        )

    async def async_step_em_tariff_integration(self, user_input=None):
        """Use another integration's price sensor; it must be installed first."""
        errors: dict[str, str] = {}
        if user_input is not None and user_input.get(GO_BACK):
            return await self.async_step_go_back()
        if user_input is not None:
            entity_id = user_input.get(CONF_EM_TARIFF_PRICE_ENTITY)
            if not entity_id or self.hass.states.get(entity_id) is None:
                errors["base"] = "price_entity_missing"
            else:
                self._options[CONF_EM_TARIFF_SOURCE] = PriceSource.INTEGRATION.value
                self._options[CONF_EM_TARIFF_PRICE_ENTITY] = entity_id
                return await self.async_step_em_tariff_costs()
        schema = vol.Schema(
            {
                # Optional, so the page can go back with it empty.
                vol.Optional(CONF_EM_TARIFF_PRICE_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                )
            }
        )
        suggested = await self._async_with_dashboard(self._options)
        if not suggested.get(CONF_EM_TARIFF_PRICE_ENTITY):
            # The supplier's sensor of the Enever integration, when installed.
            enever = supplier_price_entity(self.hass, self._supplier())
            if enever:
                suggested[CONF_EM_TARIFF_PRICE_ENTITY] = enever
        return self.async_show_form(
            step_id="em_tariff_integration",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
            description_placeholders=self._tariff_placeholders(),
        )

    async def _api_key_step(
        self, step_id: str, source: PriceSource, user_input, extra: dict
    ):
        errors: dict[str, str] = {}
        if user_input is not None and user_input.get(GO_BACK):
            return await self.async_step_go_back()
        if user_input is not None:
            api_key = (user_input.get(CONF_EM_TARIFF_API_KEY) or "").strip()
            if not api_key:
                errors["base"] = "api_key_required"
            else:
                self._options[CONF_EM_TARIFF_SOURCE] = source.value
                self._options[CONF_EM_TARIFF_API_KEY] = api_key
                for key in extra:
                    self._options[key] = (user_input.get(key) or "").strip()
                return await self.async_step_em_tariff_costs()
        schema = vol.Schema(
            {
                # Optional, so the page can go back with it empty.
                vol.Optional(CONF_EM_TARIFF_API_KEY): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                **{
                    vol.Required(key, default=default): selector.TextSelector()
                    for key, default in extra.items()
                },
            }
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=schema,
            errors=errors,
            description_placeholders=self._tariff_placeholders(),
        )

    async def async_step_em_tariff_enever(self, user_input=None):
        """Use Enever's price feed, which needs the user's Enever token."""
        return await self._api_key_step(
            "em_tariff_enever", PriceSource.ENEVER, user_input, {}
        )

    async def async_step_em_tariff_entsoe(self, user_input=None):
        """Use ENTSO-E's day-ahead prices, which need a security token."""
        area = self._options.get(CONF_EM_TARIFF_AREA) or ENTSOE_AREA_NL
        return await self._api_key_step(
            "em_tariff_entsoe",
            PriceSource.ENTSOE,
            user_input,
            {CONF_EM_TARIFF_AREA: area},
        )

    async def async_step_em_tariff_day_ahead(self, user_input=None):
        """Use EnergyZero's public day-ahead prices; nothing to ask."""
        self._options[CONF_EM_TARIFF_SOURCE] = PriceSource.DAY_AHEAD.value
        return await self.async_step_em_tariff_costs()

    async def async_step_em_tariff_costs(self, user_input=None):
        """Price components on top of the source's prices, and the battery
        trading choices."""
        if user_input is not None and user_input.get(GO_BACK):
            return await self.async_step_go_back()
        if user_input is not None:
            for key in (
                CONF_EM_TARIFF_MARKUP,
                CONF_EM_TARIFF_ENERGY_TAX,
                CONF_EM_TARIFF_VAT,
                CONF_EM_TARIFF_FEED_IN_ADJUST,
                CONF_EM_TARIFF_FEED_IN_FACTOR,
                CONF_EM_TARIFF_EFFICIENCY,
                CONF_EM_TARIFF_WEAR_COST,
                CONF_EM_TARIFF_GRID_CHARGE,
                CONF_EM_TARIFF_EXPORT,
            ):
                self._options[key] = user_input[key]
            for key in (
                CONF_EM_TARIFF_FEED_IN_ENTITY,
                CONF_EM_TARIFF_NET_METERING_UNTIL,
            ):
                if user_input.get(key):
                    self._options[key] = user_input[key]
                else:
                    self._options.pop(key, None)
            self._drop_other_source_keys()
            return await self._async_after_tariffs()
        return self.async_show_form(
            step_id="em_tariff_costs",
            data_schema=self.add_suggested_values_to_schema(
                _build_tariff_costs_schema(self._options),
                {
                    **self._net_metering_suggestion(),
                    **await self._async_with_dashboard(self._options),
                },
            ),
            description_placeholders=self._tariff_placeholders(),
        )

    def _net_metering_suggestion(self) -> dict[str, str]:
        """The Dutch net-metering end date for a Dutch supplier whose prices
        page was never saved with this field; nothing otherwise."""
        if (
            CONF_EM_TARIFF_FEED_IN_FACTOR in self._options
            or self._options.get(CONF_EM_TARIFF_SUPPLIER, SUPPLIER_OTHER)
            == SUPPLIER_OTHER
        ):
            return {}
        return {CONF_EM_TARIFF_NET_METERING_UNTIL: EM_TARIFF_NL_NET_METERING_END}

    async def _async_after_tariffs(self):
        """The AI planner's pages when it's on; otherwise save."""
        if self._options.get(CONF_EM_AI_ENABLED):
            return await self.async_step_em_ai_backend()
        for key in EM_AI_OPTION_KEYS:
            self._options.pop(key, None)
        return self.async_create_entry(title="", data=self._options)

    async def async_step_em_ai_backend(self, user_input=None):
        """Choose how the planner reaches a model."""
        return self.async_show_menu(
            step_id="em_ai_backend",
            menu_options=[f"em_ai_{backend.value}" for backend in Backend],
        )

    async def async_step_em_ai_optimizer(self, user_input=None):
        """Use the built-in planner: nothing to ask about a model."""
        self._options[CONF_EM_AI_BACKEND] = Backend.OPTIMIZER.value
        for key in (
            CONF_EM_AI_TASK_ENTITY,
            CONF_EM_AI_URL,
            CONF_EM_AI_MODEL,
            CONF_EM_AI_API_KEY,
            CONF_EM_AI_INTERVAL,
            CONF_EM_AI_RUNS_PER_DAY,
            CONF_EM_AI_NOTES,
        ):
            self._options.pop(key, None)
        return await self.async_step_em_ai_inputs()

    async def async_step_em_ai_ai_task(self, user_input=None):
        """Use one of Home Assistant's AI Task entities."""
        if user_input is not None and user_input.get(GO_BACK):
            return await self.async_step_go_back()
        if user_input is not None:
            self._options[CONF_EM_AI_BACKEND] = Backend.AI_TASK.value
            for key in (CONF_EM_AI_URL, CONF_EM_AI_MODEL, CONF_EM_AI_API_KEY):
                self._options.pop(key, None)
            self._set_or_drop(CONF_EM_AI_TASK_ENTITY, user_input)
            return await self.async_step_em_ai_inputs()
        schema = vol.Schema(_optional_entity(CONF_EM_AI_TASK_ENTITY, "ai_task"))
        return self.async_show_form(
            step_id="em_ai_ai_task",
            data_schema=self.add_suggested_values_to_schema(schema, self._options),
        )

    async def async_step_em_ai_openai(self, user_input=None):
        """Use an OpenAI-compatible endpoint, such as a local llama.cpp."""
        errors: dict[str, str] = {}
        if user_input is not None and user_input.get(GO_BACK):
            return await self.async_step_go_back()
        if user_input is not None:
            url = (user_input.get(CONF_EM_AI_URL) or "").strip()
            model = (user_input.get(CONF_EM_AI_MODEL) or "").strip()
            if not url.startswith(("http://", "https://")):
                errors[CONF_EM_AI_URL] = "invalid_url"
            elif not model:
                errors[CONF_EM_AI_MODEL] = "model_required"
            else:
                self._options[CONF_EM_AI_BACKEND] = Backend.OPENAI.value
                self._options.pop(CONF_EM_AI_TASK_ENTITY, None)
                self._options[CONF_EM_AI_URL] = url
                self._options[CONF_EM_AI_MODEL] = model
                key = (user_input.get(CONF_EM_AI_API_KEY) or "").strip()
                if key:
                    self._options[CONF_EM_AI_API_KEY] = key
                else:
                    self._options.pop(CONF_EM_AI_API_KEY, None)
                return await self.async_step_em_ai_inputs()
        # Optional, so the page can go back with them empty.
        schema = vol.Schema(
            {
                vol.Optional(CONF_EM_AI_URL): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.URL)
                ),
                vol.Optional(CONF_EM_AI_MODEL): selector.TextSelector(),
                vol.Optional(CONF_EM_AI_API_KEY): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
            }
        )
        suggested = {
            key: self._options[key]
            for key in (CONF_EM_AI_URL, CONF_EM_AI_MODEL)
            if key in self._options
        }
        return self.async_show_form(
            step_id="em_ai_openai",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )

    def _set_or_drop(self, key: str, user_input: Mapping[str, Any]) -> None:
        """Keep a field's value, or drop the option when it was left empty."""
        if user_input.get(key) not in (None, "", []):
            self._options[key] = user_input[key]
        else:
            self._options.pop(key, None)

    async def async_step_em_ai_inputs(self, user_input=None):
        """How often and how far ahead to plan, and what the plan uses."""
        if user_input is not None and user_input.get(GO_BACK):
            return await self.async_step_go_back()
        if user_input is not None:
            for key in (CONF_EM_AI_RUNS_PER_DAY, CONF_EM_AI_INTERVAL):
                if key in user_input:
                    self._options[key] = int(user_input[key])
            self._options[CONF_EM_AI_HORIZON] = int(user_input[CONF_EM_AI_HORIZON])
            self._options[CONF_EM_AI_LEARN_DAYS] = int(
                user_input[CONF_EM_AI_LEARN_DAYS]
            )
            self._options[CONF_EM_AI_SOLAR_CORRECTION] = user_input[
                CONF_EM_AI_SOLAR_CORRECTION
            ]
            large_loads = set(self._options.get(CONF_EM_BIG_LOAD_ENTITIES, ()))
            user_input[CONF_EM_AI_LOAD_ENTITIES] = [
                entity_id
                for entity_id in user_input.get(CONF_EM_AI_LOAD_ENTITIES, [])
                if entity_id not in large_loads
            ]
            for key in (
                *AI_INPUT_ENTITY_KEYS,
                CONF_EM_AI_IMPORT_LIMIT,
                CONF_EM_AI_NOTES,
            ):
                self._set_or_drop(key, user_input)
            return await self.async_step_em_ai_heating()
        return self.async_show_form(
            step_id="em_ai_inputs",
            data_schema=self.add_suggested_values_to_schema(
                _build_ai_inputs_schema(self._options), self._options
            ),
        )

    async def async_step_em_ai_heating(self, user_input=None):
        """The heat pump, when there is one."""
        if user_input is not None and user_input.get(GO_BACK):
            return await self.async_step_go_back()
        if user_input is not None:
            for key in (*AI_HEATING_ENTITY_KEYS, CONF_EM_AI_HP_RATED_W):
                self._set_or_drop(key, user_input)
            self._options[CONF_EM_AI_PREHEAT_OFFSET] = user_input[
                CONF_EM_AI_PREHEAT_OFFSET
            ]
            self._options[CONF_EM_AI_MIN_TEMP] = user_input[CONF_EM_AI_MIN_TEMP]
            self._options[CONF_EM_AI_HOUSE_HOURS] = user_input[CONF_EM_AI_HOUSE_HOURS]
            if not self._options.get(CONF_EM_AI_CLIMATE_ENTITY):
                # Without a thermostat nothing is steered: the heating
                # settings are left out. The power sensor stays, as a
                # large load.
                for key in HEAT_PUMP_STEERING_KEYS:
                    self._options.pop(key, None)
            return self.async_create_entry(title="", data=self._options)
        return self.async_show_form(
            step_id="em_ai_heating",
            data_schema=self.add_suggested_values_to_schema(
                _build_ai_heating_schema(self._options), self._options
            ),
        )

    def _drop_other_source_keys(self) -> None:
        """Remove the settings of price sources other than the chosen one."""
        source = self._options.get(CONF_EM_TARIFF_SOURCE)
        if source != PriceSource.INTEGRATION:
            self._options.pop(CONF_EM_TARIFF_PRICE_ENTITY, None)
        if source not in (PriceSource.ENEVER, PriceSource.ENTSOE):
            self._options.pop(CONF_EM_TARIFF_API_KEY, None)
        if source != PriceSource.ENTSOE:
            self._options.pop(CONF_EM_TARIFF_AREA, None)

    def _get_sns_where(self, matches: Callable[[str], bool]) -> list[str]:
        """Get serial numbers of coordinator devices whose normalized type
        `matches`."""
        if self._config_entry.state is not config_entries.ConfigEntryState.LOADED:
            return []
        coordinator = self._config_entry.runtime_data
        if not coordinator.data:
            return []
        return [
            sn
            for sn, dev_data in coordinator.data.items()
            if matches(device_type_of(dev_data))
        ]

    def _get_control_capable_sns(self) -> list[str]:
        """Serial numbers of devices whose battery this entry can control
        (see is_control_capable_device_type in const.py).

        This is also the set the Energy Manager can drive -- EM writes go
        through the same ``set_mode_*`` surface as the manual mode buttons.
        """
        return self._get_sns_where(
            lambda device_type: is_control_capable_device_type(
                self._config_entry, device_type
            )
        )

    def _has_control_capable_device(self) -> bool:
        """Check if any control-capable device exists (see _get_control_capable_sns)."""
        return len(self._get_control_capable_sns()) > 0
