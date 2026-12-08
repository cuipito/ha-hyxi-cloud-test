"""Integration tests for the Energy Manager's dashboard card: serving its
JavaScript, and the Comfort and cost preview sensor it reads."""

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.hyxi_cloud_dev import card, tariff_manager
from custom_components.hyxi_cloud_dev.card_entities import REFRESH
from custom_components.hyxi_cloud_dev.const import (
    CONF_EM_AI_ENABLED,
    CONF_EM_AI_WEATHER_ENTITY,
    CONF_EM_EV_CURRENT_ENTITY,
    CONF_EM_EV_ENABLED,
    CONF_EM_EV_MAX_CURRENT,
    CONF_EM_EV_MIN_CURRENT,
    CONF_EM_EV_PHASES,
    CONF_EM_EV_POWER_ENTITY,
    CONF_EM_EV_SWITCH_ENTITY,
    CONF_EM_EV_VOLTAGE,
    CONF_EM_TARIFF_SOURCE,
    CONF_EM_TARIFF_SUPPLIER,
)
from custom_components.hyxi_cloud_dev.tariff import PriceSlot, PriceSource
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
    async_import_statistics(
        hass,
        {
            "mean_type": StatisticMeanType.ARITHMETIC,
            "has_sum": False,
            "name": None,
            "source": "recorder",
            "statistic_id": "sensor.hp_power",
            "unit_class": "power",
            "unit_of_measurement": "W",
        },
        [
            {"start": start, "mean": dt_util.as_local(start).hour * 100.0}
            for start in (hour - timedelta(hours=h) for h in range(1, 7 * 24))
        ],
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
    comfort = heat_pump["levels"][0]
    assert comfort["kwh"] == round(sum(expected), 1)
    assert comfort["cost"] == round(0.2 * sum(expected), 2)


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
@pytest.mark.parametrize(
    "options",
    [
        # No prices to show.
        AI_TASK | {CONF_EM_AI_WEATHER_ENTITY: ""} | EV,
        # Prices, but nothing the sliders steer.
        PRICES,
        PRICES | {CONF_EM_AI_ENABLED: True},
    ],
)
async def test_no_preview_without_prices_or_loads(
    hass: HomeAssistant, client, aioclient_mock, options
):
    """The preview sensor needs prices and a heat pump or an EV charger."""
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    entry = await _setup(hass, client, options)
    assert _preview(hass, entry) is None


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
