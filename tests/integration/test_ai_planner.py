"""Integration tests for the Energy Manager's planner with an AI helper: its
options pages, the helper's summary of the built-in plan through an AI Task
or an OpenAI-compatible endpoint, wishes turned into settings, the engine
and the thermostat following the plan, and the planner's inputs."""

from datetime import datetime, timedelta
from http import HTTPStatus
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant import data_entry_flow
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.hyxi_cloud_dev import ai_planner, tariff_manager, wishes
from custom_components.hyxi_cloud_dev.ai_plan import (
    Backend,
    BatteryAction,
    HeatingAction,
    Plan,
    PlanSlot,
    max_heating_price,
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
    CONF_EM_AI_PREHEAT_OFFSET,
    CONF_EM_AI_RUNS_PER_DAY,
    CONF_EM_AI_SOLAR_ENTITY,
    CONF_EM_AI_TASK_ENTITY,
    CONF_EM_AI_URL,
    CONF_EM_BIG_LOAD_ENTITIES,
    CONF_EM_DRY_RUN,
    CONF_EM_ENABLED,
    CONF_EM_INVERTER_SN,
    CONF_EM_P1_ENTITY,
    CONF_EM_TARIFF_EXPORT,
    CONF_EM_TARIFF_GRID_CHARGE,
    CONF_EM_TARIFF_SOURCE,
    CONF_EM_TARIFF_SUPPLIER,
    DOMAIN,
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
PRICES = {
    CONF_EM_TARIFF_SUPPLIER: "other",
    CONF_EM_TARIFF_SOURCE: PriceSource.DAY_AHEAD.value,
    CONF_EM_TARIFF_GRID_CHARGE: True,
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
    CONF_EM_AI_NOTES: "Car full by 07:00",
}
# 14:20 in Amsterdam.
NOW = datetime(2026, 12, 7, 13, 20, tzinfo=dt_util.UTC)
HOUR = datetime(2026, 12, 7, 13, 0, tzinfo=dt_util.UTC)
# Import prices from 14:00 local: dear evening, cheap night.
IMPORTS = (
    *(0.30, 0.32, 0.38, 0.42, 0.40, 0.35, 0.30, 0.26, 0.22, 0.20, 0.18, 0.17),
    *(0.18, 0.21, 0.26, 0.30, 0.31, 0.29, 0.27, 0.26, 0.27, 0.29, 0.31, 0.33),
)
SUMMARY = "**Tonight** the battery charges cheaply.<think>hmm</think>"


def _local(hours: float) -> str:
    """A local time hours after NOW, as the AI helper writes it."""
    return dt_util.as_local(NOW + timedelta(hours=hours)).isoformat()


@pytest.fixture
async def amsterdam(hass: HomeAssistant, freezer, aioclient_mock):
    """Run in Amsterdam time, frozen at NOW, with the price source offline."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    freezer.move_to(NOW)
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)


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
    the heat pump's sensors."""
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
    return calls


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


def _prices(entry, imports=IMPORTS) -> None:
    tariff = entry.runtime_data.tariff
    tariff.import_slots = [
        PriceSlot(HOUR + timedelta(hours=i), HOUR + timedelta(hours=i + 1), price)
        for i, price in enumerate(imports)
    ]
    tariff.export_slots = [
        PriceSlot(slot.start, slot.end, slot.price - 0.15)
        for slot in tariff.import_slots
    ]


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


async def _set_number(hass: HomeAssistant, entry, key: str, value: float) -> None:
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": _entity(hass, entry, "number", key), "value": value},
        blocking=True,
    )


def _number(hass: HomeAssistant, entry, key: str) -> float:
    return float(_state(hass, entry, "number", key).state)


async def _press_replan(hass: HomeAssistant, entry) -> None:
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": _entity(hass, entry, "button", "ai_replan")},
        blocking=True,
    )
    await hass.async_block_till_done(wait_background_tasks=True)


async def _wish(hass: HomeAssistant, text: str, **data) -> dict:
    response = await hass.services.async_call(
        DOMAIN,
        "energy_wish",
        {"text": text, **data},
        blocking=True,
        return_response=True,
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    return response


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


# ── The AI helper's summary ──────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_the_ai_helper_summarizes_the_built_in_plan(
    hass: HomeAssistant, client, ai_task
):
    """Replan now plans with the built-in planner, explains every hour and
    has the AI task write a plain-text summary from the plan's facts; a
    failing helper keeps the last summary and says what went wrong."""
    answers, calls = ai_task
    entry = await _setup(hass, client, PRICES | AI_TASK)
    planner = entry.runtime_data.ai_planner
    assert planner.has_helper
    sensor = _state(hass, entry, "sensor", "ai_plan")
    assert sensor.state == "waiting"
    assert sensor.attributes["explanation"]["overview"] is None
    assert sensor.attributes["explanation"]["wishes"] is True
    _prices(entry)

    answers.append(SUMMARY)
    await _press_replan(hass, entry)
    assert planner.status == ai_planner.STATUS_OK, planner.error
    assert calls[0].data["entity_id"] == "ai_task.claude"
    assert calls[0].data["task_name"] == ai_planner.SUMMARY_TASK_NAME
    instructions = calls[0].data["instructions"]
    assert "Car full by 07:00" in instructions
    assert "plain text" in instructions

    sensor = _state(hass, entry, "sensor", "ai_plan")
    explanation = sensor.attributes["explanation"]
    assert explanation["ai_summary"] == "Tonight the battery charges cheaply."
    assert explanation["ai_summary_at"] == NOW.isoformat()
    assert explanation["ai_error"] is None
    assert explanation["overview"]["cheapest_price"] == 0.17
    joint = sensor.attributes["joint"]
    assert joint["summary"] == "Tonight the battery charges cheaply."
    assert joint["overview"] == explanation["overview"]
    assert all("reasons" in hour for hour in joint["hours"])
    assert any(hour["reasons"] for hour in joint["hours"])
    # The plan's own summary and notes are the built-in explanation.
    assert sensor.attributes["summary"]
    assert any(slot["note"] for slot in sensor.attributes["slots"])
    # Replan now isn't counted in the runs per day.
    assert planner.runs_in_window(NOW) == 0

    # Without an explanation the hours have no reasons.
    explanation_before = planner.explanation
    planner.explanation = None
    assert all(hour["reasons"] == [] for hour in planner.joint_attributes()["hours"])
    assert planner.joint_attributes()["overview"] is None
    planner.explanation = explanation_before

    # A failing helper keeps the last summary.
    answers.append(HomeAssistantError("busy"))
    await planner.async_run()
    assert planner.status == ai_planner.STATUS_OK
    assert planner.summary == "Tonight the battery charges cheaply."
    assert planner.summary_error == "HomeAssistantError: busy"
    assert (
        _state(hass, entry, "sensor", "ai_plan").attributes["explanation"]["ai_error"]
        == "HomeAssistantError: busy"
    )
    answers.append("<think>only thinking</think> ")
    await planner.async_run()
    assert planner.summary_error == "the AI helper's summary is empty"
    with patch.object(planner, "_async_ask", side_effect=TimeoutError):
        await planner.async_run()
    assert planner.summary_error == f"no answer within {ai_planner.REQUEST_TIMEOUT_S} s"
    with patch.object(planner, "_async_ask", side_effect=AttributeError("x")):
        await planner.async_run()
    assert planner.summary_error == "AttributeError"
    assert planner.summary == "Tonight the battery charges cheaply."

    # A summary while one is written, or without a plan, isn't asked for.
    count = len(calls)
    planner._summarizing = True
    await planner.async_summarize()
    planner._summarizing = False
    joint_before = planner.joint
    planner.joint = None
    await planner.async_summarize()
    planner.joint = joint_before
    assert len(calls) == count


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_a_run_says_what_went_wrong(hass: HomeAssistant, client, ai_task):
    """A planning error fails the run with a readable error and keeps the
    plan from before; the status never stays at running."""
    answers, _ = ai_task
    entry = await _setup(hass, client, PRICES | AI_TASK)
    planner = entry.runtime_data.ai_planner
    _prices(entry)
    answers.append("Fine.")
    await planner.async_run()
    plan = planner.plan

    for error, text in (
        (ValueError("bad"), "ValueError"),
        (AttributeError("x"), "AttributeError"),
    ):
        answers.append("Still fine.")
        with patch.object(planner, "_async_joint_inputs", side_effect=error):
            await planner.async_run()
        assert planner.status == ai_planner.STATUS_FAILED
        assert planner.error == text
        assert not planner._running
        assert planner.plan is plan


# ── Running on its own ───────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_the_tick_plans_and_drops_an_old_plan(
    hass: HomeAssistant, client, ai_task
):
    """The planner waits a minute after starting, then plans every quarter
    of an hour; a request while it plans is ignored, a new slot updates the
    sensors and an ended plan is dropped."""
    answers, calls = ai_task
    entry = await _setup(hass, client, PRICES | AI_TASK)
    planner = entry.runtime_data.ai_planner
    _prices(entry)
    now = dt_util.utcnow()
    assert not planner._run_due(now)

    answers.append("Fine.")
    planner._tick(now + timedelta(minutes=2))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert planner.status == ai_planner.STATUS_OK
    assert len(calls) == 1
    assert planner.runs_in_window(NOW) == 1

    planner._running = True
    planner.request_run()
    planner._running = False
    assert len(calls) == 1

    planner.plan = Plan(
        created=NOW,
        slots=(PlanSlot(HOUR, HOUR + timedelta(hours=12), BatteryAction.HOLD),),
    )
    planner._running = True
    planner._tick(NOW)
    assert planner._slot_start == HOUR
    planner._tick(HOUR + timedelta(hours=13))
    assert planner.plan is None
    assert planner.current_slot() is None
    assert planner.explanation_attributes()["overview"] is None
    planner._running = False
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_summaries_stay_within_the_runs_per_day(
    hass: HomeAssistant, client, ai_task, freezer
):
    """The plan is made every quarter of an hour, but the AI helper only
    summarizes it after the user's interval, waits after a failure and
    stays within the runs per day in any 24 hours; Replan now still asks
    and isn't counted. An interval too short for the runs per day is
    stretched to spread them over the day."""
    answers, calls = ai_task
    entry = await _setup(
        hass,
        client,
        PRICES | AI_TASK | {CONF_EM_AI_INTERVAL: 60, CONF_EM_AI_RUNS_PER_DAY: 2},
    )
    planner = entry.runtime_data.ai_planner
    assert planner._interval == timedelta(hours=12)
    _prices(entry, IMPORTS * 2)

    async def tick(minutes: float) -> None:
        freezer.move_to(NOW + timedelta(minutes=minutes))
        planner._tick(dt_util.utcnow())
        await hass.async_block_till_done(wait_background_tasks=True)

    answers.append("First.")
    await tick(2)
    assert len(calls) == 1
    # Planned again, but the summary is still fresh.
    await tick(20)
    assert planner.last_run == NOW + timedelta(minutes=20)
    assert len(calls) == 1

    # After the interval it summarizes again, which fails.
    answers.append(HomeAssistantError("busy"))
    await tick(12 * 60 + 5)
    assert len(calls) == 2
    assert planner.summary == "First."
    sensor = _state(hass, entry, "sensor", "ai_plan")
    assert sensor.attributes["runs_per_day"] == 2
    assert sensor.attributes["runs_last_24h"] == 2
    # Both runs of the day are used.
    await tick(12 * 60 + 30)
    assert len(calls) == 2

    answers.append("By hand.")
    await _press_replan(hass, entry)
    assert len(calls) == 3
    assert planner.summary == "By hand."
    assert planner.runs_in_window(dt_util.utcnow()) == 2

    # A day after the first run one is free again, but a fresh summary
    # waits for the interval, and a failed try for RETRY_AFTER.
    now = NOW + timedelta(hours=24, minutes=5)
    assert not planner._summary_due(now)
    planner.summary_at = NOW
    planner._summary_asked = now
    assert not planner._summary_due(now)
    assert planner._summary_due(now + ai_planner.RETRY_AFTER)
    planner._summarizing = True
    assert not planner._summary_due(now + ai_planner.RETRY_AFTER)
    planner._summarizing = False
    planner.backend = Backend.OPTIMIZER
    assert not planner._summary_due(now + ai_planner.RETRY_AFTER)


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_the_summary_and_changes_are_kept_across_a_reload(
    hass: HomeAssistant, client, ai_task, hass_storage
):
    """A reload keeps the runs, the summary and the wishes' changes to undo
    instead of asking again; unreadable ones are skipped, without an AI
    helper there's no summary, and removing the entry deletes it all."""
    answers, calls = ai_task
    entry = await _setup(hass, client, PRICES | AI_TASK)
    planner = entry.runtime_data.ai_planner
    _prices(entry)
    answers.append("Kept.")
    planner._started = NOW - timedelta(minutes=5)
    planner._tick(NOW)
    await hass.async_block_till_done(wait_background_tasks=True)
    answers.append(
        {"changes": [{"setting": "comfort", "value": 2, "until": _local(5)}]}
    )
    answers.append("After the wish.")
    await _wish(hass, "Comfort first tonight")
    key = ai_planner.run_store_key(entry.entry_id)
    saved = hass_storage[key]["data"]
    assert saved["runs"] == [NOW.isoformat()]
    assert saved["summary"] == "After the wish."
    assert saved["restores"][0]["restore"] == 5.0

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    reloaded = entry.runtime_data.ai_planner
    assert reloaded is not planner
    assert reloaded.summary == "After the wish."
    assert reloaded.summary_at == NOW
    assert reloaded.runs_in_window(NOW) == 1
    assert reloaded._restores == saved["restores"]
    assert len(calls) == 3

    hass_storage[key]["data"] = {
        "runs": ["soon"],
        "summary": "Old.",
        "summary_at": "never",
        "restores": ["x", {"until": "later"}],
    }
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    reloaded = entry.runtime_data.ai_planner
    assert reloaded.runs_in_window(NOW) == 0
    assert reloaded.summary is None
    assert reloaded._restores == []

    # Without an AI helper a saved summary isn't shown.
    hass_storage[key]["data"] = {"summary": "Old.", "summary_at": NOW.isoformat()}
    hass.config_entries.async_update_entry(
        entry, options=entry.options | {CONF_EM_AI_BACKEND: Backend.OPTIMIZER.value}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.runtime_data.ai_planner.summary is None

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert key not in hass_storage


# ── OpenAI-compatible endpoint ───────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_openai_endpoint_summarizes_and_reads_wishes(
    hass: HomeAssistant, client, aioclient_mock: AiohttpClientMocker
):
    """The endpoint gets the model, messages and key; a summary is asked as
    text, a wish as JSON, again without response_format when the server
    refuses it."""
    url = "http://llm.local:8080/v1/chat/completions"
    wish = '```json\n{"changes": [], "reply": "Nothing to change."}\n```'

    formats: list = []

    async def answer(method, request_url, data):
        formats.append(data.get("response_format"))
        if "response_format" in data:
            return AiohttpClientMockResponse(
                method, request_url, status=HTTPStatus.BAD_REQUEST
            )
        system = data["messages"][0]["content"]
        content = wish if "wish" in system else "A cheap night."
        return AiohttpClientMockResponse(
            method,
            request_url,
            json={"choices": [{"message": {"content": content}}]},
        )

    aioclient_mock.post(url, side_effect=answer)
    entry = await _setup(
        hass,
        client,
        PRICES
        | {
            CONF_EM_AI_ENABLED: True,
            CONF_EM_AI_BACKEND: Backend.OPENAI.value,
            CONF_EM_AI_URL: "http://llm.local:8080/v1/",
            CONF_EM_AI_MODEL: "qwen",
            CONF_EM_AI_API_KEY: "secret",
        },
    )
    planner = entry.runtime_data.ai_planner
    _prices(entry)
    await planner.async_run()
    assert planner.summary == "A cheap night."
    ((_, _, summary, headers),) = [
        call for call in aioclient_mock.mock_calls if call[0] == "POST"
    ]
    assert summary["model"] == "qwen"
    assert summary["messages"][0]["role"] == "system"
    assert "response_format" not in summary
    assert headers == {"Authorization": "Bearer secret"}

    aioclient_mock.mock_calls.clear()
    response = await _wish(hass, "Nothing special")
    assert response["reply"] == "Nothing to change."
    assert response["changes"] == []
    first, second = [call for call in aioclient_mock.mock_calls if call[0] == "POST"]
    assert formats[-2:] == [{"type": "json_object"}, None]
    assert first[2] is second[2]


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_openai_endpoint_without_key_and_server_error(
    hass: HomeAssistant, client, aioclient_mock: AiohttpClientMocker, caplog
):
    """Without a key no Authorization header is sent; a server error fails
    the summary without logging the address or key."""
    url = "http://llm.local/v1/chat/completions"
    aioclient_mock.post(url, json={"choices": [{"message": {"content": "Fine."}}]})
    entry = await _setup(
        hass,
        client,
        PRICES
        | {
            CONF_EM_AI_ENABLED: True,
            CONF_EM_AI_BACKEND: Backend.OPENAI.value,
            CONF_EM_AI_URL: url,
            CONF_EM_AI_MODEL: "m",
        },
    )
    planner = entry.runtime_data.ai_planner
    _prices(entry)
    await planner.async_run()
    assert planner.summary == "Fine."
    assert [call[3] for call in aioclient_mock.mock_calls if call[0] == "POST"] == [{}]

    for kwargs, error in (
        ({"status": HTTPStatus.INTERNAL_SERVER_ERROR}, "HTTP 500"),
        (
            {"exc": aiohttp.ClientConnectionError("llm.local:80")},
            "cannot connect to the AI endpoint",
        ),
        (
            {"json": {"error": "model not loaded"}},
            "unexpected answer format (KeyError 'choices')",
        ),
    ):
        aioclient_mock.clear_requests()
        aioclient_mock.post(url, **kwargs)
        await planner.async_run()
        assert planner.summary_error == error
        assert planner.summary == "Fine."
    assert "llm.local" not in caplog.text


# ── Wishes ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_a_wish_changes_settings_for_a_while(
    hass: HomeAssistant, client, ai_task, thermostat
):
    """The AI helper turns a wish into the settings listed with their range;
    the changes are made, the plan is made again and a change for a while is
    undone at its end, unless the setting was changed again since. The
    target temperature is only offered while the Energy Manager steers the
    thermostat."""
    answers, calls = ai_task
    entry = await _setup(hass, client, PRICES | AI_TASK | HEATING)
    planner = entry.runtime_data.ai_planner
    _prices(entry)
    assert _number(hass, entry, "ai_comfort") == 5

    answers.append(
        {
            "changes": [{"setting": "comfort", "value": 2.2, "until": _local(5)}],
            "reply": "Comfort first until 19:20.",
        }
    )
    answers.append("Replanned.")
    response = await _wish(hass, "  Warm tonight, I have guests  ")
    assert calls[0].data["task_name"] == ai_planner.WISH_TASK_NAME
    instructions = calls[0].data["instructions"]
    assert '"setting":"comfort"' in instructions
    assert "target_temperature" not in instructions
    assert "Warm tonight, I have guests" in instructions
    assert "Car full by 07:00" in instructions
    assert response["text"] == "Warm tonight, I have guests"
    assert response["reply"] == "Comfort first until 19:20."
    assert response["error"] is None
    (change,) = response["changes"]
    assert change["setting"] == "comfort"
    assert change["value"] == 2
    assert dt_util.parse_datetime(change["until"]) == NOW + timedelta(hours=5)
    assert _number(hass, entry, "ai_comfort") == 2
    # The plan was made again, with a summary.
    assert len(calls) == 2
    assert planner.summary == "Replanned."
    sensor = _state(hass, entry, "sensor", "ai_plan")
    assert sensor.attributes["wish"] == response

    # Steering: the target temperature may change too. Comfort again for a
    # while keeps what it goes back to.
    await _turn_on(hass, entry, "ai_steer_heating")
    answers.append(
        {
            "changes": [
                {"setting": "comfort", "value": 3, "until": _local(6)},
                {"setting": "target_temperature", "value": 21.5, "until": None},
            ]
        }
    )
    answers.append("Replanned.")
    await _wish(hass, "A bit warmer from now on")
    assert "target_temperature" in calls[2].data["instructions"]
    assert _number(hass, entry, "ai_target_temperature") == 21.5
    (restore,) = planner._restores
    assert restore["restore"] == 5.0
    assert restore["value"] == 3

    # Not due yet: nothing changes.
    planner._tick(NOW + timedelta(hours=1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _number(hass, entry, "ai_comfort") == 3
    # At its end comfort goes back, and the plan is made again.
    answers.append("Back.")
    await planner.async_restore(NOW + timedelta(hours=6))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _number(hass, entry, "ai_comfort") == 5
    assert planner._restores == []
    assert planner.summary == "Back."

    # Changed by hand since: left alone.
    answers.append(
        {"changes": [{"setting": "comfort", "value": 1, "until": _local(1)}]}
    )
    answers.append("Replanned.")
    await _wish(hass, "Comfort first for an hour")
    await _set_number(hass, entry, "ai_comfort", 4)
    answers.append("Replanned.")
    await planner.async_restore(NOW + timedelta(hours=2))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _number(hass, entry, "ai_comfort") == 4

    # A lasting change drops an earlier change's undo.
    answers.append(
        {"changes": [{"setting": "comfort", "value": 1, "until": _local(1)}]}
    )
    answers.append("Replanned.")
    await _wish(hass, "Comfort first for an hour")
    answers.append({"changes": [{"setting": "comfort", "value": 6}]})
    answers.append("Replanned.")
    await _wish(hass, "Cheaper from now on")
    assert planner._restores == []
    assert _number(hass, entry, "ai_comfort") == 6

    # A setting that's gone, or had no value, isn't put back.
    planner._restores = [
        {
            "entity_id": "number.gone",
            "domain": "number",
            "restore": 1,
            "value": 2,
            "until": NOW.isoformat(),
        },
        {
            "entity_id": _entity(hass, entry, "number", "ai_comfort"),
            "domain": "number",
            "restore": None,
            "value": 6,
            "until": NOW.isoformat(),
        },
    ]
    answers.append("Replanned.")
    await planner.async_restore(NOW)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _number(hass, entry, "ai_comfort") == 6


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_a_wish_can_turn_a_switch_for_a_while(
    hass: HomeAssistant, client, ai_task
):
    """A switch setting is offered as on or off and turned back at the end
    of a change for a while."""
    answers, calls = ai_task
    entry = await _setup(hass, client, PRICES | AI_TASK)
    planner = entry.runtime_data.ai_planner
    _prices(entry)
    settings = (
        *ai_planner.WISH_SETTINGS,
        ("follow_plan", "switch", "ai_follow_plan", "Follow the plan."),
    )
    with patch.object(ai_planner, "WISH_SETTINGS", settings):
        answers.append(
            {"changes": [{"setting": "follow_plan", "value": "on", "until": _local(2)}]}
        )
        answers.append("Replanned.")
        await _wish(hass, "Follow the plan tonight")
    assert (
        '"setting":"follow_plan","what":"Follow the plan.","now":false'
        in (calls[0].data["instructions"])
    )
    assert _state(hass, entry, "switch", "ai_follow_plan").state == "on"
    answers.append("Replanned.")
    await planner.async_restore(NOW + timedelta(hours=2))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _state(hass, entry, "switch", "ai_follow_plan").state == "off"

    # A wish with no change doesn't plan again.
    answers.append({"changes": [], "reply": "Nothing to do."})
    count = len(calls)
    response = await _wish(hass, "Hello")
    assert response["reply"] == "Nothing to do."
    assert len(calls) == count + 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_a_wish_that_cant_be_used_changes_nothing(
    hass: HomeAssistant, client, ai_task
):
    """A value out of range, an answer without JSON or a failing helper
    changes nothing and says why; the wish is kept with its error."""
    answers, _ = ai_task
    entry = await _setup(hass, client, PRICES | AI_TASK)
    planner = entry.runtime_data.ai_planner

    for answer, error in (
        (
            {"changes": [{"setting": "comfort", "value": 11}]},
            "comfort can't go above 10",
        ),
        ("I can't do that.", "no JSON object in the answer"),
        (HomeAssistantError("down"), "HomeAssistantError: down"),
    ):
        answers.append(answer)
        with pytest.raises(HomeAssistantError) as err:
            await _wish(hass, "Something")
        assert err.value.translation_key == "wish_failed"
        assert err.value.translation_placeholders == {"error": error}
        assert planner.last_wish["error"] == error
        assert planner.last_wish["changes"] == []
    assert _number(hass, entry, "ai_comfort") == 5

    with pytest.raises(wishes.WishError, match="the wish is empty"):
        await planner.async_wish("  ")
    planner.backend = Backend.OPTIMIZER
    with pytest.raises(wishes.WishError, match="no AI helper"):
        await planner.async_wish("Warmer")


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_the_wish_service_needs_one_ai_helper(hass: HomeAssistant, client):
    """The service refuses an entry that isn't loaded, works only with an
    AI helper, and needs the entry named when there are several."""
    entry = await _setup(hass, client, PRICES | {CONF_EM_AI_ENABLED: True})
    with pytest.raises(ServiceValidationError) as err:
        await _wish(hass, "Warmer", config_entry_id="nope")
    assert err.value.translation_key == "entry_not_loaded"
    with pytest.raises(ServiceValidationError) as err:
        await _wish(hass, "Warmer")
    assert err.value.translation_key == "no_ai_helper"

    planner = entry.runtime_data.ai_planner
    planner.backend = Backend.AI_TASK
    coordinator = entry.runtime_data
    with (
        patch(
            "custom_components.hyxi_cloud_dev.services._loaded_coordinators",
            return_value={"a": coordinator, "b": coordinator},
        ),
        pytest.raises(ServiceValidationError) as err,
    ):
        await _wish(hass, "Warmer")
    assert err.value.translation_key == "entry_needed"


# ── The engine and the thermostat follow the plan ────────────────────────


def _plan(battery: BatteryAction, **slot) -> Plan:
    return Plan(
        created=NOW,
        slots=(
            PlanSlot(HOUR, HOUR + timedelta(hours=2), battery, **slot),
            PlanSlot(
                HOUR + timedelta(hours=2), HOUR + timedelta(hours=3), BatteryAction.HOLD
            ),
        ),
    )


def _entity_on_inverter(hass: HomeAssistant, entry, key: str) -> str:
    entity_id = lookup_entity_id(hass, entry, "switch", "SN_HYB", key)
    assert entity_id is not None
    return entity_id


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_the_engine_follows_the_plan_only_when_asked(hass: HomeAssistant, client):
    """With Follow plan off the rules decide; on, the plan's slot does,
    within the limits; without a plan for now the rules decide again."""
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
    planner.plan = _plan(BatteryAction.CHARGE, power_w=2000)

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
async def test_the_engine_holds_the_battery_for_the_plan(hass: HomeAssistant, client):
    """A hold slot idles the battery, without a power."""
    entry = await _setup(hass, client, {CONF_EM_AI_ENABLED: True})
    entry.runtime_data.ai_planner.plan = _plan(BatteryAction.HOLD)
    await _turn_on(hass, entry, "ai_follow_plan")
    engine = entry.runtime_data.engine
    await engine._make_decision()
    assert engine.decision == "ai_plan_hold"
    assert engine.current_mode == "idle"
    await engine._make_decision()
    assert engine.current_mode == "idle"


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_steering_heating_sets_and_returns_the_thermostat(
    hass: HomeAssistant, client, thermostat
):
    """While Steer heating is on the thermostat gets the plan's setpoint
    from the Energy Manager's own target, once per change; turned off, it
    gets that target back once. A refused setpoint is tried again."""
    entry = await _setup(hass, client, {CONF_EM_AI_ENABLED: True, **HEATING})
    planner = entry.runtime_data.ai_planner
    planner.plan = _plan(BatteryAction.HOLD, heating=HeatingAction.PREHEAT)
    assert planner.heating_action(NOW) is HeatingAction.PREHEAT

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
    assert planner.sent_setpoint == 22.0
    await planner.async_apply_heating(NOW)
    assert len(thermostat) == 1

    # The plan's own setpoint, within the band.
    planner.plan = _plan(
        BatteryAction.HOLD, heating=HeatingAction.PREHEAT, setpoint_c=25.0
    )
    await planner.async_apply_heating(NOW + timedelta(minutes=1))
    assert len(thermostat) == 1
    planner.plan = _plan(
        BatteryAction.HOLD, heating=HeatingAction.PREHEAT, setpoint_c=21.04
    )
    await planner.async_apply_heating(NOW)
    assert thermostat[-1].data["temperature"] == 21.0

    # No plan for this time: back to the target.
    await planner.async_apply_heating(NOW + timedelta(hours=30))
    assert thermostat[-1].data["temperature"] == 20.5

    # A refused setpoint isn't remembered.
    planner.plan = _plan(BatteryAction.HOLD, heating=HeatingAction.PREHEAT)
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


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_without_a_plan_comfort_weighs_the_price_against_warmth(
    hass: HomeAssistant, client, thermostat
):
    """Without a plan for now, in an expensive hour the thermostat only
    keeps the comfort floor; a lower slider setting (comfort first) heats
    in more hours, and free energy (negative price or solar surplus) is
    always worth heating with."""
    entry = await _setup(
        hass,
        client,
        {CONF_EM_AI_ENABLED: True, **PRICES, **HEATING, CONF_EM_AI_MIN_TEMP: 16.5},
    )
    planner = entry.runtime_data.ai_planner
    tariff = entry.runtime_data.tariff
    # Now is the dearest of four hours.
    _prices(entry, (0.40, 0.10, 0.20, 0.30))
    await _turn_on(hass, entry, "ai_steer_heating")

    await planner.async_apply_heating(NOW)
    assert planner.worth_heating_now is False
    floor = thermostat[-1].data["temperature"]
    assert 16.5 < floor < 20.5
    sensor = _state(hass, entry, "sensor", "ai_heating_action")
    assert sensor.attributes["worth_heating"] is False
    assert sensor.attributes["setpoint"] == floor

    # Slider 0, comfort first: every hour is worth heating in.
    await _set_number(hass, entry, "ai_comfort", 0)
    await planner.async_apply_heating(NOW)
    assert thermostat[-1].data["temperature"] == 20.5

    # Slider 10, cost first: only free energy, otherwise the minimum.
    await _set_number(hass, entry, "ai_comfort", 10)
    await planner.async_apply_heating(NOW)
    assert thermostat[-1].data["temperature"] == 16.5
    with patch.object(
        entry.runtime_data.engine,
        "live_power",
        return_value={"solar_w": 4000, "home_load_w": 1500, "grid_w": -2500},
    ):
        await planner.async_apply_heating(NOW)
    assert thermostat[-1].data["temperature"] == 20.5
    tariff.import_slots[0] = PriceSlot(HOUR, HOUR + timedelta(hours=1), -0.01)
    await planner.async_apply_heating(NOW + timedelta(minutes=1))
    assert planner.worth_heating_now is True

    # Without a price source there are no prices to weigh.
    planner._tariff = None
    assert planner._max_heating_price(NOW) == max_heating_price([], 0)


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_unloading_stops_the_planner(hass: HomeAssistant, client):
    """Unloading the entry stops the planner's tick."""
    entry = await _setup(hass, client, {CONF_EM_AI_ENABLED: True})
    planner = entry.runtime_data.ai_planner
    assert planner._unsub is not None
    assert planner._callbacks
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert planner._unsub is None
    planner.stop()
    planner.unregister_update_callback(lambda: None)


# ── Inputs ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_the_outdoor_forecast_comes_from_the_weather_entity(
    hass: HomeAssistant, client
):
    """The weather entity's hourly forecast gives the outdoor temperature
    per hour; without a weather entity, a forecast action or the entity's
    forecast there is none."""
    entry = await _setup(hass, client, {CONF_EM_AI_ENABLED: True})
    planner = entry.runtime_data.ai_planner
    assert await planner.async_outdoor_forecast(NOW) == {}

    planner._weather_entity = "weather.home"
    assert await planner.async_outdoor_forecast(NOW) == {}

    answer = {"weather.other": {"forecast": []}}

    async def forecasts(call: ServiceCall):
        return answer

    hass.services.async_register(
        "weather", "get_forecasts", forecasts, supports_response=SupportsResponse.ONLY
    )
    assert await planner.async_outdoor_forecast(NOW) == {}
    answer = {"weather.home": {"forecast": "none"}}
    assert await planner.async_outdoor_forecast(NOW) == {}
    answer = {
        "weather.home": {
            "forecast": [
                {
                    "datetime": (HOUR + timedelta(hours=1)).isoformat(),
                    "temperature": 3.0,
                }
            ]
        }
    }
    forecast = await planner.async_outdoor_forecast(NOW)
    assert list(forecast.values()) == [3.0]
    assert [start.astimezone(dt_util.UTC) for start in forecast] == [
        HOUR + timedelta(hours=1)
    ]


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_without_a_forecast_sensor_the_energy_dashboard_forecast_is_used(
    hass: HomeAssistant, client
):
    """The solar forecast comes from the forecast sensor; without one, from
    the Energy dashboard's solar forecast."""
    entry = await _setup(
        hass, client, {CONF_EM_AI_ENABLED: True, CONF_EM_AI_SOLAR_ENTITY: "sensor.pv"}
    )
    planner = entry.runtime_data.ai_planner
    tz = dt_util.get_default_time_zone()
    assert await planner._async_solar_forecast(tz, NOW) == []
    hass.states.async_set(
        "sensor.pv",
        "12.5",
        {
            "detailedHourly": [
                {"period_start": HOUR.isoformat(), "pv_estimate": 1.2},
            ]
        },
    )
    assert await planner._async_solar_forecast(tz, NOW) == [
        {"start": HOUR.isoformat(), "solar_w": 1200}
    ]

    planner._solar_entity = None
    with patch(
        "custom_components.hyxi_cloud_dev.energy_dashboard.async_solar_forecast",
        return_value={HOUR.isoformat(): 900.0},
    ):
        assert await planner._async_solar_forecast(tz, NOW) == [
            {"start": HOUR.isoformat(), "solar_w": 900}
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
