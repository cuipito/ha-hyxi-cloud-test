"""Integration tests for the Energy Manager's dynamic prices: the supplier
and price-source options, the TariffManager's sources and the price entities."""

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant import data_entry_flow
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.hyxi_cloud_dev import tariff_manager
from custom_components.hyxi_cloud_dev.const import (
    CONF_EM_DRY_RUN,
    CONF_EM_ENABLED,
    CONF_EM_INVERTER_SN,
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
    DOMAIN,
    EM_TARIFF_OPTION_KEYS,
    ENTSOE_AREA_NL,
    device_unique_id,
)
from custom_components.hyxi_cloud_dev.tariff import PriceSource, PriceStatus
from custom_components.hyxi_cloud_dev.tariff_manager import TariffManager
from tests.integration.entries import cloud_entry, lookup_entity_id, serve_devices

HYBRID = {
    "device_name": "Inverter",
    "model": "HYX-H10K-HT",
    "device_type_code": "HYBRID_INVERTER",
    "metrics": {"batSoc": "50", "batCap": "10"},
}
EM_OPTIONS = {
    "enable_battery_control": True,
    CONF_EM_ENABLED: True,
    CONF_EM_INVERTER_SN: "SN_HYB",
    CONF_EM_P1_ENTITY: "sensor.p1_meter",
    CONF_EM_DRY_RUN: True,
}
COSTS = {
    CONF_EM_TARIFF_MARKUP: 0.02,
    CONF_EM_TARIFF_ENERGY_TAX: 0.1,
    CONF_EM_TARIFF_VAT: 21,
    CONF_EM_TARIFF_FEED_IN_ADJUST: -0.01,
    CONF_EM_TARIFF_EFFICIENCY: 85,
    CONF_EM_TARIFF_WEAR_COST: 0.0,
    CONF_EM_TARIFF_GRID_CHARGE: False,
    CONF_EM_TARIFF_EXPORT: False,
}
# 14:05 in Amsterdam: tomorrow's prices are due.
NOW = datetime(2026, 12, 7, 13, 5, tzinfo=dt_util.UTC)


@pytest.fixture
async def amsterdam(hass: HomeAssistant, freezer):
    """Run in Amsterdam time, frozen at NOW."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    freezer.move_to(NOW)


def _local_day(day_offset: int = 0) -> datetime:
    local = dt_util.as_local(NOW).replace(hour=0, minute=0, second=0, microsecond=0)
    return local + timedelta(days=day_offset)


def _quarters(day_offset: int, price_of) -> list[tuple[datetime, float]]:
    start = _local_day(day_offset)
    return [(start + timedelta(minutes=15 * i), price_of(i)) for i in range(96)]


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


def _state(hass: HomeAssistant, entry, key: str):
    entity_id = lookup_entity_id(hass, entry, "sensor", "SN_HYB", f"em_{key}")
    assert entity_id is not None
    return hass.states.get(entity_id)


# ── Options flow ─────────────────────────────────────────────────────────


@pytest.fixture
def offline_sources(aioclient_mock: AiohttpClientMocker):
    """Every price source answers with a server error."""
    for url in (
        tariff_manager.ENEVER_URL.format(day="vandaag"),
        tariff_manager.ENEVER_URL.format(day="morgen"),
        tariff_manager.ENERGYZERO_URL,
        tariff_manager.ENTSOE_URL,
    ):
        aioclient_mock.get(url, status=500)


async def _open_energy_manager(hass: HomeAssistant, entry) -> dict:
    form = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(
        form["flow_id"], {"enable_energy_manager": True}
    )
    assert form["step_id"] == "energy_manager"
    return form


def _suggested(form: dict, field: str):
    return next(
        (key.description or {}).get("suggested_value")
        for key in form["data_schema"].schema
        if key == field
    )


async def _choose_supplier(hass: HomeAssistant, form: dict, supplier: str) -> dict:
    return await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            CONF_EM_P1_ENTITY: "sensor.p1_meter",
            CONF_EM_INVERTER_SN: "SN_HYB",
            CONF_EM_DRY_RUN: True,
            CONF_EM_TARIFF_SUPPLIER: supplier,
        },
    )


async def _submit_costs(hass: HomeAssistant, form: dict, **extra) -> dict:
    assert form["step_id"] == "em_tariff_costs"
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {**COSTS, **extra}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    return result


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "offline_sources")
async def test_supplier_with_an_integration_warns_and_takes_its_sensor(
    hass: HomeAssistant, client
):
    """Picking a supplier offers its sources with the integration first and
    names the integration to install; the Energy dashboard's price sensors
    are suggested; a missing sensor is refused, an existing one is saved
    with the costs, and no API key is kept."""
    entry = await _setup(hass, client, {CONF_EM_TARIFF_API_KEY: "old"})
    hass.states.async_set("sensor.frank_price", "0.25")

    with patch(
        "custom_components.hyxi_cloud_dev.energy_dashboard.async_suggestions",
        return_value={
            CONF_EM_TARIFF_PRICE_ENTITY: "sensor.frank_price",
            CONF_EM_TARIFF_FEED_IN_ENTITY: "sensor.frank_feed_in",
        },
    ):
        menu = await _choose_supplier(
            hass, await _open_energy_manager(hass, entry), "frank"
        )
    assert menu["type"] == data_entry_flow.FlowResultType.MENU
    assert menu["menu_options"] == [
        "em_tariff_integration",
        "em_tariff_enever",
        "em_tariff_day_ahead",
        "em_tariff_entsoe",
        "go_back",
    ]
    assert (
        "home-assistant-frank-energie"
        in menu["description_placeholders"]["integrations"]
    )

    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "em_tariff_integration"}
    )
    assert form["step_id"] == "em_tariff_integration"
    assert _suggested(form, CONF_EM_TARIFF_PRICE_ENTITY) == "sensor.frank_price"
    form = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_EM_TARIFF_PRICE_ENTITY: "sensor.not_installed"}
    )
    assert form["errors"] == {"base": "price_entity_missing"}
    form = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_EM_TARIFF_PRICE_ENTITY: "sensor.frank_price"}
    )
    assert _suggested(form, CONF_EM_TARIFF_FEED_IN_ENTITY) == "sensor.frank_feed_in"
    await _submit_costs(hass, form)

    assert entry.options[CONF_EM_TARIFF_SOURCE] == PriceSource.INTEGRATION
    assert entry.options[CONF_EM_TARIFF_PRICE_ENTITY] == "sensor.frank_price"
    assert CONF_EM_TARIFF_API_KEY not in entry.options
    assert entry.runtime_data.tariff.source is PriceSource.INTEGRATION


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "offline_sources")
async def test_supplier_without_enever_code_uses_entsoe_with_a_token(
    hass: HomeAssistant, client
):
    """A supplier Enever doesn't list isn't offered Enever; ENTSO-E asks for
    a token, refuses an empty one, and keeps the token and bidding zone."""
    entry = await _setup(hass, client, {CONF_EM_TARIFF_PRICE_ENTITY: "sensor.x"})
    menu = await _choose_supplier(
        hass, await _open_energy_manager(hass, entry), "greenchoice"
    )
    assert "em_tariff_enever" not in menu["menu_options"]

    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "em_tariff_entsoe"}
    )
    form = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {CONF_EM_TARIFF_API_KEY: "  ", CONF_EM_TARIFF_AREA: ENTSOE_AREA_NL},
    )
    assert form["errors"] == {"base": "api_key_required"}
    form = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {CONF_EM_TARIFF_API_KEY: " token ", CONF_EM_TARIFF_AREA: "10YBE----------2"},
    )
    await _submit_costs(hass, form)

    assert entry.options[CONF_EM_TARIFF_SOURCE] == PriceSource.ENTSOE
    assert entry.options[CONF_EM_TARIFF_API_KEY] == "token"
    assert entry.options[CONF_EM_TARIFF_AREA] == "10YBE----------2"
    assert CONF_EM_TARIFF_PRICE_ENTITY not in entry.options


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "offline_sources")
async def test_enever_and_day_ahead_sources_and_the_feed_in_sensor(
    hass: HomeAssistant, client
):
    """Enever keeps its token and drops the ENTSO-E zone; a chosen feed-in
    sensor is kept and clearing it removes it; the day-ahead source asks
    nothing but the costs and drops the token."""
    entry = await _setup(hass, client, {CONF_EM_TARIFF_AREA: ENTSOE_AREA_NL})
    hass.states.async_set("sensor.feed_in", "0.05")

    menu = await _choose_supplier(
        hass, await _open_energy_manager(hass, entry), "zonneplan"
    )
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "em_tariff_enever"}
    )
    form = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_EM_TARIFF_API_KEY: "enever-token"}
    )
    await _submit_costs(hass, form, **{CONF_EM_TARIFF_FEED_IN_ENTITY: "sensor.feed_in"})
    assert entry.options[CONF_EM_TARIFF_SOURCE] == PriceSource.ENEVER
    assert entry.options[CONF_EM_TARIFF_FEED_IN_ENTITY] == "sensor.feed_in"
    assert CONF_EM_TARIFF_AREA not in entry.options

    menu = await _choose_supplier(
        hass, await _open_energy_manager(hass, entry), "zonneplan"
    )
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "em_tariff_day_ahead"}
    )
    await _submit_costs(hass, form)
    assert entry.options[CONF_EM_TARIFF_SOURCE] == PriceSource.DAY_AHEAD
    assert CONF_EM_TARIFF_FEED_IN_ENTITY not in entry.options
    assert CONF_EM_TARIFF_API_KEY not in entry.options


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "offline_sources")
async def test_no_dynamic_prices_removes_the_price_settings(
    hass: HomeAssistant, client
):
    """Choosing no dynamic prices saves the Energy Manager at once and removes
    every price setting, so no price entities are made."""
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "frank",
            CONF_EM_TARIFF_SOURCE: PriceSource.DAY_AHEAD.value,
            **COSTS,
        },
    )
    assert entry.runtime_data.tariff is not None
    result = await _choose_supplier(
        hass, await _open_energy_manager(hass, entry), "none"
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert not set(EM_TARIFF_OPTION_KEYS) & set(entry.options)
    assert entry.runtime_data.tariff is None
    assert (
        lookup_entity_id(hass, entry, "sensor", "SN_HYB", "em_electricity_price")
        is not None  # left in the registry, but no longer provided
    )


# ── Sources ──────────────────────────────────────────────────────────────


def _energyzero_payload(day_offset: int, price_of) -> dict:
    return {
        "base": [
            {
                "start": start.isoformat(),
                "end": (start + timedelta(minutes=15)).isoformat(),
                "price": {"value": str(price)},
            }
            for start, price in _quarters(day_offset, price_of)
        ]
    }


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam", "offline_sources")
async def test_the_old_price_advice_sensor_is_removed(hass: HomeAssistant, client):
    """A Price Advice sensor from before is taken out of the registry at
    setup; the planner plans with the prices itself."""
    entry = cloud_entry(hass)
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        device_unique_id(entry, "SN_HYB", "em_price_advice"),
        config_entry=entry,
    )
    hass.config_entries.async_update_entry(
        entry,
        options={
            **EM_OPTIONS,
            CONF_EM_TARIFF_SUPPLIER: "other",
            CONF_EM_TARIFF_SOURCE: PriceSource.DAY_AHEAD.value,
        },
    )
    serve_devices(client, {"SN_HYB": HYBRID})
    with patch(
        "custom_components.hyxi_cloud_dev.const.CLOUD_BATTERY_CONTROL_SUPPORTED", True
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert lookup_entity_id(hass, entry, "sensor", "SN_HYB", "em_electricity_price")
    assert lookup_entity_id(hass, entry, "sensor", "SN_HYB", "em_price_advice") is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_day_ahead_prices_feed_the_price_entities(
    hass: HomeAssistant, client, aioclient_mock: AiohttpClientMocker
):
    """EnergyZero's public market prices for today and tomorrow become
    all-in import prices and feed-in prices."""
    today = dt_util.as_local(NOW).strftime("%d-%m-%Y")
    tomorrow = (dt_util.as_local(NOW) + timedelta(days=1)).strftime("%d-%m-%Y")
    aioclient_mock.get(
        tariff_manager.ENERGYZERO_URL,
        params={
            "energyType": "ENERGY_TYPE_ELECTRICITY",
            "date": today,
            "interval": "INTERVAL_QUARTER",
        },
        json=_energyzero_payload(0, lambda i: 0.10),
    )
    aioclient_mock.get(
        tariff_manager.ENERGYZERO_URL,
        params={
            "energyType": "ENERGY_TYPE_ELECTRICITY",
            "date": tomorrow,
            "interval": "INTERVAL_QUARTER",
        },
        json=_energyzero_payload(1, lambda i: 0.20),
    )
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "eneco",
            CONF_EM_TARIFF_SOURCE: PriceSource.DAY_AHEAD.value,
            **COSTS,
        },
    )

    price = _state(hass, entry, "electricity_price")
    assert float(price.state) == pytest.approx((0.10 + 0.02 + 0.1) * 1.21)
    assert price.attributes["unit_of_measurement"] == "EUR/kWh"
    assert price.attributes["supplier"] == "Eneco"
    assert price.attributes["source"] == "day_ahead"
    assert price.attributes["today_max"] == pytest.approx(0.2662)
    # From now to the end of tomorrow.
    assert len(price.attributes["prices"]) == 96 - 56 + 96
    feed_in = _state(hass, entry, "feed_in_price")
    assert float(feed_in.state) == pytest.approx(0.09)
    # The price advice is gone: the planner plans with the prices.
    assert lookup_entity_id(hass, entry, "sensor", "SN_HYB", "em_price_advice") is None
    assert aioclient_mock.call_count == 2

    # Nothing missing: the next tick fetches nothing.
    entry.runtime_data.tariff._tick(NOW + timedelta(minutes=1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 2


def _enever_payload(day_offset: int, code: str, price: float, minutes: int) -> dict:
    start = _local_day(day_offset)
    return {
        "status": "true",
        "data": [
            {
                "datum": (start + timedelta(minutes=minutes * i)).isoformat(),
                f"prijs{code}": str(price),
                "prijs": "0.01",
            }
            for i in range(24 * 60 // minutes)
        ],
    }


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
@pytest.mark.parametrize("enever", [("zonneplan", "ZP", 15), ("vandebron", "VDB", 60)])
async def test_enever_reads_the_suppliers_all_in_prices(
    hass: HomeAssistant, client, aioclient_mock: AiohttpClientMocker, enever
):
    """Enever's today and tomorrow feeds give the supplier's all-in prices,
    per quarter hour for suppliers priced per quarter hour."""
    supplier, code, minutes = enever
    for name, offset, price in (("vandaag", 0, 0.25), ("morgen", 1, 0.30)):
        aioclient_mock.get(
            tariff_manager.ENEVER_URL.format(day=name),
            json=_enever_payload(offset, code, price, minutes),
        )
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: supplier,
            CONF_EM_TARIFF_SOURCE: PriceSource.ENEVER.value,
            CONF_EM_TARIFF_API_KEY: "secret-token",
        },
    )
    assert float(_state(hass, entry, "electricity_price").state) == 0.25
    requests = [str(call[1]) for call in aioclient_mock.mock_calls]
    assert len(requests) == 2
    assert all("token=secret-token" in url for url in requests)
    assert all(f"resolution={minutes}" in url for url in requests)


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_entsoe_day_ahead_prices(
    hass: HomeAssistant, client, aioclient_mock: AiohttpClientMocker
):
    """ENTSO-E's market document for the bidding zone gives the day's prices,
    asked per local day in UTC."""
    start = dt_util.as_utc(_local_day())
    xml = f"""<Publication_MarketDocument><TimeSeries><Period>
      <timeInterval><start>{start:%Y-%m-%dT%H:%MZ}</start>
      <end>{start + timedelta(days=1):%Y-%m-%dT%H:%MZ}</end></timeInterval>
      <resolution>PT60M</resolution>
      <Point><position>1</position><price.amount>120</price.amount></Point>
    </Period></TimeSeries></Publication_MarketDocument>"""
    aioclient_mock.get(tariff_manager.ENTSOE_URL, text=xml)
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "other",
            CONF_EM_TARIFF_SOURCE: PriceSource.ENTSOE.value,
            CONF_EM_TARIFF_API_KEY: "tok",
        },
    )
    assert float(_state(hass, entry, "electricity_price").state) == 0.12
    url = str(aioclient_mock.mock_calls[0][1])
    assert "in_Domain=10YNL----------L" in url
    assert f"periodStart={start:%Y%m%d%H%M}" in url


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_a_failed_fetch_waits_before_trying_again(
    hass: HomeAssistant, client, aioclient_mock: AiohttpClientMocker, caplog
):
    """A failing source leaves the prices unknown, logs a warning without the
    token, and isn't asked again until the retry wait is over."""
    aioclient_mock.get(tariff_manager.ENEVER_URL.format(day="vandaag"), status=500)
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "frank",
            CONF_EM_TARIFF_SOURCE: PriceSource.ENEVER.value,
            CONF_EM_TARIFF_API_KEY: "secret-token",
        },
    )
    assert _state(hass, entry, "electricity_price").state == "unknown"
    assert "fetching enever prices failed" in caplog.text
    assert "secret-token" not in caplog.text
    calls = aioclient_mock.call_count

    manager = entry.runtime_data.tariff
    manager._tick(NOW + timedelta(minutes=30))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == calls
    manager._tick(NOW + timedelta(hours=2))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count > calls


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_integration_sensor_attributes_state_and_feed_in(
    hass: HomeAssistant, client
):
    """An integration's price list in its attributes is read with the unit's
    scale; the feed-in sensor's prices replace the derived ones."""
    attributes = {
        "unit_of_measurement": "ct/kWh",
        "prices": [
            {"from": start.isoformat(), "price": price}
            for start, price in _quarters(0, lambda i: 30.0)
        ],
    }
    hass.states.async_set("sensor.supplier_price", "31", attributes)
    hass.states.async_set("sensor.feed_in", "0.07")
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "frank",
            CONF_EM_TARIFF_SOURCE: PriceSource.INTEGRATION.value,
            CONF_EM_TARIFF_PRICE_ENTITY: "sensor.supplier_price",
            CONF_EM_TARIFF_FEED_IN_ENTITY: "sensor.feed_in",
        },
    )
    assert float(_state(hass, entry, "electricity_price").state) == 0.3
    assert float(_state(hass, entry, "feed_in_price").state) == 0.07


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_integration_sensor_state_only_and_platform_scale(
    hass: HomeAssistant, client
):
    """A sensor without a price list gives the current quarter hour's price
    from its state, scaled by its integration where that publishes in other
    units; an unavailable feed-in sensor gives no feed-in price."""
    registry = er.async_get(hass)
    other = MockConfigEntry(domain="zonneplan_one")
    other.add_to_hass(hass)
    sensor = registry.async_get_or_create(
        "sensor", "zonneplan_one", "price", config_entry=other
    )
    hass.states.async_set(sensor.entity_id, "2500000")
    hass.states.async_set("sensor.feed_in", "unavailable")
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "zonneplan",
            CONF_EM_TARIFF_SOURCE: PriceSource.INTEGRATION.value,
            CONF_EM_TARIFF_PRICE_ENTITY: sensor.entity_id,
            CONF_EM_TARIFF_FEED_IN_ENTITY: "sensor.feed_in",
        },
    )
    assert float(_state(hass, entry, "electricity_price").state) == 0.25
    assert _state(hass, entry, "feed_in_price").state == "unknown"
    price = _state(hass, entry, "electricity_price")
    assert len(price.attributes["prices"]) == 1


async def _price_action_entry(hass: HomeAssistant, platform: str) -> str:
    other = MockConfigEntry(domain=platform)
    other.add_to_hass(hass)
    sensor = er.async_get(hass).async_get_or_create(
        "sensor", platform, "price", config_entry=other
    )
    hass.states.async_set(sensor.entity_id, "0.3")
    return sensor.entity_id


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_integration_price_action_fills_today_and_tomorrow(
    hass: HomeAssistant, client
):
    """For an integration with a price action, the action is asked per day
    with the sensor's config entry, and its list fills the prices."""
    calls: list[ServiceCall] = []

    async def get_prices(call: ServiceCall):
        calls.append(call)
        day = datetime.fromisoformat(call.data["start"]).date()
        offset = (day - dt_util.as_local(NOW).date()).days
        return {
            "prices": [
                {
                    "start": start.isoformat(),
                    "end": (start + timedelta(minutes=15)).isoformat(),
                    "timestamp": start.isoformat(),
                    "price": 0.2 + offset / 10,
                }
                for start, _ in _quarters(offset, lambda i: 0)
            ]
        }

    hass.services.async_register(
        "energyzero",
        "get_energy_prices",
        get_prices,
        supports_response=SupportsResponse.ONLY,
    )
    entity_id = await _price_action_entry(hass, "energyzero")
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "anwb",
            CONF_EM_TARIFF_SOURCE: PriceSource.INTEGRATION.value,
            CONF_EM_TARIFF_PRICE_ENTITY: entity_id,
        },
    )
    assert [call.data["start"] for call in calls] == [
        _local_day(0).date().isoformat(),
        _local_day(1).date().isoformat(),
    ]
    assert calls[0].data["price_type"] == "all_in"
    assert calls[0].data["config_entry"]
    price = _state(hass, entry, "electricity_price")
    assert float(price.state) == 0.2
    assert price.attributes["prices"][-1]["price"] == 0.3


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_tibber_price_action_takes_a_datetime_range(hass: HomeAssistant, client):
    """Tibber's action takes no config entry and a start and end datetime."""
    calls: list[ServiceCall] = []

    async def get_prices(call: ServiceCall):
        calls.append(call)
        start = datetime.fromisoformat(call.data["start"])
        return {"prices": {"Home": [{"start_time": start.isoformat(), "price": 0.31}]}}

    hass.services.async_register(
        "tibber", "get_prices", get_prices, supports_response=SupportsResponse.ONLY
    )
    entity_id = await _price_action_entry(hass, "tibber")
    await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "tibber",
            CONF_EM_TARIFF_SOURCE: PriceSource.INTEGRATION.value,
            CONF_EM_TARIFF_PRICE_ENTITY: entity_id,
        },
    )
    assert "config_entry" not in calls[0].data
    assert calls[0].data["end"] == (_local_day(1)).isoformat()


# ── Manager details ──────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.usefixtures("amsterdam")
async def test_manager_without_a_price_entity(
    hass: HomeAssistant,
):
    """An unknown supplier is treated as Other; stopping twice and
    unregistering an unknown callback are harmless; asking an action with no
    price entity gives nothing."""
    manager = TariffManager(
        hass,
        {
            CONF_EM_TARIFF_SUPPLIER: "gone",
            CONF_EM_TARIFF_SOURCE: PriceSource.INTEGRATION.value,
        },
    )
    assert manager.supplier.key == "other"
    manager.start()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert manager.current_price() is None
    assert "today_min" not in manager.price_attributes()
    assert await manager._call_action(_local_day().date()) == []
    manager.unregister_update_callback(lambda: None)
    manager.stop()
    manager.stop()


# ── The Enever integration and why a price is unknown ───────────────────


def _enever_sensor(hass: HomeAssistant, code: str = "BE") -> str:
    """An Enever integration price sensor as that integration writes it:
    datetimes under "time", tomorrow's list None until it is out."""
    other = MockConfigEntry(domain="enever")
    other.add_to_hass(hass)
    sensor = er.async_get(hass).async_get_or_create(
        "sensor", "enever", f"{other.entry_id}_electricity_{code}", config_entry=other
    )
    hass.states.async_set(
        sensor.entity_id,
        "0.34",
        {
            "unit_of_measurement": "EUR/kWh",
            "device_class": "monetary",
            "state_class": "total",
            "today_average": 0.315,
            "tomorrow_average": None,
            "prices_today": [
                {
                    "time": _local_day() + timedelta(hours=hour),
                    "price": 0.2 + hour / 100,
                }
                for hour in range(24)
            ],
            "prices_tomorrow": None,
            "today_lastrequest": NOW,
        },
    )
    return sensor.entity_id


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "offline_sources")
async def test_the_enever_integrations_sensor_is_suggested(hass: HomeAssistant, client):
    """With the Enever integration installed, its sensor for the supplier
    is suggested on the price sensor page; a supplier without an Enever
    sensor, or that Enever doesn't list, gets no suggestion."""
    entity_id = _enever_sensor(hass)
    entry = await _setup(hass, client, {})
    for supplier, suggested in (
        ("budget", entity_id),
        ("vandebron", None),
        ("greenchoice", None),
    ):
        menu = await _choose_supplier(
            hass, await _open_energy_manager(hass, entry), supplier
        )
        form = await hass.config_entries.options.async_configure(
            menu["flow_id"], {"next_step_id": "em_tariff_integration"}
        )
        assert _suggested(form, CONF_EM_TARIFF_PRICE_ENTITY) == suggested
        hass.config_entries.options.async_abort(form["flow_id"])


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_the_enever_integrations_sensor_gives_the_prices(
    hass: HomeAssistant, client
):
    """The Enever integration's sensor gives today's hourly all-in prices,
    and the feed-in price follows them."""
    entity_id = _enever_sensor(hass)
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "budget",
            CONF_EM_TARIFF_SOURCE: PriceSource.INTEGRATION.value,
            CONF_EM_TARIFF_PRICE_ENTITY: entity_id,
        },
    )
    price = _state(hass, entry, "electricity_price")
    # 14:05 in Amsterdam: the 14:00 hour.
    assert float(price.state) == pytest.approx(0.34)
    assert price.attributes["status"] == "ok"
    assert price.attributes["price_entity"] == entity_id
    assert price.attributes["today_max"] == pytest.approx(0.43)
    assert len(price.attributes["prices"]) == 10
    feed_in = _state(hass, entry, "feed_in_price")
    assert float(feed_in.state) == pytest.approx(0.34)
    assert feed_in.attributes["status"] == "ok"


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_status_says_why_the_price_sensor_gives_no_price(
    hass: HomeAssistant, client, caplog
):
    """A price sensor that doesn't exist (yet) or has no state leaves the
    prices unknown and says so; once it has a price, the next minute reads
    it; a feed-in sensor's own trouble shows on the feed-in price."""
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "budget",
            CONF_EM_TARIFF_SOURCE: PriceSource.INTEGRATION.value,
            CONF_EM_TARIFF_PRICE_ENTITY: "sensor.enever_price",
            CONF_EM_TARIFF_FEED_IN_ENTITY: "sensor.feed_in",
        },
    )
    price = _state(hass, entry, "electricity_price")
    assert price.state == "unknown"
    assert price.attributes["status"] == "price_entity_missing"
    assert (
        "prices from integration (sensor.enever_price): price_entity_missing"
        in caplog.text
    )
    feed_in = _state(hass, entry, "feed_in_price")
    assert feed_in.attributes["status"] == "price_entity_missing"
    assert feed_in.attributes["feed_in_entity"] == "sensor.feed_in"

    manager = entry.runtime_data.tariff
    hass.states.async_set("sensor.enever_price", "unavailable")
    hass.states.async_set("sensor.feed_in", "unknown")
    manager._tick(NOW)
    assert manager.price_status() is PriceStatus.PRICE_ENTITY_UNAVAILABLE
    assert manager.feed_in_status() is PriceStatus.PRICE_ENTITY_UNAVAILABLE

    hass.states.async_set("sensor.enever_price", "no price")
    hass.states.async_set("sensor.feed_in", "none")
    manager._tick(NOW)
    assert manager.price_status() is PriceStatus.NO_PRICES
    assert manager.feed_in_status() is PriceStatus.NO_PRICES

    hass.states.async_set("sensor.enever_price", "0.3")
    hass.states.async_set("sensor.feed_in", "0.05")
    manager._tick(NOW)
    await hass.async_block_till_done()
    assert float(_state(hass, entry, "electricity_price").state) == 0.3
    assert manager.price_status() is PriceStatus.OK
    assert _state(hass, entry, "feed_in_price").attributes["status"] == "ok"
    logged = [
        record.getMessage()
        for record in caplog.records
        if record.name.endswith("tariff_manager")
    ]
    assert [line.split(": ")[1].split(",")[0] for line in logged] == [
        "price_entity_missing",
        "price_entity_unavailable",
        "no_prices",
        "ok",
    ]


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
@pytest.mark.parametrize(
    "case",
    [
        ({"status": "false", "data": "Token ongeldig", "code": "2"}, "invalid_token"),
        (
            {"status": "false", "data": "Limiet bereikt", "code": "6"},
            "token_limit_reached",
        ),
        ({"status": "true", "data": [], "code": "5"}, "no_prices"),
    ],
)
async def test_status_says_why_enever_gives_no_price(
    hass: HomeAssistant,
    client,
    aioclient_mock: AiohttpClientMocker,
    caplog,
    case: tuple[dict, str],
):
    """Enever refusing the token or its monthly limit, or a feed without
    prices, leaves the prices unknown and says why, without logging the
    token."""
    answer, status = case
    aioclient_mock.get(tariff_manager.ENEVER_URL.format(day="vandaag"), json=answer)
    aioclient_mock.get(tariff_manager.ENEVER_URL.format(day="morgen"), json=answer)
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "budget",
            CONF_EM_TARIFF_SOURCE: PriceSource.ENEVER.value,
            CONF_EM_TARIFF_API_KEY: "secret-token",
        },
    )
    price = _state(hass, entry, "electricity_price")
    assert price.state == "unknown"
    assert price.attributes["status"] == status
    assert "price_entity" not in price.attributes
    assert _state(hass, entry, "feed_in_price").attributes["status"] == status
    assert ("refused the price request" in caplog.text) == (status != "no_prices")
    assert "secret-token" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_status_while_fetching_and_after_a_failure(
    hass: HomeAssistant, client, aioclient_mock: AiohttpClientMocker
):
    """The status is waiting while a fetch runs and fetch_failed after one
    that failed."""
    aioclient_mock.get(tariff_manager.ENERGYZERO_URL, status=500)
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "other",
            CONF_EM_TARIFF_SOURCE: PriceSource.DAY_AHEAD.value,
        },
    )
    manager = entry.runtime_data.tariff
    assert manager.price_status() is PriceStatus.FETCH_FAILED
    manager._fetching = True
    assert manager.price_status() is PriceStatus.WAITING


def _has_back(form: dict) -> bool:
    return any(key == "go_back" for key in form["data_schema"].schema)


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "offline_sources")
async def test_every_page_after_the_first_can_go_back(hass: HomeAssistant, client):
    """Each Energy Manager page and menu goes back to the page before it,
    without saving the page it leaves, also with its fields left empty; the
    first page has no way back."""
    entry = await _setup(hass, client, {})
    configure = hass.config_entries.options.async_configure

    form = await _open_energy_manager(hass, entry)
    assert _has_back(form)
    first = await configure(form["flow_id"], {"go_back": True})
    assert first["step_id"] == "init"
    assert not _has_back(first)

    form = await configure(first["flow_id"], {"enable_energy_manager": True})
    menu = await _choose_supplier(hass, form, "frank")
    assert menu["menu_options"][-1] == "go_back"
    form = await configure(menu["flow_id"], {"next_step_id": "go_back"})
    assert form["step_id"] == "energy_manager"
    # The page shows what was entered on it before.
    assert _suggested(form, CONF_EM_P1_ENTITY) == "sensor.p1_meter"

    menu = await _choose_supplier(hass, form, "frank")
    form = await configure(menu["flow_id"], {"next_step_id": "em_tariff_integration"})
    form = await configure(form["flow_id"], {})
    assert form["errors"] == {"base": "price_entity_missing"}
    menu = await configure(form["flow_id"], {"go_back": True})
    assert menu["step_id"] == "em_tariff_source"

    form = await configure(menu["flow_id"], {"next_step_id": "em_tariff_enever"})
    menu = await configure(form["flow_id"], {"go_back": True})
    assert menu["step_id"] == "em_tariff_source"

    form = await configure(menu["flow_id"], {"next_step_id": "em_tariff_day_ahead"})
    assert form["step_id"] == "em_tariff_costs"
    menu = await configure(form["flow_id"], {**COSTS, "go_back": True})
    assert menu["step_id"] == "em_tariff_source"
    form = await configure(menu["flow_id"], {"next_step_id": "em_tariff_day_ahead"})
    await _submit_costs(hass, form)
    assert entry.options[CONF_EM_TARIFF_SOURCE] == PriceSource.DAY_AHEAD
    assert "go_back" not in entry.options


# ── Feed-in prices ───────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_enever_feed_in_follows_the_bare_market_price(
    hass: HomeAssistant, client, aioclient_mock: AiohttpClientMocker
):
    """With Enever's feed the import price is the supplier's all-in price and
    the feed-in price the feed's bare market price, times the feed-in share,
    plus the adjustment; the defaults count battery wear."""
    for name, offset in (("vandaag", 0), ("morgen", 1)):
        aioclient_mock.get(
            tariff_manager.ENEVER_URL.format(day=name),
            json=_enever_payload(offset, "BE", 0.30, 60),
        )
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "budget",
            CONF_EM_TARIFF_SOURCE: PriceSource.ENEVER.value,
            CONF_EM_TARIFF_API_KEY: "token",
            CONF_EM_TARIFF_FEED_IN_FACTOR: 200,
            CONF_EM_TARIFF_FEED_IN_ADJUST: -0.005,
        },
    )
    assert float(_state(hass, entry, "electricity_price").state) == 0.30
    feed_in = _state(hass, entry, "feed_in_price")
    assert float(feed_in.state) == pytest.approx(0.015)
    assert feed_in.attributes["basis"] == "market"
    assert feed_in.attributes["factor_pct"] == 200
    assert feed_in.attributes["net_metering_until"] is None
    assert entry.runtime_data.tariff.economics.wear_cost == 0.03
    assert entry.runtime_data.tariff.economics.efficiency == 0.85


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_feed_in_is_the_import_price_while_net_metering_lasts(
    hass: HomeAssistant, client, aioclient_mock: AiohttpClientMocker
):
    """Until the net-metering end date a kWh fed in is worth the import
    price, so the feed-in sensor shows no value of its own; the market
    formula takes over from that local midnight."""
    for name, offset in (("vandaag", 0), ("morgen", 1)):
        aioclient_mock.get(
            tariff_manager.ENEVER_URL.format(day=name),
            json=_enever_payload(offset, "BE", 0.30, 60),
        )
    tomorrow = _local_day(1)
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "budget",
            CONF_EM_TARIFF_SOURCE: PriceSource.ENEVER.value,
            CONF_EM_TARIFF_API_KEY: "token",
            CONF_EM_TARIFF_NET_METERING_UNTIL: tomorrow.date().isoformat(),
        },
    )
    feed_in = _state(hass, entry, "feed_in_price")
    assert feed_in.state == "unknown"
    assert feed_in.attributes["status"] == "net_metering"
    assert feed_in.attributes["basis"] == "net_metering"
    assert feed_in.attributes["market_basis"] == "market"
    assert feed_in.attributes["net_metering_until"] == (
        dt_util.as_utc(tomorrow).isoformat()
    )
    by_start = {
        datetime.fromisoformat(p["start"]): p["price"]
        for p in feed_in.attributes["prices"]
    }
    assert by_start[tomorrow - timedelta(hours=1)] == 0.3
    assert by_start[tomorrow] == 0.01
    manager = entry.runtime_data.tariff
    # The planner still gets the import price as the feed-in price.
    assert manager.current_feed_in_price() == 0.30
    assert not manager.feed_in_copies_import(tomorrow)
    assert manager.feed_in_status(tomorrow) is PriceStatus.OK


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_enever_integration_market_sensor_gives_the_feed_in_price(
    hass: HomeAssistant, client
):
    """With the Enever integration's supplier sensor as the price source, its
    market price sensor ("Beursprijs") next to it gives the feed-in price;
    without one the feed-in price follows the supplier's price."""
    entity_id = _enever_sensor(hass)
    supplier = er.async_get(hass).async_get(entity_id)
    market = er.async_get(hass).async_get_or_create(
        "sensor",
        "enever",
        f"{supplier.config_entry_id}_electricity_",
        config_entry=hass.config_entries.async_get_entry(supplier.config_entry_id),
    )
    hass.states.async_set(
        market.entity_id,
        "0.12",
        {
            "unit_of_measurement": "EUR/kWh",
            "prices_today": [
                {"time": _local_day() + timedelta(hours=hour), "price": 0.1}
                for hour in range(24)
            ],
        },
    )
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "budget",
            CONF_EM_TARIFF_SOURCE: PriceSource.INTEGRATION.value,
            CONF_EM_TARIFF_PRICE_ENTITY: entity_id,
        },
    )
    assert float(_state(hass, entry, "electricity_price").state) == 0.34
    feed_in = _state(hass, entry, "feed_in_price")
    # The hourly list wins over the state's quarter hour.
    assert float(feed_in.state) == 0.1
    assert feed_in.attributes["basis"] == "market"
    assert tariff_manager.enever_market_entity(hass, None) is None
    assert tariff_manager.enever_market_entity(hass, "sensor.not_there") is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "amsterdam")
async def test_market_price_integration_and_other_sources_basis(
    hass: HomeAssistant, client
):
    """A market price integration's sensor is the market price; a supplier
    sensor without a market price next to it is the source price."""
    other = MockConfigEntry(domain="nordpool")
    other.add_to_hass(hass)
    sensor = er.async_get(hass).async_get_or_create(
        "sensor", "nordpool", "nl_price", config_entry=other
    )
    hass.states.async_set(sensor.entity_id, "0.08")
    entry = await _setup(
        hass,
        client,
        {
            CONF_EM_TARIFF_SUPPLIER: "greenchoice",
            CONF_EM_TARIFF_SOURCE: PriceSource.INTEGRATION.value,
            CONF_EM_TARIFF_PRICE_ENTITY: sensor.entity_id,
            CONF_EM_TARIFF_FEED_IN_FACTOR: 50,
        },
    )
    feed_in = _state(hass, entry, "feed_in_price")
    assert float(feed_in.state) == pytest.approx(0.04)
    assert feed_in.attributes["basis"] == "market"

    hass.states.async_set("sensor.supplier", "0.3")
    manager = TariffManager(
        hass,
        {
            CONF_EM_TARIFF_SOURCE: PriceSource.INTEGRATION.value,
            CONF_EM_TARIFF_PRICE_ENTITY: "sensor.supplier",
        },
    )
    manager._tick(NOW)
    assert manager.current_feed_in_price(NOW) == 0.3
    assert manager.feed_in_attributes(NOW)["basis"] == "source"
    assert manager.feed_in.factor_pct == 100


@pytest.mark.asyncio
@pytest.mark.usefixtures("cloud_battery_control", "offline_sources")
async def test_prices_page_suggests_the_dutch_net_metering_end(
    hass: HomeAssistant, client
):
    """A Dutch supplier's prices page, never saved with the feed-in share,
    suggests the Dutch net-metering end date; the date and share are saved,
    and clearing the date removes it and stops the suggestion."""
    entry = await _setup(hass, client, {})

    async def costs_form(supplier: str) -> dict:
        menu = await _choose_supplier(
            hass, await _open_energy_manager(hass, entry), supplier
        )
        return await hass.config_entries.options.async_configure(
            menu["flow_id"], {"next_step_id": "em_tariff_day_ahead"}
        )

    form = await costs_form("other")
    assert _suggested(form, CONF_EM_TARIFF_NET_METERING_UNTIL) is None
    hass.config_entries.options.async_abort(form["flow_id"])

    form = await costs_form("budget")
    assert _suggested(form, CONF_EM_TARIFF_NET_METERING_UNTIL) == "2027-01-01"
    await _submit_costs(
        hass,
        form,
        **{
            CONF_EM_TARIFF_NET_METERING_UNTIL: "2027-01-01",
            CONF_EM_TARIFF_FEED_IN_FACTOR: 100,
        },
    )
    assert entry.options[CONF_EM_TARIFF_NET_METERING_UNTIL] == "2027-01-01"
    assert entry.options[CONF_EM_TARIFF_FEED_IN_FACTOR] == 100

    form = await costs_form("budget")
    await _submit_costs(hass, form)
    assert CONF_EM_TARIFF_NET_METERING_UNTIL not in entry.options
    form = await costs_form("budget")
    assert _suggested(form, CONF_EM_TARIFF_NET_METERING_UNTIL) is None
    hass.config_entries.options.async_abort(form["flow_id"])
