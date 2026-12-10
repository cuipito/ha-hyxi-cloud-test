"""Integration tests for the Energy Manager's dashboard card: serving its
JavaScript, and the Comfort and cost preview sensor it reads."""

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.hyxi_cloud_dev import card, tariff_manager
from custom_components.hyxi_cloud_dev.ai_plan import BatteryAction, Plan, PlanSlot
from custom_components.hyxi_cloud_dev.card_entities import REFRESH
from custom_components.hyxi_cloud_dev.const import (
    CONF_EM_AI_ENABLED,
    CONF_EM_AI_INDOOR_ENTITY,
    CONF_EM_AI_WEATHER_ENTITY,
    CONF_EM_EV_CAR_CAPACITY,
    CONF_EM_EV_CAR_SOC_ENTITY,
    CONF_EM_EV_CONNECTED_ENTITY,
    CONF_EM_EV_CURRENT_ENTITY,
    CONF_EM_EV_ENABLED,
    CONF_EM_EV_MAX_CURRENT,
    CONF_EM_EV_MIN_CURRENT,
    CONF_EM_EV_PHASES,
    CONF_EM_EV_POWER_ENTITY,
    CONF_EM_EV_SWITCH_ENTITY,
    CONF_EM_EV_VOLTAGE,
    CONF_EM_TARIFF_EXPORT,
    CONF_EM_TARIFF_GRID_CHARGE,
    CONF_EM_TARIFF_SOURCE,
    CONF_EM_TARIFF_SUPPLIER,
)
from custom_components.hyxi_cloud_dev.tariff import BatteryView, PriceSlot, PriceSource
from tests.integration.entries import lookup_entity_id
from tests.integration.test_ai_planner import (
    AI_TASK,
    HOUR,
    NOW,
    _entity,
    _setup,
)

PRICES = {
    CONF_EM_TARIFF_SUPPLIER: "other",
    CONF_EM_TARIFF_SOURCE: PriceSource.DAY_AHEAD.value,
}
EV = {
    CONF_EM_EV_ENABLED: True,
    CONF_EM_EV_SWITCH_ENTITY: "switch.wallbox",
    CONF_EM_EV_POWER_ENTITY: "sensor.wallbox_power",
    CONF_EM_EV_CURRENT_ENTITY: "number.wallbox_current",
    CONF_EM_EV_MIN_CURRENT: 6,
    CONF_EM_EV_MAX_CURRENT: 16,
    CONF_EM_EV_PHASES: 3,
    CONF_EM_EV_VOLTAGE: 230,
}


@pytest.fixture
async def amsterdam(hass: HomeAssistant, freezer):
    """Run in Amsterdam time, frozen at NOW."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    freezer.move_to(NOW)


@pytest.fixture
def thermostat(hass: HomeAssistant):
    """A heat pump thermostat set to 20 °C."""
    hass.states.async_set("climate.heat_pump", "heat", {"temperature": 20})


def _import_means(hass: HomeAssistant, entity_id: str, unit: str, means: dict) -> None:
    """Hourly mean statistics of a power or temperature sensor."""
    async_import_statistics(
        hass,
        {
            "mean_type": StatisticMeanType.ARITHMETIC,
            "has_sum": False,
            "name": None,
            "source": "recorder",
            "statistic_id": entity_id,
            "unit_class": "power" if unit == "W" else "temperature",
            "unit_of_measurement": unit,
        },
        [{"start": start, "mean": mean} for start, mean in means.items()],
    )


def _preview(hass: HomeAssistant, entry):
    entity_id = lookup_entity_id(hass, entry, "sensor", "SN_HYB", "em_comfort_preview")
    return hass.states.get(entity_id) if entity_id else None


def _set_prices(entry, prices: list[float]) -> None:
    tariff = entry.runtime_data.tariff
    tariff.import_slots = [
        PriceSlot(HOUR + timedelta(hours=i), HOUR + timedelta(hours=i + 1), price)
        for i, price in enumerate(prices)
    ]
    for cb in list(tariff._callbacks):
        cb()


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam", "thermostat")
async def test_preview_shows_every_comfort_setting(
    hass: HomeAssistant, client, aioclient_mock, freezer
):
    """With a heat pump and prices the preview holds, per slider setting,
    the hours worth heating in, the comfort floor and the cost, and follows
    the prices, the target temperature and the clock."""
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    entry = await _setup(
        hass, client, AI_TASK | {CONF_EM_AI_WEATHER_ENTITY: ""} | PRICES
    )
    _set_prices(entry, [0.40, 0.10, -0.05, 0.30])
    await hass.async_block_till_done()

    state = _preview(hass, entry)
    assert state.state == "4"
    attrs = state.attributes
    assert attrs["card"] == card.CARD_ELEMENT
    assert [hour["price"] for hour in attrs["hours"]] == [0.40, 0.10, -0.05, 0.30]
    assert attrs["hours"][0]["start"] == "2026-12-07T14:00:00+01:00"
    heat_pump = attrs["heat_pump"]
    assert heat_pump["setting_entity"] == _entity(hass, entry, "number", "ai_comfort")
    assert heat_pump["comfort_end"] == "low"
    assert heat_pump["minimum"] == 16
    assert heat_pump["rated_w"] == 3000
    levels = heat_pump["levels"]
    assert [level["setting"] for level in levels] == list(range(11))
    # 0 puts comfort first: every hour, never below the target.
    assert levels[0]["heat"] == [1, 1, 1, 1]
    assert levels[0]["floor"] == heat_pump["target"]
    assert levels[0]["cost"] == round(3 * (0.40 + 0.10 - 0.05 + 0.30), 2)
    # 10 puts cost first: only the free hour, down to the minimum.
    assert levels[10]["heat"] == [0, 0, 1, 0]
    assert levels[10]["floor"] == 16
    assert levels[10]["max_price"] == 0.0
    assert levels[10]["kwh"] == 3.0
    assert "ev" not in attrs

    # The Energy Manager's own target moves the floors.
    hass.states.async_set(
        "climate.heat_pump", "heat", {"temperature": 22, "current_temperature": 19}
    )
    await hass.async_block_till_done()
    assert _preview(hass, entry).attributes["heat_pump"]["target"] == 22

    # The clock moves the hours on (the price fetches stopped, so the
    # prices stay).
    entry.runtime_data.tariff.stop()
    later = NOW + REFRESH + timedelta(minutes=60)
    freezer.move_to(later)
    async_fire_time_changed(hass, later)
    await hass.async_block_till_done()
    assert _preview(hass, entry).state == "3"

    # Unloading stops following the prices.
    tariff = entry.runtime_data.tariff
    callbacks = len(tariff._callbacks)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert len(tariff._callbacks) < callbacks


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_preview_shows_every_ev_charge_level(
    hass: HomeAssistant, client, aioclient_mock
):
    """With an EV charger the preview holds, per charge level, the grid
    power on top of the surplus and what an hour of it costs. Where the card
    is served, the sensor puts the Energy Manager page in the sidebar until
    it is removed."""
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    hass.data[card.DATA_CARD_REGISTERED] = "/card.js?v=1"
    with (
        patch(
            "homeassistant.components.panel_custom.async_register_panel"
        ) as register_panel,
        patch("homeassistant.components.frontend.async_remove_panel") as remove,
    ):
        entry = await _setup(hass, client, EV | PRICES)
        register_panel.assert_awaited_once()
        assert register_panel.await_args.kwargs["module_url"] == "/card.js?v=1"
        assert register_panel.await_args.kwargs["webcomponent_name"] == (
            card.PANEL_ELEMENT
        )
        assert await hass.config_entries.async_unload(entry.entry_id)
        remove.assert_called_once_with(hass, card.PANEL_URL_PATH, warn_if_unknown=False)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    _set_prices(entry, [0.20, 0.40])
    await hass.async_block_till_done()

    attrs = _preview(hass, entry).attributes
    assert "heat_pump" not in attrs
    ev = attrs["ev"]
    assert ev["setting_entity"] == _entity(hass, entry, "number", "ev_charge_level")
    assert ev["top_w"] == 11040
    assert ev["levels"][0]["allowance_w"] == 0
    assert ev["levels"][0]["cost_per_hour"] == 0
    assert ev["best"][0] == {
        "hours": 1,
        "start": 0,
        "average": 0.2,
        "kwh": 11.0,
        "cost": round(11.04 * 0.2, 2),
        "now_cost": round(11.04 * 0.2, 2),
        "saving": 0,
    }
    assert [window["hours"] for window in ev["best"]] == [1, 2]
    assert ev["levels"][5] == {
        "setting": 5,
        "allowance_w": 5520,
        "share": 0.5,
        "cost_per_hour": round(5.52 * 0.30, 2),
        "max_cost_per_hour": round(5.52 * 0.40, 2),
    }


@pytest.mark.asyncio
@pytest.mark.usefixtures("recorder_mock", "cloud_battery_control", "thermostat")
async def test_heat_pump_use_is_guessed_from_its_power_history(
    hass: HomeAssistant, client, aioclient_mock
):
    """The heat pump's guessed use per coming hour is its average hourly
    mean power at that hour of the day over the last week, and the cost
    estimate follows it."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    _import_means(
        hass,
        "sensor.hp_power",
        "W",
        {
            start: dt_util.as_local(start).hour * 100.0
            for start in (hour - timedelta(hours=h) for h in range(1, 7 * 24))
        },
    )
    await async_wait_recording_done(hass)

    entry = await _setup(
        hass, client, AI_TASK | {CONF_EM_AI_WEATHER_ENTITY: ""} | PRICES
    )
    tariff = entry.runtime_data.tariff
    tariff.import_slots = [
        PriceSlot(hour + timedelta(hours=i), hour + timedelta(hours=i + 1), 0.2)
        for i in range(3)
    ]
    for cb in list(tariff._callbacks):
        cb()
    await hass.async_block_till_done()

    heat_pump = _preview(hass, entry).attributes["heat_pump"]
    expected = [dt_util.as_local(hour + timedelta(hours=i)).hour / 10 for i in range(3)]
    assert heat_pump["usage"] == pytest.approx(expected)
    assert heat_pump["usage_source"] == "history"
    assert heat_pump["model"] is None
    comfort = heat_pump["levels"][0]
    assert comfort["kwh"] == round(sum(expected), 1)
    assert comfort["cost"] == round(0.2 * sum(expected), 2)


@pytest.mark.asyncio
@pytest.mark.usefixtures("recorder_mock", "cloud_battery_control", "thermostat")
@pytest.mark.parametrize("indoor", [False, True])
async def test_heat_pump_use_follows_the_temperature_gap(
    hass: HomeAssistant, client, aioclient_mock, indoor
):
    """With outdoor temperature history the heat pump's power is fitted on
    the gap between indoor (its sensor, else the target) and outdoor
    temperature, and each coming hour is guessed from the weather forecast
    (else the outdoor temperature now) and the setting's target or floor."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    past = [hour - timedelta(hours=h) for h in range(1, 7 * 24)]
    outdoor = {start: float(start.hour % 12) for start in past}
    inside = {start: 21.0 if start.hour % 2 else 19.0 for start in past}
    # 200 W plus 100 W per degree of the gap.
    power = {
        start: 200 + 100 * ((inside[start] if indoor else 20) - outdoor[start])
        for start in past
    }
    _import_means(hass, "sensor.hp_power", "W", power)
    _import_means(hass, "sensor.outdoor", "°C", outdoor)
    if indoor:
        _import_means(hass, "sensor.indoor", "°C", inside)
    await async_wait_recording_done(hass)
    hass.states.async_set("sensor.outdoor", "5")

    async def forecasts(call: ServiceCall):
        return {
            "weather.home": {
                "forecast": [
                    {
                        "datetime": (hour + timedelta(hours=1)).isoformat(),
                        "temperature": 0.0,
                    }
                ]
            }
        }

    hass.services.async_register(
        "weather", "get_forecasts", forecasts, supports_response=SupportsResponse.ONLY
    )
    options = AI_TASK | PRICES
    if indoor:
        options |= {CONF_EM_AI_INDOOR_ENTITY: "sensor.indoor"}
    entry = await _setup(hass, client, options)
    tariff = entry.runtime_data.tariff
    tariff.import_slots = [
        PriceSlot(hour + timedelta(hours=i), hour + timedelta(hours=i + 1), price)
        for i, price in enumerate([0.3, 0.1])
    ]
    for cb in list(tariff._callbacks):
        cb()
    await hass.async_block_till_done()

    heat_pump = _preview(hass, entry).attributes["heat_pump"]
    assert heat_pump["usage_source"] == "temperature"
    assert heat_pump["model"]["basis"] == "electric"
    assert heat_pump["model"]["base_w"] == 200
    assert heat_pump["model"]["w_per_degree"] == 100
    assert heat_pump["model"]["r2"] == 1
    # The forecast covers the second hour only; the first takes now's 5 °C.
    assert heat_pump["outdoor"] == [5.0, 0.0]
    assert heat_pump["outdoor_source"] == "now"
    target = heat_pump["target"]
    comfort, cost = heat_pump["levels"][0], heat_pump["levels"][10]
    assert comfort["usage"] == [
        pytest.approx((200 + 100 * (target - 5)) / 1000),
        pytest.approx((200 + 100 * target) / 1000),
    ]
    # Cost first lets the house cool to the minimum (16 °C).
    assert cost["usage"][1] == pytest.approx((200 + 100 * 16) / 1000)
    assert cost["cost"] < comfort["cost"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("recorder_mock", "cloud_battery_control", "thermostat")
async def test_heat_pump_use_with_a_cop_sensor(
    hass: HomeAssistant, client, aioclient_mock
):
    """With COP history the house's heat demand and the COP are fitted
    apart, so a colder hour costs more for both."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    past = [hour - timedelta(hours=h) for h in range(1, 7 * 24)]
    outdoor = {start: float(start.hour % 12) for start in past}
    cop = {start: 3 + 0.1 * outdoor[start] for start in past}
    power = {start: 100 * (20 - outdoor[start]) / cop[start] for start in past}
    _import_means(hass, "sensor.hp_power", "W", power)
    _import_means(hass, "sensor.outdoor", "°C", outdoor)
    async_import_statistics(
        hass,
        {
            "mean_type": StatisticMeanType.ARITHMETIC,
            "has_sum": False,
            "name": None,
            "source": "recorder",
            "statistic_id": "sensor.hp_cop",
            "unit_class": None,
            "unit_of_measurement": None,
        },
        [{"start": start, "mean": value} for start, value in cop.items()],
    )
    await async_wait_recording_done(hass)
    hass.states.async_set("sensor.outdoor", "0")
    entry = await _setup(
        hass, client, AI_TASK | {CONF_EM_AI_WEATHER_ENTITY: ""} | PRICES
    )
    tariff = entry.runtime_data.tariff
    tariff.import_slots = [PriceSlot(hour, hour + timedelta(hours=1), 0.25)]
    for cb in list(tariff._callbacks):
        cb()
    await hass.async_block_till_done()

    heat_pump = _preview(hass, entry).attributes["heat_pump"]
    model = heat_pump["model"]
    assert model["basis"] == "heat"
    assert model["w_per_degree"] == 100
    assert model["cop"]["at_0"] == 3
    assert heat_pump["levels"][0]["usage"] == [
        pytest.approx(100 * 20 / 3 / 1000, abs=1e-3)
    ]


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_preview_without_a_target_leaves_heating_out(
    hass: HomeAssistant, client, aioclient_mock
):
    """A thermostat that gives no target leaves the heat pump out of the
    preview, while the EV charger is still shown."""
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    hass.states.async_set("climate.heat_pump", "heat", {})
    entry = await _setup(
        hass, client, AI_TASK | {CONF_EM_AI_WEATHER_ENTITY: ""} | PRICES | EV
    )
    attrs = _preview(hass, entry).attributes
    assert "heat_pump" not in attrs
    assert "ev" in attrs
    assert attrs["hours"] == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_no_preview_without_prices(hass: HomeAssistant, client, aioclient_mock):
    """The preview sensor needs prices."""
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    entry = await _setup(hass, client, AI_TASK | {CONF_EM_AI_WEATHER_ENTITY: ""} | EV)
    assert _preview(hass, entry) is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_battery_follows_the_price_advice(
    hass: HomeAssistant, client, aioclient_mock
):
    """Without heat pump or EV charger the preview still shows the battery:
    by the price advice, the hours it charges from the grid and sells, with
    kWh, cost and earnings."""
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    entry = await _setup(
        hass,
        client,
        PRICES | {CONF_EM_TARIFF_GRID_CHARGE: True, CONF_EM_TARIFF_EXPORT: True},
    )
    tariff = entry.runtime_data.tariff
    tariff._battery_view = lambda: BatteryView(50, 10, 90, 10000, 4000, 4000, 1000)
    tariff.export_slots = [
        PriceSlot(HOUR + timedelta(hours=i), HOUR + timedelta(hours=i + 1), price)
        for i, price in enumerate([0.05, 0.05, 0.35, 0.10])
    ]
    _set_prices(entry, [0.30, 0.10, 0.40, 0.20])
    await hass.async_block_till_done()

    attrs = _preview(hass, entry).attributes
    assert "heat_pump" not in attrs
    assert "ev" not in attrs
    assert [hour["feed_in"] for hour in attrs["hours"]] == [0.05, 0.05, 0.35, 0.10]
    battery = attrs["battery"]
    assert battery["source"] == "advice"
    assert battery["acted_on"] is False
    assert battery["grid_charge"] is True
    assert battery["hours"] == [
        {"index": 1, "action": "charge", "kwh": 4.0, "amount": 0.4},
        {"index": 2, "action": "export", "kwh": 4.0, "amount": 1.4},
    ]
    assert battery["net"] == 1.0
    # Without a battery to look at, the advice has nothing to schedule.
    tariff._battery_view = lambda: None
    assert tariff.battery_schedule() == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_battery_follows_the_ai_plan(hass: HomeAssistant, client, aioclient_mock):
    """While the Energy Manager follows the AI plan, the battery's grid
    charging and selling come from the plan's charge and discharge slots,
    as far as the price settings allow them."""
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    entry = await _setup(
        hass,
        client,
        PRICES
        | {
            CONF_EM_AI_ENABLED: True,
            CONF_EM_TARIFF_GRID_CHARGE: True,
            CONF_EM_TARIFF_EXPORT: True,
        },
    )
    planner = entry.runtime_data.ai_planner
    hour = timedelta(hours=1)
    planner.plan = Plan(
        NOW,
        (
            PlanSlot(HOUR, HOUR + hour, BatteryAction.CHARGE, 2000),
            PlanSlot(HOUR + hour, HOUR + 2 * hour, BatteryAction.DISCHARGE),
            PlanSlot(HOUR + 2 * hour, HOUR + 3 * hour, BatteryAction.HOLD),
            # No price for this hour.
            PlanSlot(HOUR + 5 * hour, HOUR + 6 * hour, BatteryAction.CHARGE),
        ),
    )
    tariff = entry.runtime_data.tariff
    tariff.export_slots = [
        PriceSlot(HOUR + hour, HOUR + 2 * hour, 0.3),
    ]
    await hass.services.async_call(
        "switch",
        "turn_on",
        {"entity_id": _entity(hass, entry, "switch", "ai_follow_plan")},
        blocking=True,
    )
    with patch.object(
        entry.runtime_data.engine,
        "battery_view",
        return_value=BatteryView(50, 10, 90, 10000, 3000, 2500, 1000),
    ):
        _set_prices(entry, [0.10, 0.40, 0.20])
        await hass.async_block_till_done()

    battery = _preview(hass, entry).attributes["battery"]
    assert battery["source"] == "ai_plan"
    assert battery["acted_on"] is True
    assert battery["hours"] == [
        {"index": 0, "action": "charge", "kwh": 2.0, "amount": 0.2},
        {"index": 1, "action": "export", "kwh": 2.5, "amount": 0.75},
    ]


@pytest.mark.asyncio
async def test_card_is_served_once_where_the_frontend_runs(hass: HomeAssistant):
    """The card's JavaScript is served and loaded on every dashboard page,
    once, and only where Home Assistant runs its frontend."""
    # The test instance runs no web server.
    assert await card.async_register_card(hass) is False

    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    assert await card.async_register_card(hass) is False  # no frontend
    hass.config.components.add("frontend")
    with patch(
        "homeassistant.components.frontend.add_extra_js_url"
    ) as add_extra_js_url:
        assert await card.async_register_card(hass) is True
        assert await card.async_register_card(hass) is True
    hass.http.async_register_static_paths.assert_awaited_once()
    (config,) = hass.http.async_register_static_paths.await_args.args[0]
    assert config.url_path == card.CARD_URL
    assert config.path == str(card.CARD_FILE)
    assert card.CARD_FILE.is_file()
    add_extra_js_url.assert_called_once()
    url = add_extra_js_url.call_args.args[1]
    assert url.startswith(f"{card.CARD_URL}?v=")


@pytest.mark.asyncio
async def test_panel_is_added_once_and_removed_with_the_last_sensor(
    hass: HomeAssistant,
):
    """The Energy Manager page comes with the first preview sensor and goes
    with the last; without the card served there is none."""
    with (
        patch(
            "homeassistant.components.panel_custom.async_register_panel"
        ) as register_panel,
        patch("homeassistant.components.frontend.async_remove_panel") as remove,
    ):
        await card.async_show_panel(hass, "sensor.a")
        register_panel.assert_not_called()

        hass.data[card.DATA_CARD_REGISTERED] = "/card.js?v=1"
        await card.async_show_panel(hass, "sensor.a")
        await card.async_show_panel(hass, "sensor.b")
        register_panel.assert_awaited_once()

        card.hide_panel(hass, "sensor.unknown")
        card.hide_panel(hass, "sensor.a")
        remove.assert_not_called()
        card.hide_panel(hass, "sensor.b")
        remove.assert_called_once()


def test_card_defines_the_element_the_sensor_names():
    """The shipped card defines the custom element the sensor points the
    card picker to."""
    source = card.CARD_FILE.read_text(encoding="utf-8")
    assert f'const CARD = "{card.CARD_ELEMENT}";' in source
    assert f'const PANEL = "{card.PANEL_ELEMENT}";' in source


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_ev_preview_prices_the_charge_the_car_needs(
    hass: HomeAssistant, client, aioclient_mock
):
    """With the car's charge level and battery capacity the EV preview holds
    the charge it needs up to the target charge level, the cheapest hours to
    charge it in, and what that costs against charging straight away. It
    follows the car's charge level and the target as they change."""
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    hass.states.async_set("sensor.car_soc", "40", {"unit_of_measurement": "%"})
    entry = await _setup(
        hass,
        client,
        EV
        | PRICES
        | {CONF_EM_EV_CAR_SOC_ENTITY: "sensor.car_soc", CONF_EM_EV_CAR_CAPACITY: 60},
    )
    _set_prices(entry, [0.40, 0.20, 0.10, 0.30])
    await hass.async_block_till_done()

    target = _entity(hass, entry, "number", "ev_target_soc")
    car = _preview(hass, entry).attributes["ev"]["car"]
    # 60 kWh x 80% - 24 kWh = 24 kWh into the car, 26.7 kWh from the grid:
    # three hours at 11.04 kW, 8.9 kWh each.
    per_hour = 24 / 0.9 / 3
    assert car == {
        "target_entity": target,
        "capacity_kwh": 60.0,
        "level_kwh": 24.0,
        "soc": 40,
        "target": 80,
        "need_kwh": 24.0,
        "grid_kwh": 26.7,
        "window": {
            "hours": 3,
            "start": 1,
            "average": 0.2,
            "kwh": 26.7,
            "fits": True,
            "cost": round(per_hour * 0.6, 2),
            "now_cost": round(per_hour * 0.7, 2),
            "saving": round(per_hour * 0.1, 2),
        },
    }

    hass.states.async_set("sensor.car_soc", "30", {"unit_of_measurement": "kWh"})
    await hass.async_block_till_done()
    car = _preview(hass, entry).attributes["ev"]["car"]
    assert car["need_kwh"] == 18.0
    assert car["window"]["hours"] == 2

    await hass.services.async_call(
        "number", "set_value", {"entity_id": target, "value": 50}, blocking=True
    )
    await hass.async_block_till_done()
    car = _preview(hass, entry).attributes["ev"]["car"]
    assert car["need_kwh"] == 0
    assert car["window"] is None

    for value, unit in (("unknown", "%"), ("50", "mi")):
        hass.states.async_set("sensor.car_soc", value, {"unit_of_measurement": unit})
        await hass.async_block_till_done()
        assert "car" not in _preview(hass, entry).attributes["ev"]
    hass.states.async_remove("sensor.car_soc")
    await hass.async_block_till_done()
    assert "car" not in _preview(hass, entry).attributes["ev"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_ev_preview_shows_the_charge_by_ready_time(
    hass: HomeAssistant, client, aioclient_mock
):
    """The EV preview holds Charge by ready time: its switch and hour, the
    ready time, whether a car is connected, and the cheapest hours it
    charges in before the ready time, following the switch."""
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    hass.states.async_set("sensor.car_soc", "70", {"unit_of_measurement": "%"})
    hass.states.async_set("binary_sensor.car", "on")
    entry = await _setup(
        hass,
        client,
        EV
        | PRICES
        | {
            CONF_EM_EV_CAR_SOC_ENTITY: "sensor.car_soc",
            CONF_EM_EV_CAR_CAPACITY: 60,
            CONF_EM_EV_CONNECTED_ENTITY: "binary_sensor.car",
        },
    )
    _set_prices(entry, [0.40, 0.20, 0.10, 0.30])
    await hass.async_block_till_done()

    switch = _entity(hass, entry, "switch", "ev_ready_by_enabled")
    ready = _preview(hass, entry).attributes["ev"]["ready_by"]
    assert ready == {
        "switch_entity": switch,
        "ready_entity": _entity(hass, entry, "number", "ev_ready_by"),
        "enabled": False,
        "ready": "2026-12-08T07:00:00+01:00",
        "connected": True,
        "source": "prices",
        "schedule": None,
        "charge_hours": [],
    }

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": switch}, blocking=True
    )
    await hass.async_block_till_done()
    ready = _preview(hass, entry).attributes["ev"]["ready_by"]
    # 6 kWh into the car, 6.7 kWh from the grid: in the 0.10 hour.
    assert ready["enabled"] is True
    assert ready["charge_hours"] == [2]
    assert ready["schedule"]["planned_kwh"] == pytest.approx(6.67, abs=0.01)
    assert ready["schedule"]["cost"] == pytest.approx(0.67, abs=0.01)

    hass.states.async_set("binary_sensor.car", "off")
    await hass.async_block_till_done()
    ready = _preview(hass, entry).attributes["ev"]["ready_by"]
    assert ready["connected"] is False
    assert ready["schedule"] is None
