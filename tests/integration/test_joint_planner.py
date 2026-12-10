"""Integration tests for the built-in planner: its options page, planning
the battery, the EV charger and the heat pump together from the Energy
Manager's data, and the engine, the charger, the heating and the card
following that plan."""

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant import data_entry_flow
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.util import dt as dt_util
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.hyxi_cloud_dev import ai_planner, tariff_manager
from custom_components.hyxi_cloud_dev.ai_plan import (
    Backend,
    BatteryAction,
    HeatingAction,
    comfort_floor,
)
from custom_components.hyxi_cloud_dev.comfort_preview import Line, UsageModel
from custom_components.hyxi_cloud_dev.const import (
    CONF_EM_AI_BACKEND,
    CONF_EM_AI_CLIMATE_ENTITY,
    CONF_EM_AI_ENABLED,
    CONF_EM_AI_HORIZON,
    CONF_EM_AI_HOUSE_HOURS,
    CONF_EM_AI_HOUSE_POWER_ENTITY,
    CONF_EM_AI_HP_POWER_ENTITY,
    CONF_EM_AI_HP_RATED_W,
    CONF_EM_AI_IMPORT_LIMIT,
    CONF_EM_AI_INTERVAL,
    CONF_EM_AI_LEARN_DAYS,
    CONF_EM_AI_MIN_TEMP,
    CONF_EM_AI_NOTES,
    CONF_EM_AI_OUTDOOR_ENTITY,
    CONF_EM_AI_PREHEAT_OFFSET,
    CONF_EM_AI_PV_POWER_ENTITIES,
    CONF_EM_AI_RUNS_PER_DAY,
    CONF_EM_AI_SOLAR_CORRECTION,
    CONF_EM_AI_TASK_ENTITY,
    CONF_EM_BIG_LOAD_ENTITIES,
    CONF_EM_DRY_RUN,
    CONF_EM_ENABLED,
    CONF_EM_EV_CAR_CAPACITY,
    CONF_EM_EV_CAR_SOC_ENTITY,
    CONF_EM_EV_CONNECTED_ENTITY,
    CONF_EM_EV_CURRENT_ENTITY,
    CONF_EM_EV_ENABLED,
    CONF_EM_EV_MAIN_FUSE,
    CONF_EM_EV_MAX_CURRENT,
    CONF_EM_EV_MIN_CURRENT,
    CONF_EM_EV_PHASES,
    CONF_EM_EV_POWER_ENTITY,
    CONF_EM_EV_SWITCH_ENTITY,
    CONF_EM_EV_VOLTAGE,
    CONF_EM_INVERTER_SN,
    CONF_EM_P1_ENTITY,
    CONF_EM_TARIFF_GRID_CHARGE,
    CONF_EM_TARIFF_SOURCE,
    CONF_EM_TARIFF_SUPPLIER,
)
from custom_components.hyxi_cloud_dev.tariff import PriceSlot, PriceSource
from tests.integration.entries import cloud_entry, lookup_entity_id, serve_devices

HYBRID = {
    "device_name": "Inverter",
    "model": "HYX-H10K-HT",
    "device_type_code": "HYBRID_INVERTER",
    "metrics": {"batSoc": "50", "batCap": "10", "ppv": "300", "home_load": "400"},
}
SWITCH = "switch.wallbox"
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
PLANNER = {
    CONF_EM_AI_ENABLED: True,
    CONF_EM_AI_BACKEND: Backend.OPTIMIZER.value,
    CONF_EM_AI_HORIZON: 24,
}
HEATING = {
    CONF_EM_AI_CLIMATE_ENTITY: "climate.heat_pump",
    CONF_EM_AI_HP_POWER_ENTITY: "sensor.hp_power",
    CONF_EM_AI_HP_RATED_W: 2000,
    CONF_EM_AI_PREHEAT_OFFSET: 1.0,
    CONF_EM_AI_MIN_TEMP: 17,
    CONF_EM_AI_OUTDOOR_ENTITY: "sensor.outdoor",
}
EV = {
    CONF_EM_EV_ENABLED: True,
    CONF_EM_EV_SWITCH_ENTITY: SWITCH,
    CONF_EM_EV_POWER_ENTITY: "sensor.wallbox_power",
    CONF_EM_EV_CURRENT_ENTITY: "number.wallbox_current",
    CONF_EM_EV_MIN_CURRENT: 6,
    CONF_EM_EV_MAX_CURRENT: 16,
    CONF_EM_EV_PHASES: 3,
    CONF_EM_EV_VOLTAGE: 230,
    CONF_EM_EV_CAR_SOC_ENTITY: "sensor.car_soc",
    CONF_EM_EV_CAR_CAPACITY: 60,
}
# 14:20 in Amsterdam.
NOW = datetime(2026, 12, 7, 13, 20, tzinfo=dt_util.UTC)
HOUR = datetime(2026, 12, 7, 13, 0, tzinfo=dt_util.UTC)
# Import prices from 14:00 local: dear evening, cheap night.
IMPORTS = (
    *(0.30, 0.32, 0.38, 0.42, 0.40, 0.35, 0.30, 0.26, 0.22, 0.20, 0.18, 0.17),
    *(0.18, 0.21, 0.26, 0.30, 0.31, 0.29, 0.27, 0.26, 0.27, 0.29, 0.31, 0.33),
)


@pytest.fixture
async def amsterdam(hass: HomeAssistant, freezer):
    """Run in Amsterdam time, frozen at NOW, with the price source offline."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    freezer.move_to(NOW)


@pytest.fixture
def house(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker):
    """The heat pump, the wallbox and the car, and services that record the
    thermostat's and the wallbox's calls."""
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    calls: list[ServiceCall] = []

    async def record(call: ServiceCall):
        calls.append(call)

    for domain, service in (
        ("climate", "set_temperature"),
        ("switch", "turn_on"),
        ("switch", "turn_off"),
        ("number", "set_value"),
    ):
        hass.services.async_register(domain, service, record)
    hass.states.async_set(
        "climate.heat_pump", "heat", {"temperature": 20, "current_temperature": 19.5}
    )
    hass.states.async_set("sensor.hp_power", "800")
    hass.states.async_set("sensor.outdoor", "5")
    hass.states.async_set(SWITCH, "off")
    hass.states.async_set("sensor.wallbox_power", "0", {"unit_of_measurement": "W"})
    hass.states.async_set(
        "number.wallbox_current", "6", {"min": 6, "max": 16, "step": 1}
    )
    hass.states.async_set("sensor.car_soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.p1_meter", "500", {"unit_of_measurement": "W"})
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


def _entity(hass: HomeAssistant, entry, platform: str, key: str) -> str:
    entity_id = lookup_entity_id(hass, entry, platform, "SN_HYB", f"em_{key}")
    assert entity_id is not None
    return entity_id


async def _switch(hass: HomeAssistant, entry, key: str, on: bool = True) -> None:
    await hass.services.async_call(
        "switch",
        "turn_on" if on else "turn_off",
        {"entity_id": _entity(hass, entry, "switch", key)},
        blocking=True,
    )


async def _number(hass: HomeAssistant, entry, key: str, value: float) -> None:
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": _entity(hass, entry, "number", key), "value": value},
        blocking=True,
    )


def _prices(entry, imports=IMPORTS) -> None:
    tariff = entry.runtime_data.tariff
    tariff.import_slots = [
        PriceSlot(HOUR + timedelta(hours=i), HOUR + timedelta(hours=i + 1), price)
        for i, price in enumerate(imports)
    ]
    tariff.export_slots = [
        PriceSlot(slot.start, slot.end, slot.price - 0.15)
        for slot in tariff.import_slots[:-1]
    ]


# ── Options flow ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control")
async def test_built_in_planner_page_asks_no_model_settings(
    hass: HomeAssistant, client
):
    """Choosing the built-in planner drops the model's settings and skips
    asking how often to plan, how many plans a day and notes for a model."""
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_AI_TASK_ENTITY: "ai_task.old",
            CONF_EM_AI_INTERVAL: 60,
            CONF_EM_AI_RUNS_PER_DAY: 4,
            CONF_EM_AI_NOTES: "old",
        },
    )
    form = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(
        form["flow_id"], {"enable_energy_manager": True}
    )
    menu = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            CONF_EM_P1_ENTITY: "sensor.p1_meter",
            CONF_EM_BIG_LOAD_ENTITIES: [],
            CONF_EM_INVERTER_SN: "SN_HYB",
            CONF_EM_DRY_RUN: True,
            CONF_EM_TARIFF_SUPPLIER: "none",
            CONF_EM_AI_ENABLED: True,
        },
    )
    assert menu["menu_options"][0] == "em_ai_optimizer"
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "em_ai_optimizer"}
    )
    assert form["step_id"] == "em_ai_inputs"
    fields = {str(key) for key in form["data_schema"].schema}
    assert CONF_EM_AI_HORIZON in fields
    assert not {CONF_EM_AI_INTERVAL, CONF_EM_AI_RUNS_PER_DAY, CONF_EM_AI_NOTES} & fields
    assert {
        CONF_EM_AI_HOUSE_POWER_ENTITY,
        CONF_EM_AI_PV_POWER_ENTITIES,
        CONF_EM_AI_LEARN_DAYS,
        CONF_EM_AI_SOLAR_CORRECTION,
    } <= fields
    form = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            CONF_EM_AI_HORIZON: 36,
            CONF_EM_AI_IMPORT_LIMIT: 11000,
            CONF_EM_AI_HOUSE_POWER_ENTITY: "sensor.house",
            CONF_EM_AI_PV_POWER_ENTITIES: ["sensor.pv_east", "sensor.pv_west"],
            CONF_EM_AI_LEARN_DAYS: 21,
            CONF_EM_AI_SOLAR_CORRECTION: False,
        },
    )
    assert form["step_id"] == "em_ai_heating"
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_EM_AI_PREHEAT_OFFSET: 1, CONF_EM_AI_MIN_TEMP: 17}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    options = entry.options
    assert options[CONF_EM_AI_BACKEND] == Backend.OPTIMIZER
    assert options[CONF_EM_AI_HORIZON] == 36
    assert options[CONF_EM_AI_IMPORT_LIMIT] == 11000
    assert options[CONF_EM_AI_HOUSE_POWER_ENTITY] == "sensor.house"
    assert options[CONF_EM_AI_PV_POWER_ENTITIES] == ["sensor.pv_east", "sensor.pv_west"]
    assert options[CONF_EM_AI_LEARN_DAYS] == 21
    assert options[CONF_EM_AI_SOLAR_CORRECTION] is False
    for key in (
        CONF_EM_AI_TASK_ENTITY,
        CONF_EM_AI_INTERVAL,
        CONF_EM_AI_RUNS_PER_DAY,
        CONF_EM_AI_NOTES,
    ):
        assert key not in options
    assert not entry.runtime_data.ai_planner.has_helper
    planner = entry.runtime_data.ai_planner
    assert planner.house_power_entity() == "sensor.house"
    assert planner.pv_power_entities() == ["sensor.pv_east", "sensor.pv_west"]
    assert planner.learned.period == timedelta(days=21)


# ── Planning ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_battery_car_and_heat_pump_are_planned_together(
    hass: HomeAssistant, client, house
):
    """The built-in planner places the car's charge in the cheap night
    hours before it has to be ready, heats in cheap hours and fills the
    battery for the evening; the plan sensor, the card and the charger
    follow it."""
    entry = await _setup(
        hass,
        client,
        {**PRICES, **PLANNER, **HEATING, **EV, CONF_EM_EV_MAIN_FUSE: 25},
    )
    planner = entry.runtime_data.ai_planner
    ev = entry.runtime_data.engine.ev
    assert not planner.has_helper
    assert (
        float(hass.states.get(_entity(hass, entry, "number", "ev_ready_by")).state) == 7
    )
    await _switch(hass, entry, "ev_steering")
    await _number(hass, entry, "ev_charge_level", 5)
    _prices(entry)

    await planner.async_run()
    assert planner.status == ai_planner.STATUS_OK, planner.error
    assert planner.plans_car
    plan = planner.plan
    # From now to the end of the prices; the first slot starts now.
    assert plan.slots[0].start == NOW
    assert len(plan.slots) == len(IMPORTS)
    # 18 kWh for the car (50% to 80% of 60 kWh), with the losses, before
    # 07:00: in the night.
    windows = [w for w in plan.loads if w.entity_id == SWITCH]
    assert windows
    assert all(dt_util.as_local(w.start).hour < 7 for w in windows)
    assert all(
        dt_util.as_local(w.start).date() > dt_util.as_local(NOW).date() for w in windows
    )
    heating = {slot.heating for slot in plan.slots}
    assert HeatingAction.ECO in heating
    assert heating & {HeatingAction.NORMAL, HeatingAction.PREHEAT}
    assert any(slot.battery is BatteryAction.CHARGE for slot in plan.slots)

    sensor = hass.states.get(_entity(hass, entry, "sensor", "ai_plan"))
    joint = sensor.attributes["joint"]
    assert joint["plans_car"]
    assert joint["car_short_kwh"] == 0
    assert joint["car_planned_kwh"] == pytest.approx(18 / 0.9, abs=0.5)
    assert joint["saving"] == pytest.approx(
        joint["unmanaged_cost"] - joint["cost"], abs=0.01
    )
    assert len(joint["hours"]) == len(IMPORTS)
    assert sensor.attributes["backend"] == "optimizer"

    preview = hass.states.get(_entity(hass, entry, "sensor", "comfort_preview"))
    assert preview.attributes["plan"]["follow"] is False
    assert preview.attributes["plan"]["hours"] == joint["hours"]

    # The charger follows the plan only while the plan is followed.
    assert ev.plan_level(5) == (5, None)
    await _switch(hass, entry, "ai_follow_plan")
    assert ev.plan_level(5) == (0, "solar only until the next charging hour")
    assert ev.plan_level(0) == (0, None)
    assert ev.plan_level(10) == (10, None)

    # The card shows the plan's charging hours for the ready time.
    await _switch(hass, entry, "ev_ready_by_enabled")
    await hass.async_block_till_done()
    preview = hass.states.get(_entity(hass, entry, "sensor", "comfort_preview"))
    ready = preview.attributes["ev"]["ready_by"]
    assert ready["source"] == "plan"
    assert ready["enabled"] is True
    assert len(ready["charge_hours"]) == len(
        [hour for hour in joint["hours"] if hour["car_kwh"] > 0]
    )
    await _switch(hass, entry, "ev_ready_by_enabled", False)

    # In a charging hour the charger is forced to its top current.
    start = windows[0].start + timedelta(minutes=5)
    with patch.object(dt_util, "utcnow", return_value=start):
        assert ev.plan_level(5) == (10, "charging hour")
        engine = entry.runtime_data.engine
        await engine._make_decision()
        await engine._async_ev_step()
    assert ev.trace()["plan"] == "charging hour"
    assert ev.trace()["reason"].startswith("The plan's charging hour")
    # A followed plan that doesn't place the car leaves its level alone.
    planner.plans_car = False
    planner.plan = type(plan)(created=plan.created, slots=plan.slots)
    assert ev.plan_level(5) == (5, None)
    planner.plan, planner.plans_car = plan, True

    # The heating follows the plan's hours.
    for slot in plan.slots[:6]:
        moment = max(slot.start, NOW)
        assert planner.worth_heating(moment) == (
            slot.heating in (HeatingAction.NORMAL, HeatingAction.PREHEAT)
        )


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_the_engine_carries_out_a_capped_discharge(
    hass: HomeAssistant, client, house
):
    """A self-consume slot with a discharge cap discharges at the cap while a
    big load runs, without exporting."""
    entry = await _setup(hass, client, {**PRICES, **PLANNER})
    planner = entry.runtime_data.ai_planner
    _prices(entry)
    await planner.async_run()
    slot = planner.plan.slots[0]
    planner.plan = type(planner.plan)(
        created=planner.plan.created,
        slots=(
            type(slot)(
                slot.start,
                slot.end,
                BatteryAction.SELF_CONSUME,
                discharge_cap_w=300,
            ),
        ),
    )
    await _switch(hass, entry, "ai_follow_plan")
    engine = entry.runtime_data.engine
    with patch.object(engine, "_get_home_load", return_value=6000.0):
        await engine._make_decision()
    assert engine.decision == "ai_plan_partial_discharge"
    assert engine.current_mode == "discharge"


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_heat_use_from_the_model_the_profile_or_the_rated_power(
    hass: HomeAssistant, client, house
):
    """The heat pump's use per hour comes from the temperature model with
    the outdoor temperature, else its typical use per hour of the day, else
    its rated power."""
    entry = await _setup(hass, client, {**PRICES, **PLANNER, **HEATING})
    planner = entry.runtime_data.ai_planner
    planner.usage.loaded = NOW
    starts = [HOUR, HOUR + timedelta(hours=1)]

    assert await planner._async_heat_use(NOW, starts) == [(0.0, 2000.0, 2000.0)] * 2
    planner.usage.profile = {hour: 0.5 for hour in range(24)}
    assert await planner._async_heat_use(NOW, starts) == [(0.0, 500.0, 500.0)] * 2
    planner.usage.model = UsageModel(Line(0, 100, 1), 48)
    floor, target, preheat = (await planner._async_heat_use(NOW, starts))[0]
    # 100 W per degree between indoor and 5 degrees outside: the target is
    # the thermostat's 20, preheating 21.
    lowest = comfort_floor(20, 17, planner._comfort())
    assert target == pytest.approx(1500)
    assert floor == pytest.approx((lowest - 5) * 100)
    assert preheat == pytest.approx(1600)

    hass.states.async_remove("climate.heat_pump")
    assert await planner._async_heat_use(NOW, starts) == [(0.0, 0.0, 0.0)] * 2


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_the_car_is_planned_only_when_its_need_is_known(
    hass: HomeAssistant, client, house
):
    """The car's charge is placed with EV steering on, a charge level of 1
    to 9 and the car's charge level known; its ready time is the next
    ready-by hour. The import limit is the planner's, else the fuse's."""
    entry = await _setup(
        hass, client, {**PRICES, **PLANNER, **EV, CONF_EM_EV_MAIN_FUSE: 25}
    )
    planner = entry.runtime_data.ai_planner
    starts = [HOUR + timedelta(hours=i) for i in range(24)]

    assert planner._car_spec(NOW, starts) is None
    await _switch(hass, entry, "ev_steering")
    assert planner._car_spec(NOW, starts) is None
    await _number(hass, entry, "ev_charge_level", 3)
    car = planner._car_spec(NOW, starts)
    assert planner.plans_car
    assert car.entity_id == SWITCH
    assert car.need_wh == pytest.approx(18000 / 0.9)
    assert car.top_w == 16 * 230 * 3
    assert car.min_w == 6 * 230 * 3
    # 07:00 tomorrow is 17 hours after 14:00 today.
    assert car.ready_index == 17
    await _number(hass, entry, "ev_ready_by", 15)
    assert planner._car_spec(NOW, starts).ready_index == 1
    hass.states.async_set("sensor.car_soc", "unknown")
    assert planner._car_spec(NOW, starts) is None
    assert not planner.plans_car

    assert planner._site_import_limit() == 25 * 230 * 3
    planner._import_limit_w = 9000
    assert planner._site_import_limit() == 9000


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_charge_by_ready_time_plans_the_car_at_level_0_unless_unplugged(
    hass: HomeAssistant, client, house
):
    """With Charge by ready time on the car is planned at charge level 0
    too; never at level 10 or while the car connected sensor is off."""
    entry = await _setup(
        hass,
        client,
        {**PRICES, **PLANNER, **EV, CONF_EM_EV_CONNECTED_ENTITY: "binary_sensor.car"},
    )
    planner = entry.runtime_data.ai_planner
    starts = [HOUR + timedelta(hours=i) for i in range(24)]
    hass.states.async_set("binary_sensor.car", "on")
    await _switch(hass, entry, "ev_steering")

    assert planner._car_spec(NOW, starts) is None
    await _switch(hass, entry, "ev_ready_by_enabled")
    assert planner._car_spec(NOW, starts).ready_index == 17
    await _number(hass, entry, "ev_charge_level", 10)
    assert planner._car_spec(NOW, starts) is None
    await _number(hass, entry, "ev_charge_level", 4)
    assert planner._car_spec(NOW, starts) is not None
    hass.states.async_set("binary_sensor.car", "off")
    assert planner._car_spec(NOW, starts) is None
    assert not planner.plans_car


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_without_prices_the_built_in_planner_refuses(
    hass: HomeAssistant, client, house
):
    """With no prices for the coming hours, or no price source at all, the
    built-in planner has nothing to plan with; no import limit without a
    fuse or limit."""
    entry = await _setup(hass, client, {**PRICES, **PLANNER})
    planner = entry.runtime_data.ai_planner
    await planner.async_run()
    assert planner.status == ai_planner.STATUS_INVALID
    assert planner.error == "no electricity prices for the coming hours"
    assert planner.joint_attributes() is None
    assert planner._site_import_limit() is None

    planner._tariff = None
    await planner.async_run()
    assert planner.error == "the built-in planner needs the dynamic prices"


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_the_built_in_planner_plans_every_quarter_hour(
    hass: HomeAssistant, client, house, hass_storage
):
    """It plans a minute after the start and every 15 minutes after, its
    runs aren't counted against the AI's runs per day, and a model's plan
    saved earlier isn't picked up."""
    hass_storage[ai_planner.run_store_key("placeholder")] = {}
    entry = await _setup(hass, client, {**PRICES, **PLANNER})
    planner = entry.runtime_data.ai_planner
    _prices(entry)
    planner._started = NOW
    assert not planner._run_due(NOW)
    assert planner._run_due(NOW + timedelta(minutes=1))
    planner.request_run(automatic=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert planner.status == ai_planner.STATUS_OK
    assert planner.runs_in_window(NOW) == 0
    assert not planner._run_due(NOW + timedelta(minutes=14))
    assert planner._run_due(NOW + timedelta(minutes=15))

    await planner._store.async_save(
        {"runs": [], "answer": {"slots": []}, "created": NOW.isoformat()}
    )
    planner.plan = None
    await planner.async_load()
    assert planner.plan is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_the_house_is_planned_as_a_heat_battery(
    hass: HomeAssistant, client, house
):
    """With the temperature model, the outdoor temperature and the indoor
    temperature, the plan stores heat in the house: setpoints between the
    comfort floor and the target plus the preheat offset, which the
    thermostat gets while Steer heating is on."""
    entry = await _setup(
        hass, client, {**PRICES, **PLANNER, **HEATING, CONF_EM_AI_HOUSE_HOURS: 30}
    )
    planner = entry.runtime_data.ai_planner
    planner.usage.loaded = NOW
    starts = [HOUR, HOUR + timedelta(hours=1)]
    # No model yet: no thermal plan.
    assert planner._thermal(starts) is None
    planner.usage.model = UsageModel(Line(200, 100, 1), 48, cop=Line(3, 0.1, 1))
    await _switch(hass, entry, "ai_steer_heating")
    await _number(hass, entry, "ai_target_temperature", 20)
    thermal = planner._thermal(starts)
    assert thermal is not None
    assert thermal.indoor == 19.5
    assert (thermal.target, thermal.top) == (20, 21)
    assert thermal.floor == comfort_floor(20, 17, planner._comfort())
    assert thermal.capacity_wh_per_c == pytest.approx(100 * 30)
    assert thermal.cop == (pytest.approx(3.5), pytest.approx(3.5))
    assert thermal.max_heat_w == pytest.approx(2000 * 3.5)
    assert thermal.outdoor == (5.0, 5.0)
    # Without the indoor temperature, or the outdoor one, none.
    hass.states.async_set("climate.heat_pump", "heat", {"temperature": 20})
    assert planner._thermal(starts) is None
    hass.states.async_set(
        "climate.heat_pump", "heat", {"temperature": 20, "current_temperature": 19.5}
    )
    with patch.object(planner.usage, "outdoor", return_value=None):
        assert planner._thermal(starts) is None

    _prices(entry)
    with patch.object(planner.usage, "async_refresh"):
        await planner.async_run()
    assert planner.status == ai_planner.STATUS_OK, planner.error
    setpoints = [slot.setpoint_c for slot in planner.plan.slots]
    assert all(s is not None and 17 <= s <= 21 for s in setpoints)
    # It heats above the target before the dear evening.
    assert max(setpoints[:3]) > 20
    hours = hass.states.get(_entity(hass, entry, "sensor", "ai_plan")).attributes[
        "joint"
    ]["hours"]
    assert hours[0]["setpoint"] == setpoints[0]
    assert hours[0]["indoor"] is not None

    # The thermostat gets the plan's setpoint, kept within the band.
    house.clear()
    await _switch(hass, entry, "ai_follow_plan")
    await planner.async_apply_heating(NOW)
    sent = [c.data["temperature"] for c in house if c.service == "set_temperature"]
    assert sent == [setpoints[0]]
    slot = planner.plan.slots[0]
    planner.plan = type(planner.plan)(
        created=planner.plan.created,
        slots=(type(slot)(slot.start, slot.end, slot.battery, setpoint_c=25.0),),
    )
    await planner.async_apply_heating(NOW)
    assert house[-1].data["temperature"] == 21
