"""Integration tests for the Energy Manager's AI planner: its options pages,
asking a model through an AI Task or an OpenAI-compatible endpoint, the
planner's entities, the engine following the plan and steering heating."""

import json
from datetime import datetime, timedelta
from http import HTTPStatus
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant import data_entry_flow
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.hyxi_cloud_dev import ai_planner, tariff_manager
from custom_components.hyxi_cloud_dev.ai_plan import (
    Backend,
    BatteryAction,
    HeatingAction,
    Plan,
    PlanSlot,
)
from custom_components.hyxi_cloud_dev.const import (
    CONF_EM_AI_API_KEY,
    CONF_EM_AI_BACKEND,
    CONF_EM_AI_CLIMATE_ENTITY,
    CONF_EM_AI_ENABLED,
    CONF_EM_AI_HORIZON,
    CONF_EM_AI_HP_COP_ENTITY,
    CONF_EM_AI_HP_POWER_ENTITY,
    CONF_EM_AI_HP_RATED_W,
    CONF_EM_AI_IMPORT_LIMIT,
    CONF_EM_AI_INTERVAL,
    CONF_EM_AI_LOAD_ENTITIES,
    CONF_EM_AI_MIN_TEMP,
    CONF_EM_AI_MODEL,
    CONF_EM_AI_NOTES,
    CONF_EM_AI_OUTDOOR_ENTITY,
    CONF_EM_AI_PREHEAT_OFFSET,
    CONF_EM_AI_RUNS_PER_DAY,
    CONF_EM_AI_SOLAR_ENTITY,
    CONF_EM_AI_TASK_ENTITY,
    CONF_EM_AI_URL,
    CONF_EM_AI_WEATHER_ENTITY,
    CONF_EM_BIG_LOAD_ENTITIES,
    CONF_EM_DRY_RUN,
    CONF_EM_ENABLED,
    CONF_EM_INVERTER_SN,
    CONF_EM_P1_ENTITY,
    CONF_EM_TARIFF_EXPORT,
    CONF_EM_TARIFF_SOURCE,
    CONF_EM_TARIFF_SUPPLIER,
    EM_AI_OPTION_KEYS,
)
from custom_components.hyxi_cloud_dev.tariff import PriceSlot, PriceSource
from tests.integration.entries import cloud_entry, lookup_entity_id, serve_devices

HYBRID = {
    "device_name": "Inverter",
    "model": "HYX-H10K-HT",
    "device_type_code": "HYBRID_INVERTER",
    "metrics": {"batSoc": "50", "batCap": "10", "ppv": "300", "home_load": "400"},
}
EM_OPTIONS = {
    "enable_battery_control": True,
    CONF_EM_ENABLED: True,
    CONF_EM_INVERTER_SN: "SN_HYB",
    CONF_EM_P1_ENTITY: "sensor.p1_meter",
    CONF_EM_DRY_RUN: True,
}
HEATING = {
    CONF_EM_AI_CLIMATE_ENTITY: "climate.heat_pump",
    CONF_EM_AI_HP_POWER_ENTITY: "sensor.hp_power",
    CONF_EM_AI_HP_COP_ENTITY: "sensor.hp_cop",
    CONF_EM_AI_HP_RATED_W: 3000,
    CONF_EM_AI_PREHEAT_OFFSET: 1.5,
    CONF_EM_AI_MIN_TEMP: 16,
}
AI_TASK = {
    CONF_EM_AI_ENABLED: True,
    CONF_EM_AI_BACKEND: Backend.AI_TASK.value,
    CONF_EM_AI_TASK_ENTITY: "ai_task.claude",
    CONF_EM_AI_SOLAR_ENTITY: "sensor.solcast_today",
    CONF_EM_AI_WEATHER_ENTITY: "weather.home",
    CONF_EM_AI_OUTDOOR_ENTITY: "sensor.outdoor",
    CONF_EM_AI_LOAD_ENTITIES: ["switch.ev_charger", "switch.gone"],
    CONF_EM_AI_NOTES: "Car full by 07:00",
    **HEATING,
}
# 14:20 in Amsterdam.
NOW = datetime(2026, 12, 7, 13, 20, tzinfo=dt_util.UTC)
HOUR = datetime(2026, 12, 7, 13, 0, tzinfo=dt_util.UTC)


def _iso(hours: float) -> str:
    return (HOUR + timedelta(hours=hours)).isoformat()


def _plan(battery: str = "charge", heating: str | None = "preheat", **extra) -> dict:
    return {
        "summary": "Charge now, preheat before the evening peak.",
        "expected_cost_eur": 1.2,
        "slots": [
            {"start": _iso(0), "battery": battery, "power_w": 2000, "heating": heating},
            {"start": _iso(1), "battery": "hold", "heating": "eco"},
        ],
        "loads": [
            {
                "entity_id": "switch.ev_charger",
                "start": _iso(0),
                "end": _iso(2),
                "source": "solar",
            }
        ],
        **extra,
    }


@pytest.fixture
async def amsterdam(hass: HomeAssistant, freezer):
    """Run in Amsterdam time, frozen at NOW."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    freezer.move_to(NOW)


@pytest.fixture
def ai_task(hass: HomeAssistant):
    """An ai_task.generate_data action that answers with the queued answers
    (an exception is raised) and records the calls."""
    answers: list = []
    calls: list[ServiceCall] = []

    async def generate(call: ServiceCall):
        calls.append(call)

        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return {"conversation_id": "x", "data": answer}

    hass.services.async_register(
        "ai_task", "generate_data", generate, supports_response=SupportsResponse.ONLY
    )
    return answers, calls


@pytest.fixture
def thermostat(hass: HomeAssistant):
    """A heat pump thermostat whose set_temperature calls are recorded, and
    the house's other sensors."""
    calls: list[ServiceCall] = []

    async def set_temperature(call: ServiceCall):
        calls.append(call)
        if call.data["temperature"] == 99:
            raise HomeAssistantError("refused")

    hass.services.async_register("climate", "set_temperature", set_temperature)
    hass.states.async_set(
        "climate.heat_pump",
        "heat",
        {"temperature": 20, "current_temperature": 19.5, "hvac_action": "heating"},
    )
    hass.states.async_set("sensor.hp_power", "850")
    hass.states.async_set("sensor.hp_cop", "3.4")
    hass.states.async_set("sensor.outdoor", "4.5")
    hass.states.async_set("switch.ev_charger", "off", {"friendly_name": "EV"})
    hass.states.async_set(
        "sensor.solcast_today",
        "12.5",
        {"detailedHourly": [{"period_start": _iso(0), "pv_estimate": 1.2}]},
    )
    return calls


@pytest.fixture
def weather(hass: HomeAssistant):
    """A weather.get_forecasts action with an hourly forecast."""

    async def forecasts(call: ServiceCall):
        return {
            "weather.home": {"forecast": [{"datetime": _iso(1), "temperature": 3.0}]}
        }

    hass.services.async_register(
        "weather", "get_forecasts", forecasts, supports_response=SupportsResponse.ONLY
    )


async def _setup(hass: HomeAssistant, client, options: dict):
    entry = cloud_entry(hass)
    hass.config_entries.async_update_entry(entry, options={**EM_OPTIONS, **options})
    serve_devices(client, {"SN_HYB": HYBRID})
    with patch(
        "custom_components.hyxi_cloud_dev.const.CLOUD_BATTERY_CONTROL_SUPPORTED", True
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    return entry


def _entity(hass: HomeAssistant, entry, platform: str, key: str) -> str:
    entity_id = lookup_entity_id(hass, entry, platform, "SN_HYB", f"em_{key}")
    assert entity_id is not None
    return entity_id


def _state(hass: HomeAssistant, entry, platform: str, key: str):
    return hass.states.get(_entity(hass, entry, platform, key))


async def _turn_on(hass: HomeAssistant, entry, key: str, on: bool = True) -> None:
    await hass.services.async_call(
        "switch",
        "turn_on" if on else "turn_off",
        {"entity_id": _entity(hass, entry, "switch", key)},
        blocking=True,
    )


# ── Options flow ─────────────────────────────────────────────────────────


async def _energy_manager_page(
    hass: HomeAssistant, entry, ai: bool, large_loads: list[str] | None = None
) -> dict:
    form = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(
        form["flow_id"], {"enable_energy_manager": True}
    )
    return await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            CONF_EM_P1_ENTITY: "sensor.p1_meter",
            CONF_EM_BIG_LOAD_ENTITIES: large_loads or [],
            CONF_EM_INVERTER_SN: "SN_HYB",
            CONF_EM_DRY_RUN: True,
            CONF_EM_TARIFF_SUPPLIER: "none",
            CONF_EM_AI_ENABLED: ai,
        },
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control")
async def test_ai_task_pages_save_the_planner_settings(hass: HomeAssistant, client):
    """Turning the planner on asks for the model, the data and the heat
    pump; an AI task entity drops an earlier endpoint's settings. Loads
    already listed as large loads aren't saved again, and the heat pump's
    power sensor counts as a large load."""
    entry = await _setup(hass, client, {CONF_EM_AI_URL: "http://old", "x": 1})
    menu = await _energy_manager_page(
        hass, entry, ai=True, large_loads=["sensor.ev_power"]
    )
    assert menu["type"] == data_entry_flow.FlowResultType.MENU
    assert menu["menu_options"] == [
        "em_ai_optimizer",
        "em_ai_ai_task",
        "em_ai_openai",
        "go_back",
    ]
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "em_ai_ai_task"}
    )
    assert form["step_id"] == "em_ai_ai_task"
    form = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_EM_AI_TASK_ENTITY: "ai_task.claude"}
    )
    assert form["step_id"] == "em_ai_inputs"
    form = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            CONF_EM_AI_INTERVAL: 480,
            CONF_EM_AI_RUNS_PER_DAY: 6,
            CONF_EM_AI_HORIZON: 12,
            CONF_EM_AI_LOAD_ENTITIES: ["sensor.ev_power", "switch.ev_charger"],
            CONF_EM_AI_IMPORT_LIMIT: 5000,
        },
    )
    assert form["step_id"] == "em_ai_heating"
    result = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            CONF_EM_AI_CLIMATE_ENTITY: "climate.heat_pump",
            CONF_EM_AI_HP_POWER_ENTITY: "sensor.hp_power",
            CONF_EM_AI_PREHEAT_OFFSET: 1.0,
            CONF_EM_AI_MIN_TEMP: 17,
        },
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    options = entry.options
    assert options[CONF_EM_AI_BACKEND] == Backend.AI_TASK
    assert options[CONF_EM_AI_TASK_ENTITY] == "ai_task.claude"
    assert CONF_EM_AI_URL not in options
    assert options[CONF_EM_AI_INTERVAL] == 480
    assert options[CONF_EM_AI_RUNS_PER_DAY] == 6
    assert options[CONF_EM_AI_IMPORT_LIMIT] == 5000
    assert CONF_EM_AI_SOLAR_ENTITY not in options
    assert options[CONF_EM_AI_CLIMATE_ENTITY] == "climate.heat_pump"
    assert CONF_EM_AI_HP_RATED_W not in options
    assert options[CONF_EM_AI_LOAD_ENTITIES] == ["switch.ev_charger"]
    assert entry.runtime_data.engine._big_load_entities == (
        "sensor.ev_power",
        "sensor.hp_power",
    )
    planner = entry.runtime_data.ai_planner
    assert planner.runs_per_day == 6
    # Six runs would fit every four hours; the interval asks for eight.
    assert planner._interval == timedelta(hours=8)
    assert planner.has_heat_pump
    assert _state(hass, entry, "number", "ai_target_temperature") is not None
    assert _state(hass, entry, "switch", "ai_steer_heating") is not None


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control")
async def test_openai_page_checks_the_url_and_keeps_the_key(
    hass: HomeAssistant, client
):
    """The endpoint page refuses a URL without a scheme and an empty model,
    keeps a given key and drops the AI task entity. Without a thermostat
    there's no heating: its settings aren't kept, the heat pump's power
    sensor is, as a large load."""
    entry = await _setup(hass, client, {CONF_EM_AI_TASK_ENTITY: "ai_task.old"})
    menu = await _energy_manager_page(hass, entry, ai=True)
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "em_ai_openai"}
    )
    form = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_EM_AI_URL: "localhost:8080", CONF_EM_AI_MODEL: "m"}
    )
    assert form["errors"] == {CONF_EM_AI_URL: "invalid_url"}
    form = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_EM_AI_URL: "http://llm", CONF_EM_AI_MODEL: " "}
    )
    assert form["errors"] == {CONF_EM_AI_MODEL: "model_required"}
    form = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            CONF_EM_AI_URL: " http://192.168.1.10:8080/v1 ",
            CONF_EM_AI_MODEL: " qwen ",
            CONF_EM_AI_API_KEY: "secret",
        },
    )
    form = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_EM_AI_RUNS_PER_DAY: 4, CONF_EM_AI_HORIZON: 24}
    )
    await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            CONF_EM_AI_HP_POWER_ENTITY: "sensor.hp_power",
            CONF_EM_AI_HP_COP_ENTITY: "sensor.hp_cop",
            CONF_EM_AI_PREHEAT_OFFSET: 1.5,
            CONF_EM_AI_MIN_TEMP: 16,
        },
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.options[CONF_EM_AI_HP_POWER_ENTITY] == "sensor.hp_power"
    for key in (
        CONF_EM_AI_HP_COP_ENTITY,
        CONF_EM_AI_PREHEAT_OFFSET,
        CONF_EM_AI_MIN_TEMP,
    ):
        assert key not in entry.options
    assert entry.options[CONF_EM_AI_URL] == "http://192.168.1.10:8080/v1"
    assert entry.options[CONF_EM_AI_MODEL] == "qwen"
    assert entry.options[CONF_EM_AI_API_KEY] == "secret"
    assert CONF_EM_AI_TASK_ENTITY not in entry.options
    assert not entry.runtime_data.ai_planner.has_heat_pump

    # Again without a key: the old one goes.
    menu = await _energy_manager_page(hass, entry, ai=True)
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "em_ai_openai"}
    )
    form = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_EM_AI_URL: "https://llm.example", CONF_EM_AI_MODEL: "m"}
    )
    form = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_EM_AI_RUNS_PER_DAY: 4, CONF_EM_AI_HORIZON: 24}
    )
    await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_EM_AI_PREHEAT_OFFSET: 1.5, CONF_EM_AI_MIN_TEMP: 16}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert CONF_EM_AI_API_KEY not in entry.options


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control")
async def test_turning_the_planner_off_drops_its_settings(hass: HomeAssistant, client):
    """With the planner off, saving removes every planner setting and its
    entities aren't created."""
    entry = await _setup(hass, client, AI_TASK)
    result = await _energy_manager_page(hass, entry, ai=False)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert not set(EM_AI_OPTION_KEYS) & set(entry.options)
    assert entry.runtime_data.ai_planner is None


# ── Asking the model ─────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam", "weather")
async def test_ai_task_plan_fills_the_entities(
    hass: HomeAssistant, client, ai_task, thermostat
):
    """The AI task gets the instructions with the site's data; its plan
    shows on the plan, battery and heating sensors."""
    answers, calls = ai_task
    entry = await _setup(hass, client, AI_TASK)
    planner = entry.runtime_data.ai_planner
    assert _state(hass, entry, "sensor", "ai_plan").state == "waiting"

    answers.append(json.dumps(_plan()))
    await _press_replan(hass, entry)

    assert calls[0].data["entity_id"] == "ai_task.claude"
    instructions = calls[0].data["instructions"]
    assert "Comfort versus cost is 5/10" in instructions
    assert "Car full by 07:00" in instructions
    data = json.loads(instructions.split("Current data (JSON):\n")[1])
    assert data["battery"]["soc_pct"] == 50
    assert data["solar_forecast"] == [{"start": HOUR.isoformat(), "solar_w": 1200}]
    assert data["outdoor_temp_c"] == 4.5
    assert data["outdoor_forecast"] == [{"start": _iso(1), "temp_c": 3.0}]
    assert data["heating"]["indoor_temp_c"] == 19.5
    assert data["heating"]["target_temp_c"] == 20
    assert data["heating"]["comfort_floor_c"] == 18.0
    assert data["heating"]["max_heating_price_eur_kwh"] is None
    assert data["heating"]["heat_pump_cop"] == 3.4
    # The heat pump's power sensor counts as a large load, ahead of the
    # planner's other loads.
    assert [load["entity_id"] for load in data["loads"]] == [
        "sensor.hp_power",
        "switch.ev_charger",
        "switch.gone",
    ]
    assert data["loads"][1]["name"] == "EV"
    assert data["loads"][2] == {
        "entity_id": "switch.gone",
        "name": "switch.gone",
        "state": None,
        "unit": None,
    }
    assert "prices_eur_kwh" not in data

    plan = _state(hass, entry, "sensor", "ai_plan")
    assert plan.state == "ok"
    assert plan.attributes["backend"] == "ai_task"
    assert plan.attributes["slots"][0]["battery"] == "charge"
    assert plan.attributes["loads"][0]["entity_id"] == "switch.ev_charger"
    battery = _state(hass, entry, "sensor", "ai_battery_action")
    assert battery.state == "charge"
    assert battery.attributes == battery.attributes | {"power_w": 2000, "note": ""}
    assert _state(hass, entry, "sensor", "ai_heating_action").state == "preheat"
    assert planner.heating_action() is HeatingAction.PREHEAT

    # A refused answer keeps the last good plan.
    answers.append("I can't plan that.")
    await planner.async_run()
    assert _state(hass, entry, "sensor", "ai_plan").state == "invalid"
    assert planner.error == "no JSON object in the answer"
    assert planner.current_slot() is not None

    # So does a failing model.
    answers.append(HomeAssistantError("no model"))
    await planner.async_run()
    plan = _state(hass, entry, "sensor", "ai_plan")
    assert plan.state == "failed"
    assert plan.attributes["error"] == "HomeAssistantError: no model"


async def _press_replan(hass: HomeAssistant, entry) -> None:
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": _entity(hass, entry, "button", "ai_replan")},
        blocking=True,
    )
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_without_heat_pump_or_entities_the_request_is_short(
    hass: HomeAssistant, client, ai_task, aioclient_mock: AiohttpClientMocker
):
    """Without the optional entities, a heat pump or an AI task entity the
    request holds the battery and prices only; the default AI task is used."""
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    answers, calls = ai_task
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_AI_ENABLED: True,
            CONF_EM_AI_SOLAR_ENTITY: "sensor.missing",
            CONF_EM_TARIFF_SUPPLIER: "other",
            CONF_EM_TARIFF_SOURCE: PriceSource.DAY_AHEAD.value,
        },
    )
    planner = entry.runtime_data.ai_planner
    planner._tariff.import_slots = [PriceSlot(HOUR, HOUR + timedelta(hours=1), 0.3)]
    answers.append({"slots": [{"start": _iso(0), "battery": "hold"}]})
    await planner.async_run()
    assert "entity_id" not in calls[0].data
    data = json.loads(calls[0].data["instructions"].split("JSON):\n")[1])
    # In local time, like the request's "now".
    assert data["prices_eur_kwh"] == [
        {"start": dt_util.as_local(HOUR).isoformat(), "import": 0.3, "export": None}
    ]
    # The battery's losses and wear go with the prices.
    assert data["battery"]["round_trip_efficiency"] == 0.85
    assert data["battery"]["wear_cost_eur_kwh"] == 0.03
    assert not {"solar_forecast", "heating", "loads", "outdoor_temp_c"} & set(data)
    assert planner.status == "ok"
    assert planner.plan_attributes()["price_hours"] == 1
    assert (
        lookup_entity_id(hass, entry, "sensor", "SN_HYB", "em_ai_heating_action")
        is None
    )
    assert (
        lookup_entity_id(hass, entry, "switch", "SN_HYB", "em_ai_steer_heating") is None
    )
    # Without a heat pump there's no heating to steer.
    await planner.async_apply_heating(NOW)


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_weather_without_a_forecast_action(hass: HomeAssistant, client, ai_task):
    """A weather entity whose forecast can't be read gives no forecast."""
    answers, calls = ai_task
    entry = await _setup(
        hass,
        client,
        {CONF_EM_AI_ENABLED: True, CONF_EM_AI_WEATHER_ENTITY: "weather.home"},
    )
    answers.append({"slots": [{"start": _iso(0), "battery": "hold"}]})
    await entry.runtime_data.ai_planner.async_run()
    data = json.loads(calls[0].data["instructions"].split("JSON):\n")[1])
    assert data["outdoor_forecast"] == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_weather_answer_without_the_entity(hass: HomeAssistant, client, ai_task):
    """A forecast response without the entity's forecast gives none."""

    async def forecasts(call: ServiceCall):
        return {"weather.other": {"forecast": []}}

    hass.services.async_register(
        "weather", "get_forecasts", forecasts, supports_response=SupportsResponse.ONLY
    )
    answers, calls = ai_task
    entry = await _setup(
        hass,
        client,
        {CONF_EM_AI_ENABLED: True, CONF_EM_AI_WEATHER_ENTITY: "weather.home"},
    )
    answers.append({"slots": [{"start": _iso(0), "battery": "hold"}]})
    await entry.runtime_data.ai_planner.async_run()
    data = json.loads(calls[0].data["instructions"].split("JSON):\n")[1])
    assert data["outdoor_forecast"] == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_openai_endpoint_retries_without_response_format(
    hass: HomeAssistant, client, aioclient_mock: AiohttpClientMocker
):
    """The endpoint gets the model, messages and key; a server that refuses
    response_format is asked again without it."""
    url = "http://llm.local:8080/v1/chat/completions"

    async def answer(method, request_url, data):
        if "response_format" in data:
            return AiohttpClientMockResponse(
                method, request_url, status=HTTPStatus.BAD_REQUEST
            )
        content = "```json\n" + json.dumps(_plan(heating=None)) + "\n```"
        return AiohttpClientMockResponse(
            method,
            request_url,
            json={"choices": [{"message": {"content": content}}]},
        )

    aioclient_mock.post(url, side_effect=answer)
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_AI_ENABLED: True,
            CONF_EM_AI_BACKEND: Backend.OPENAI.value,
            CONF_EM_AI_URL: "http://llm.local:8080/v1/",
            CONF_EM_AI_MODEL: "qwen",
            CONF_EM_AI_API_KEY: "secret",
        },
    )
    planner = entry.runtime_data.ai_planner
    await planner.async_run()
    assert planner.status == "ok"
    (_, _, first, headers), (_, _, second, _) = aioclient_mock.mock_calls
    assert first["model"] == "qwen"
    assert first["messages"][0]["role"] == "system"
    assert headers == {"Authorization": "Bearer secret"}
    assert "response_format" not in second


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_openai_endpoint_without_key_and_server_error(
    hass: HomeAssistant, client, aioclient_mock: AiohttpClientMocker, caplog
):
    """Without a key no Authorization header is sent; a server error fails
    the run without logging the address or key."""
    url = "http://llm.local/v1/chat/completions"
    aioclient_mock.post(
        url, json={"choices": [{"message": {"content": json.dumps(_plan())}}]}
    )
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_AI_ENABLED: True,
            CONF_EM_AI_BACKEND: Backend.OPENAI.value,
            CONF_EM_AI_URL: url,
            CONF_EM_AI_MODEL: "m",
        },
    )
    planner = entry.runtime_data.ai_planner
    await planner.async_run()
    assert planner.status == "ok"
    assert aioclient_mock.mock_calls[0][3] == {}

    aioclient_mock.clear_requests()
    aioclient_mock.post(url, status=HTTPStatus.INTERNAL_SERVER_ERROR)
    await planner.async_run()
    assert planner.status == "failed"
    assert planner.error == "HTTP 500"
    assert "llm.local" not in caplog.text

    aioclient_mock.clear_requests()
    aioclient_mock.post(url, exc=aiohttp.ClientConnectionError("llm.local:80"))
    await planner.async_run()
    assert planner.error == "cannot connect to the AI endpoint"
    assert "llm.local" not in caplog.text

    # An answer without choices.
    aioclient_mock.clear_requests()
    aioclient_mock.post(url, json={"error": "model not loaded"})
    await planner.async_run()
    assert planner.error == "unexpected answer format (KeyError 'choices')"


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_a_run_says_what_went_wrong(
    hass: HomeAssistant, client, ai_task, aioclient_mock: AiohttpClientMocker, caplog
):
    """A run without prices warns and still plans; a slow model, an error
    without a message and an unexpected error each fail the run with a
    readable error, and the status never stays at running."""
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    answers, _ = ai_task
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_AI_ENABLED: True,
            CONF_EM_TARIFF_SUPPLIER: "other",
            CONF_EM_TARIFF_SOURCE: PriceSource.DAY_AHEAD.value,
        },
    )
    planner = entry.runtime_data.ai_planner
    planner._tariff.import_slots = []
    caplog.set_level("DEBUG", logger="custom_components.hyxi_cloud_dev.ai_planner")
    answers.append({"slots": [{"start": _iso(0), "battery": "hold"}]})
    await planner.async_run()
    assert planner.status == "ok"
    assert planner.price_hours == 0
    assert "no electricity prices" in caplog.text
    assert "new AI plan, 1 slot(s)" in caplog.text

    answers.append(HomeAssistantError())
    await planner.async_run()
    assert planner.error == "HomeAssistantError"

    with patch.object(planner, "_async_ask", side_effect=TimeoutError):
        await planner.async_run()
    assert planner.error == f"no answer within {ai_planner.REQUEST_TIMEOUT_S} s"

    with patch.object(planner, "_async_snapshot", side_effect=AttributeError("x")):
        await planner.async_run()
    assert planner.status == "failed"
    assert planner.error == "AttributeError"
    assert not planner._running
    # The plan from before is kept.
    assert planner.current_slot() is not None


# ── Running on its own ───────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_the_tick_plans_renews_retries_and_drops_an_old_plan(
    hass: HomeAssistant, client, ai_task, freezer
):
    """The planner waits a minute after starting, then plans; it asks again
    after its interval (6 hours by default) or when the plan runs out, waits
    after a failure, and drops a plan that has ended."""
    answers, calls = ai_task
    entry = await _setup(hass, client, {CONF_EM_AI_ENABLED: True})
    planner = entry.runtime_data.ai_planner
    now = dt_util.utcnow()
    assert not planner._run_due(now)

    later = now + timedelta(minutes=2)
    answers.append(_plan(heating=None))
    planner._tick(later)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert planner.status == "ok"
    assert len(calls) == 1

    # A request while one runs is ignored.
    planner._running = True
    planner.request_run()
    planner._running = False
    assert len(calls) == 1

    # The plan ends in under two hours: renew, but not sooner than
    # RETRY_AFTER after the last run.
    assert not planner._run_due(planner.last_run + timedelta(minutes=5))
    assert planner._run_due(planner.last_run + ai_planner.RETRY_AFTER)
    # A plan far ahead waits for the interval.
    planner.plan = Plan(
        created=NOW,
        slots=(PlanSlot(HOUR, HOUR + timedelta(hours=12), BatteryAction.HOLD),),
    )
    assert not planner._run_due(planner.last_run + timedelta(hours=5))
    assert planner._run_due(planner.last_run + timedelta(hours=6))

    # After a failure it waits before asking again.
    planner.status = ai_planner.STATUS_FAILED
    assert not planner._run_due(planner.last_run + timedelta(minutes=5))
    assert planner._run_due(planner.last_run + ai_planner.RETRY_AFTER)

    # A new slot updates the sensors; an ended plan is dropped.
    planner._running = True
    planner._tick(NOW)
    assert planner._slot_start == HOUR
    planner._tick(HOUR + timedelta(hours=13))
    assert planner.plan is None
    assert planner.current_slot() is None
    planner._running = False
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_runs_per_day_caps_automatic_runs_but_not_replan_now(
    hass: HomeAssistant, client, ai_task, freezer
):
    """Scheduled runs, renewals and retries together stay within the runs
    per day in any 24 hours; Replan now still asks and isn't counted. An
    interval too short for the runs per day is stretched to spread them over
    the day."""
    answers, calls = ai_task
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_AI_ENABLED: True,
            CONF_EM_AI_INTERVAL: 60,
            CONF_EM_AI_RUNS_PER_DAY: 2,
        },
    )
    planner = entry.runtime_data.ai_planner
    assert planner._interval == timedelta(hours=12)

    async def tick(minutes: float) -> None:
        freezer.move_to(NOW + timedelta(minutes=minutes))
        planner._tick(dt_util.utcnow())
        await hass.async_block_till_done(wait_background_tasks=True)

    answers.append(_plan(heating=None))
    await tick(2)
    # The plan ends within two hours: renew, which fails.
    answers.append(HomeAssistantError("busy"))
    await tick(20)
    assert planner.status == "failed"
    assert len(calls) == 2
    # The retry would be due, but both runs of the day are used.
    await tick(40)
    assert len(calls) == 2
    plan = _state(hass, entry, "sensor", "ai_plan")
    assert plan.attributes["runs_per_day"] == 2
    assert plan.attributes["runs_last_24h"] == 2

    answers.append(_plan(heating=None))
    await _press_replan(hass, entry)
    assert len(calls) == 3
    assert planner.status == "ok"
    assert planner.runs_in_window(dt_util.utcnow()) == 2

    # Once the first run is a day old, the planner may ask again.
    answers.append(_plan(heating=None))
    await tick(24 * 60 + 3)
    assert len(calls) == 4
    assert planner.runs_in_window(dt_util.utcnow()) == 2


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_runs_and_plan_are_kept_across_a_reload(
    hass: HomeAssistant, client, ai_task, freezer, hass_storage
):
    """A reload, such as after saving the options, keeps the runs and the
    plan instead of asking again; a saved plan that no longer checks out is
    dropped, and removing the entry deletes what was saved."""
    answers, calls = ai_task
    entry = await _setup(hass, client, {CONF_EM_AI_ENABLED: True})
    planner = entry.runtime_data.ai_planner
    answers.append(
        _plan(
            heating=None,
            slots=[
                {"start": _iso(0), "battery": "hold"},
                {"start": _iso(10), "battery": "hold"},
            ],
        )
    )
    freezer.move_to(NOW + timedelta(minutes=2))
    planner._tick(dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)
    assert planner.status == "ok"
    key = ai_planner.run_store_key(entry.entry_id)
    assert hass_storage[key]["data"]["runs"] == [dt_util.utcnow().isoformat()]

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    reloaded = entry.runtime_data.ai_planner
    assert reloaded is not planner
    assert reloaded.status == "ok"
    assert reloaded.plan is not None
    assert reloaded.plan.created == planner.plan.created
    assert reloaded.plan.end == HOUR + timedelta(hours=11)
    assert reloaded.last_run == planner.last_run
    assert reloaded.runs_in_window(dt_util.utcnow()) == 1
    assert not reloaded._run_due(dt_util.utcnow() + timedelta(minutes=2))
    assert len(calls) == 1

    # A saved plan that no longer checks out is dropped; the runs stay.
    hass_storage[key]["data"]["answer"] = {"slots": []}
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    reloaded = entry.runtime_data.ai_planner
    assert reloaded.plan is None
    assert reloaded.status == "waiting"
    assert reloaded.runs_in_window(dt_util.utcnow()) == 1

    # Unreadable runs are skipped.
    hass_storage[key]["data"] = {"runs": ["soon"]}
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    reloaded = entry.runtime_data.ai_planner
    assert reloaded.last_run is None
    assert reloaded.plan is None

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert key not in hass_storage


# ── The engine and the thermostat follow the plan ────────────────────────


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_the_engine_follows_the_plan_only_when_asked(
    hass: HomeAssistant, client, ai_task
):
    """With Follow AI plan off the rules decide; on, the plan's slot does,
    within the limits; without a plan for now the rules decide again."""
    answers, _ = ai_task
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_AI_ENABLED: True,
            CONF_EM_AI_IMPORT_LIMIT: 3000,
            CONF_EM_TARIFF_EXPORT: True,
        },
    )
    engine = entry.runtime_data.engine
    planner = entry.runtime_data.ai_planner
    answers.append(_plan(heating=None))
    await planner.async_run()

    await engine._make_decision()
    assert not engine.decision.startswith("ai_plan")

    await _turn_on(hass, entry, "ai_follow_plan")
    await hass.services.async_call(
        "switch",
        "turn_on",
        {"entity_id": _entity_on_inverter(hass, entry, "em_grid_charge_allowed")},
        blocking=True,
    )
    engine._last_mode_switch = -999999.0
    await engine._make_decision()
    assert engine.decision == "ai_plan_grid_charge"
    assert engine.current_mode == "charge"
    # Same mode again: the power is adjusted instead.
    await engine._make_decision()
    assert engine.current_mode == "charge"

    planner.plan = None
    engine._last_mode_switch = -999999.0
    await engine._make_decision()
    assert not engine.decision.startswith("ai_plan")


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_the_engine_holds_the_battery_for_the_plan(
    hass: HomeAssistant, client, ai_task
):
    """A hold slot idles the battery, without a power."""
    answers, _ = ai_task
    entry = await _setup(hass, client, {CONF_EM_AI_ENABLED: True})
    answers.append(_plan(battery="hold", heating=None))
    await entry.runtime_data.ai_planner.async_run()
    await _turn_on(hass, entry, "ai_follow_plan")
    engine = entry.runtime_data.engine
    await engine._make_decision()
    assert engine.decision == "ai_plan_hold"
    assert engine.current_mode == "idle"
    await engine._make_decision()
    assert engine.current_mode == "idle"


def _entity_on_inverter(hass: HomeAssistant, entry, key: str) -> str:
    entity_id = lookup_entity_id(hass, entry, "switch", "SN_HYB", key)
    assert entity_id is not None
    return entity_id


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_steering_heating_sets_and_returns_the_thermostat(
    hass: HomeAssistant, client, ai_task, thermostat
):
    """While Steer heating is on the thermostat gets the plan's setpoint
    from the Energy Manager's own target, once per change; turned off, it
    gets that target back once. A refused setpoint is tried again."""
    answers, _ = ai_task
    entry = await _setup(hass, client, AI_TASK | {CONF_EM_AI_WEATHER_ENTITY: ""})
    planner = entry.runtime_data.ai_planner
    answers.append(_plan())
    await planner.async_run()

    # Off and never steered: nothing to give back.
    await planner.async_apply_heating(NOW)
    assert thermostat == []

    await _turn_on(hass, entry, "ai_steer_heating")
    assert planner.target_temperature() == 20.5
    await planner.async_apply_heating(NOW)
    assert thermostat[-1].data == {
        "entity_id": "climate.heat_pump",
        "temperature": 22.0,
    }
    await planner.async_apply_heating(NOW)
    assert len(thermostat) == 1

    # No plan for this time: back to the target.
    await planner.async_apply_heating(NOW + timedelta(hours=30))
    assert thermostat[-1].data["temperature"] == 20.5

    # A refused setpoint isn't remembered.
    with patch.object(ai_planner.ai_plan, "heating_setpoint", return_value=99):
        await planner.async_apply_heating(NOW)
        await planner.async_apply_heating(NOW)
    assert [c.data["temperature"] for c in thermostat[-2:]] == [99, 99]

    await _turn_on(hass, entry, "ai_steer_heating", on=False)
    await planner.async_apply_heating(NOW)
    assert thermostat[-1].data["temperature"] == 20.5
    count = len(thermostat)
    await planner.async_apply_heating(NOW)
    assert len(thermostat) == count

    # Given back while the thermostat already shows the target: no call.
    await _turn_on(hass, entry, "ai_steer_heating")
    await planner.async_apply_heating(NOW)
    hass.states.async_set("climate.heat_pump", "heat", {"temperature": 20.5})
    await _turn_on(hass, entry, "ai_steer_heating", on=False)
    count = len(thermostat)
    await planner.async_apply_heating(NOW)
    assert len(thermostat) == count


async def _set_comfort(hass: HomeAssistant, entry, value: float) -> None:
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": _entity(hass, entry, "number", "ai_comfort"), "value": value},
        blocking=True,
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_comfort_weighs_the_price_against_warmth(
    hass: HomeAssistant, client, ai_task, thermostat, aioclient_mock
):
    """In an expensive hour the thermostat only keeps the comfort floor,
    however much the plan wants to preheat; a lower slider setting (comfort
    first) heats in more hours, and free energy (negative price or solar
    surplus) is always worth heating with."""
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    answers, calls = ai_task
    entry = await _setup(
        hass,
        client,
        AI_TASK
        | {
            CONF_EM_AI_WEATHER_ENTITY: "",
            CONF_EM_AI_MIN_TEMP: 16.5,
            CONF_EM_TARIFF_SUPPLIER: "other",
            CONF_EM_TARIFF_SOURCE: PriceSource.DAY_AHEAD.value,
        },
    )
    planner = entry.runtime_data.ai_planner
    tariff = entry.runtime_data.tariff
    # Now is the dearest of four hours.
    prices = [0.40, 0.10, 0.20, 0.30]
    tariff.import_slots = [
        PriceSlot(HOUR + timedelta(hours=i), HOUR + timedelta(hours=i + 1), price)
        for i, price in enumerate(prices)
    ]
    answers.append(_plan())
    await planner.async_run()
    heating = json.loads(calls[0].data["instructions"].split("JSON):\n")[1])["heating"]
    # Comfort 5: the cheapest two hours, and down to halfway to the minimum.
    assert heating["max_heating_price_eur_kwh"] == 0.2
    assert heating["comfort_floor_c"] == 18.2
    await _turn_on(hass, entry, "ai_steer_heating")

    await planner.async_apply_heating(NOW)
    assert thermostat[-1].data["temperature"] == 18.5
    sensor = _state(hass, entry, "sensor", "ai_heating_action")
    assert sensor.attributes["worth_heating"] is False
    assert sensor.attributes["setpoint"] == 18.5

    # Slider 0, comfort first: every hour is worth heating in.
    await _set_comfort(hass, entry, 0)
    await planner.async_apply_heating(NOW)
    assert thermostat[-1].data["temperature"] == 22.0

    # Slider 10, cost first: only free energy, otherwise the minimum.
    await _set_comfort(hass, entry, 10)
    await planner.async_apply_heating(NOW)
    assert thermostat[-1].data["temperature"] == 16.5
    with patch.object(
        entry.runtime_data.engine,
        "live_power",
        return_value={"solar_w": 4000, "home_load_w": 1500, "grid_w": -2500},
    ):
        await planner.async_apply_heating(NOW)
    assert thermostat[-1].data["temperature"] == 22.0
    tariff.import_slots[0] = PriceSlot(HOUR, HOUR + timedelta(hours=1), -0.01)
    await planner.async_apply_heating(NOW + timedelta(minutes=1))
    assert planner.worth_heating_now is True

    # A thermostat without a target gives no floor.
    await _turn_on(hass, entry, "ai_steer_heating", on=False)
    hass.states.async_set("climate.heat_pump", "heat", {})
    assert planner._heating_inputs(NOW)["comfort_floor_c"] is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_unloading_stops_the_planner(hass: HomeAssistant, client):
    """Unloading the entry stops the planner's tick."""
    entry = await _setup(hass, client, {CONF_EM_AI_ENABLED: True})
    planner = entry.runtime_data.ai_planner
    assert planner._unsub is not None
    # The plan and battery action sensors follow it.
    assert len(planner._callbacks) == 2
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert planner._unsub is None
    planner.stop()
    planner.unregister_update_callback(lambda: None)


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_without_a_forecast_sensor_the_energy_dashboard_forecast_is_used(
    hass: HomeAssistant, client, ai_task
):
    """Without a solar forecast sensor, the plan gets the Energy dashboard's
    solar forecast; the Energy Manager's large loads are planned too."""
    answers, calls = ai_task
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_AI_ENABLED: True,
            CONF_EM_BIG_LOAD_ENTITIES: ["sensor.ev_power"],
            CONF_EM_AI_LOAD_ENTITIES: ["sensor.ev_power", "switch.dryer"],
        },
    )
    planner = entry.runtime_data.ai_planner
    answers.append({"slots": [{"start": _iso(0), "battery": "hold"}]})
    with patch(
        "custom_components.hyxi_cloud_dev.energy_dashboard.async_solar_forecast",
        return_value={HOUR.isoformat(): 900.0, _iso(1): 400.0},
    ):
        await planner.async_run()
    data = json.loads(calls[0].data["instructions"].split("JSON):\n")[1])
    assert data["solar_forecast"] == [
        {"start": HOUR.isoformat(), "solar_w": 900},
        {"start": _iso(1), "solar_w": 400},
    ]
    assert [load["entity_id"] for load in data["loads"]] == [
        "sensor.ev_power",
        "switch.dryer",
    ]


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control")
async def test_the_planner_pages_go_back(hass: HomeAssistant, client):
    """The model menu and the planner's pages go back to the page before;
    the endpoint page goes back with its fields left empty."""
    entry = await _setup(hass, client, {})
    configure = hass.config_entries.options.async_configure

    menu = await _energy_manager_page(hass, entry, ai=True)
    form = await configure(menu["flow_id"], {"next_step_id": "go_back"})
    assert form["step_id"] == "energy_manager"
    menu = await configure(
        form["flow_id"],
        {
            CONF_EM_P1_ENTITY: "sensor.p1_meter",
            CONF_EM_INVERTER_SN: "SN_HYB",
            CONF_EM_TARIFF_SUPPLIER: "none",
            CONF_EM_AI_ENABLED: True,
        },
    )
    form = await configure(menu["flow_id"], {"next_step_id": "em_ai_openai"})
    menu = await configure(form["flow_id"], {"go_back": True})
    assert menu["step_id"] == "em_ai_backend"
    form = await configure(menu["flow_id"], {"next_step_id": "em_ai_ai_task"})
    menu = await configure(form["flow_id"], {"go_back": True})
    assert menu["step_id"] == "em_ai_backend"

    form = await configure(menu["flow_id"], {"next_step_id": "em_ai_ai_task"})
    inputs = await configure(form["flow_id"], {})
    assert inputs["step_id"] == "em_ai_inputs"
    form = await configure(
        inputs["flow_id"],
        {CONF_EM_AI_RUNS_PER_DAY: 4, CONF_EM_AI_HORIZON: 24, "go_back": True},
    )
    assert form["step_id"] == "em_ai_ai_task"
    inputs = await configure(form["flow_id"], {})
    heating = await configure(
        inputs["flow_id"], {CONF_EM_AI_RUNS_PER_DAY: 4, CONF_EM_AI_HORIZON: 24}
    )
    inputs = await configure(
        heating["flow_id"],
        {CONF_EM_AI_PREHEAT_OFFSET: 1.5, CONF_EM_AI_MIN_TEMP: 16, "go_back": True},
    )
    assert inputs["step_id"] == "em_ai_inputs"
