"""Reading dynamic electricity prices for the Energy Manager.

TariffManager reads prices from the source the user chose in the Energy
Manager's options (tariff.PriceSource): another integration's price sensor
(its attributes, or its price action where it has one), Enever's feed,
EnergyZero's public day-ahead prices or the ENTSO-E API. It applies the
user's markup, energy tax and VAT to get the import price, works out the
feed-in price from the bare market price where the source has one
(tariff.FeedIn), and every minute the current prices and the price advice
for the battery. The price entities in tariff_entities.py show the result.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import aiohttp
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from . import tariff
from .const import (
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
    EM_TARIFF_DEFAULT_EFFICIENCY,
    EM_TARIFF_DEFAULT_FEED_IN_FACTOR,
    EM_TARIFF_DEFAULT_WEAR_COST,
    ENTSOE_AREA_NL,
)
from .tariff import FeedInBasis, PriceSlot, PriceSource, PriceStatus

_LOGGER = logging.getLogger(__name__)

TICK = timedelta(minutes=1)
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)
# Tomorrow's day-ahead prices are published around 13:00 CET.
TOMORROW_FROM_HOUR = 13
# Wait between fetches that didn't bring the prices needed. Enever's free
# token allows 250 requests a month, so it waits longest.
RETRY_AFTER: dict[PriceSource, timedelta] = {
    PriceSource.INTEGRATION: timedelta(minutes=15),
    PriceSource.ENEVER: timedelta(hours=1),
    PriceSource.DAY_AHEAD: timedelta(minutes=30),
    PriceSource.ENTSOE: timedelta(minutes=30),
}

ENEVER_URL = "https://enever.nl/apiv3/stroomprijs_{day}.php"
ENERGYZERO_URL = "https://public.api.energyzero.nl/public/v1/prices"
ENTSOE_URL = "https://web-api.tp.entsoe.eu/api"
# Suppliers whose contracts are priced per quarter hour: Enever's feed is
# asked for 15-minute prices for these.
QUARTER_HOUR_SUPPLIERS = frozenset(
    {
        "coolblue",
        "easyenergy",
        "energyzero",
        "frank",
        "nextenergy",
        "tibber",
        "zonneplan",
    }
)
# Prices in these integrations' attributes need scaling to EUR/kWh.
PLATFORM_SCALES = {"zonneplan_one": 1e-7}
# Integrations whose price sensors give the bare market price.
MARKET_PLATFORMS = frozenset(i.domain for i in tariff.MARKET_INTEGRATIONS)
# The Enever feed's and integration's code for the bare market price
# ("Beursprijs"): the feed's "prijs" field and the sensor whose unique id
# ends in "_electricity_".
ENEVER_MARKET_CODE = ""


class SourceError(Exception):
    """A price source refused the request, for the reason in status."""

    def __init__(self, status: PriceStatus) -> None:
        """Keep the reason."""
        super().__init__(status.value)
        self.status = status


@dataclass(frozen=True)
class PriceAction:
    """An integration's action that returns its price list."""

    domain: str
    service: str
    # Extra fields; "{date}" values get the requested day.
    data: Mapping[str, Any] = field(default_factory=dict)
    needs_config_entry: bool = True
    # Factor to EUR/kWh.
    scale: float = 1.0
    # Ask with a start and end datetime instead of one day's date.
    datetime_range: bool = False


PRICE_ACTIONS: dict[str, PriceAction] = {
    "energyzero": PriceAction(
        "energyzero",
        "get_energy_prices",
        {
            "incl_vat": True,
            "price_type": "all_in",
            "interval": "quarter",
            "start": "{date}",
            "end": "{date}",
        },
    ),
    "easyenergy": PriceAction(
        "easyenergy",
        "get_energy_usage_prices",
        {
            "incl_vat": True,
            "price_type": "invoice",
            "granularity": "quarter",
            "start": "{date}",
            "end": "{date}",
        },
    ),
    "nordpool": PriceAction(
        "nordpool", "get_prices_for_date", {"date": "{date}"}, scale=0.001
    ),
    "tibber": PriceAction(
        "tibber", "get_prices", needs_config_entry=False, datetime_range=True
    ),
}


def costs_from_options(options: Mapping[str, Any]) -> tariff.Costs:
    """The user's price components from the entry options."""
    return tariff.Costs(
        markup=float(options.get(CONF_EM_TARIFF_MARKUP, 0.0)),
        energy_tax=float(options.get(CONF_EM_TARIFF_ENERGY_TAX, 0.0)),
        vat_pct=float(options.get(CONF_EM_TARIFF_VAT, 0.0)),
    )


def feed_in_from_options(options: Mapping[str, Any]) -> tariff.FeedIn:
    """The user's feed-in formula from the entry options; the net-metering
    end date starts at local midnight."""
    until: datetime | None = None
    raw = options.get(CONF_EM_TARIFF_NET_METERING_UNTIL)
    if raw and (day := dt_util.parse_date(str(raw))) is not None:
        until = dt_util.as_utc(dt_util.start_of_local_day(day))
    return tariff.FeedIn(
        factor_pct=float(
            options.get(CONF_EM_TARIFF_FEED_IN_FACTOR, EM_TARIFF_DEFAULT_FEED_IN_FACTOR)
        ),
        adjust=float(options.get(CONF_EM_TARIFF_FEED_IN_ADJUST, 0.0)),
        net_metering_until=until,
    )


def economics_from_options(options: Mapping[str, Any]) -> tariff.Economics:
    """The user's battery trading choices from the entry options."""
    return tariff.Economics(
        efficiency=float(
            options.get(CONF_EM_TARIFF_EFFICIENCY, EM_TARIFF_DEFAULT_EFFICIENCY)
        )
        / 100,
        wear_cost=float(
            options.get(CONF_EM_TARIFF_WEAR_COST, EM_TARIFF_DEFAULT_WEAR_COST)
        ),
        grid_charge=bool(options.get(CONF_EM_TARIFF_GRID_CHARGE, False)),
        export=bool(options.get(CONF_EM_TARIFF_EXPORT, False)),
    )


def supplier_price_entity(hass: HomeAssistant, supplier: tariff.Supplier) -> str | None:
    """The Enever integration's enabled electricity price sensor for the
    supplier, if it is installed."""
    if not supplier.enever_code:
        return None
    suffix = f"_electricity_{supplier.enever_code}"
    return next(
        (
            entry.entity_id
            for entry in er.async_get(hass).entities.values()
            if entry.platform == tariff.ENEVER.domain
            and entry.domain == "sensor"
            and entry.unique_id.endswith(suffix)
            and entry.disabled_by is None
        ),
        None,
    )


def enever_market_entity(hass: HomeAssistant, price_entity: str | None) -> str | None:
    """The Enever integration's enabled market price ("Beursprijs") sensor
    next to an Enever price sensor, if there is one."""
    registry = er.async_get(hass)
    entry = registry.async_get(price_entity) if price_entity else None
    if entry is None or entry.platform != tariff.ENEVER.domain:
        return None
    return next(
        (
            other.entity_id
            for other in registry.entities.values()
            if other.platform == tariff.ENEVER.domain
            and other.domain == "sensor"
            and other.config_entry_id == entry.config_entry_id
            and other.unique_id.endswith(f"_electricity_{ENEVER_MARKET_CODE}")
            and other.disabled_by is None
        ),
        None,
    )


def _slot_dicts(slots: list[PriceSlot]) -> list[dict[str, Any]]:
    return [
        {
            "start": slot.start.isoformat(),
            "end": slot.end.isoformat(),
            "price": round(slot.price, 5),
        }
        for slot in slots
    ]


class TariffManager:
    """Fetches prices from the chosen source and works out the advice."""

    def __init__(
        self,
        hass: HomeAssistant,
        options: Mapping[str, Any],
        battery_view: Callable[[], tariff.BatteryView | None],
    ) -> None:
        """Set up from the entry options; nothing runs until start()."""
        self._hass = hass
        self._battery_view = battery_view
        self.supplier = tariff.SUPPLIERS_BY_KEY.get(
            options.get(CONF_EM_TARIFF_SUPPLIER, ""),
            tariff.SUPPLIERS_BY_KEY[tariff.SUPPLIER_OTHER],
        )
        self.source = PriceSource(
            options.get(CONF_EM_TARIFF_SOURCE, PriceSource.DAY_AHEAD)
        )
        self._price_entity: str | None = options.get(CONF_EM_TARIFF_PRICE_ENTITY)
        self._feed_in_entity: str | None = options.get(CONF_EM_TARIFF_FEED_IN_ENTITY)
        self._api_key: str = options.get(CONF_EM_TARIFF_API_KEY, "")
        self._area: str = options.get(CONF_EM_TARIFF_AREA) or ENTSOE_AREA_NL
        self._costs = costs_from_options(options)
        self._feed_in = feed_in_from_options(options)
        self._economics = economics_from_options(options)
        self._source_slots: list[PriceSlot] = []
        # Bare market prices, for sources that give them next to the
        # all-in price.
        self._market_slots: list[PriceSlot] = []
        self.feed_in_basis = FeedInBasis.SOURCE
        self._feed_in_slots: list[PriceSlot] = []
        # The price entity's state, for when no price list covers now.
        self._state_slots: list[PriceSlot] = []
        self.import_slots: list[PriceSlot] = []
        self.export_slots: list[PriceSlot] = []
        self.advice: tariff.AdviceResult | None = None
        self._last_fetch: datetime | None = None
        # Why the last fetch brought no prices; None after one that worked.
        self._fetch_status: PriceStatus | None = None
        # The price status last logged, to log each change once.
        self._logged_status: PriceStatus | None = None
        self._fetching = False
        self._callbacks: list[Callable[[], None]] = []
        self._unsub: Callable[[], None] | None = None

    # ── Lifecycle ────────────────────────────────────────────────────────

    def start(self) -> None:
        """Start the minute tick and run the first one now."""
        self._unsub = async_track_time_interval(self._hass, self._tick, TICK)
        self._tick(dt_util.utcnow())

    def stop(self) -> None:
        """Stop the tick."""
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    @property
    def economics(self) -> tariff.Economics:
        """The user's battery trading choices."""
        return self._economics

    @property
    def feed_in(self) -> tariff.FeedIn:
        """The user's feed-in formula."""
        return self._feed_in

    def battery_schedule(
        self, now: datetime | None = None
    ) -> list[tariff.ScheduledSlot]:
        """Where the price advice would charge the battery from the grid or
        sell its energy over the coming slots (tariff.battery_schedule);
        empty without a battery to look at."""
        battery = self._battery_view()
        if battery is None:
            return []
        return tariff.battery_schedule(
            self.import_slots,
            self.export_slots,
            now or dt_util.utcnow(),
            battery,
            self._economics,
        )

    def register_update_callback(self, cb: Callable[[], None]) -> None:
        """Call cb whenever the prices or the advice change."""
        self._callbacks.append(cb)

    def unregister_update_callback(self, cb: Callable[[], None]) -> None:
        """Stop calling cb."""
        if cb in self._callbacks:
            self._callbacks.remove(cb)

    # ── Results ──────────────────────────────────────────────────────────

    def current_price(self, now: datetime | None = None) -> float | None:
        """The all-in import price now, EUR/kWh."""
        slot = tariff.slot_at(self.import_slots, now or dt_util.utcnow())
        return slot.price if slot else None

    def current_feed_in_price(self, now: datetime | None = None) -> float | None:
        """The feed-in price now, EUR/kWh."""
        slot = tariff.slot_at(self.export_slots, now or dt_util.utcnow())
        return slot.price if slot else None

    def price_status(self, now: datetime | None = None) -> PriceStatus:
        """Whether there is an import price now, or why there is none."""
        now = now or dt_util.utcnow()
        if tariff.slot_at(self.import_slots, now):
            return PriceStatus.OK
        if self.source is PriceSource.INTEGRATION:
            entity_status = self._entity_status(self._price_entity)
            if entity_status is not None:
                return entity_status
        if self._fetching:
            return PriceStatus.WAITING
        return self._fetch_status or PriceStatus.NO_PRICES

    def feed_in_status(self, now: datetime | None = None) -> PriceStatus:
        """Whether there is a feed-in price now, or why there is none."""
        now = now or dt_util.utcnow()
        if tariff.slot_at(self.export_slots, now):
            return PriceStatus.OK
        if not self._feed_in_entity:
            return self.price_status(now)
        return self._entity_status(self._feed_in_entity) or PriceStatus.NO_PRICES

    def _entity_status(self, entity_id: str | None) -> PriceStatus | None:
        """What is wrong with a price entity, if anything."""
        state = self._hass.states.get(entity_id) if entity_id else None
        if state is None:
            return PriceStatus.PRICE_ENTITY_MISSING
        if state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            return PriceStatus.PRICE_ENTITY_UNAVAILABLE
        return None

    def price_attributes(self, now: datetime | None = None) -> dict[str, Any]:
        """The price list from now on and today's figures."""
        now = now or dt_util.utcnow()
        attributes = self._attributes(self.import_slots, now)
        attributes["status"] = self.price_status(now).value
        if self.source is PriceSource.INTEGRATION:
            attributes["price_entity"] = self._price_entity
        return attributes

    def feed_in_attributes(self, now: datetime | None = None) -> dict[str, Any]:
        """The feed-in price list from now on and today's figures."""
        now = now or dt_util.utcnow()
        attributes = self._attributes(self.export_slots, now)
        attributes["status"] = self.feed_in_status(now).value
        if self._feed_in_entity:
            attributes["feed_in_entity"] = self._feed_in_entity
            attributes["basis"] = FeedInBasis.ENTITY.value
            return attributes
        until = self._feed_in.net_metering_until
        attributes |= {
            "basis": (
                FeedInBasis.NET_METERING
                if self._feed_in.net_metering(now)
                else self.feed_in_basis
            ).value,
            "market_basis": self.feed_in_basis.value,
            "factor_pct": self._feed_in.factor_pct,
            "adjust": self._feed_in.adjust,
            "net_metering_until": until.isoformat() if until else None,
        }
        return attributes

    def _attributes(self, slots: list[PriceSlot], now: datetime) -> dict[str, Any]:
        local_now = dt_util.as_local(now)
        today = [
            s for s in slots if dt_util.as_local(s.start).date() == local_now.date()
        ]
        attributes: dict[str, Any] = {
            "supplier": self.supplier.name,
            "source": self.source.value,
            "prices": _slot_dicts([s for s in slots if s.end > now]),
        }
        if today:
            prices = [s.price for s in today]
            attributes |= {
                "today_min": round(min(prices), 5),
                "today_max": round(max(prices), 5),
                "today_average": round(sum(prices) / len(prices), 5),
            }
        return attributes

    # ── Tick ─────────────────────────────────────────────────────────────

    @callback
    def _tick(self, now: datetime) -> None:
        self._read_entities(now)
        if not self._fetching and self._fetch_due(now):
            self._fetching = True
            self._hass.async_create_background_task(
                self._async_fetch(now), "hyxi_cloud_dev tariff fetch"
            )
        self._update(now)

    def _fetch_due(self, now: datetime) -> bool:
        """Whether today's or tomorrow's prices are missing and the retry
        wait since the last fetch is over."""
        if self.source is PriceSource.INTEGRATION and not self._action():
            return False
        if self._last_fetch and now - self._last_fetch < RETRY_AFTER[self.source]:
            return False
        return bool(self._days_missing(now))

    def _days_missing(self, now: datetime) -> list[date]:
        local_now = dt_util.as_local(now)
        days: list[date] = []
        if tariff.slot_at(self._source_slots, now) is None:
            days.append(local_now.date())
        tomorrow = local_now.date() + timedelta(days=1)
        if local_now.hour >= TOMORROW_FROM_HOUR and not any(
            dt_util.as_local(s.start).date() == tomorrow for s in self._source_slots
        ):
            days.append(tomorrow)
        return days

    async def _async_fetch(self, now: datetime) -> None:
        self._last_fetch = now
        try:
            fetched: list[PriceSlot] = []
            market: list[PriceSlot] = []
            for day in self._days_missing(now):
                day_prices, day_market = await self._fetch_day(day)
                fetched += day_prices
                market += day_market
            self._fetch_status = None
        except SourceError as err:
            _LOGGER.warning(
                "Energy Manager: %s refused the price request: %s",
                self.source.value,
                err.status.value,
            )
            self._fetch_status = err.status
            fetched, market = [], []
        except (
            TimeoutError,
            aiohttp.ClientError,
            HomeAssistantError,
            ValueError,
        ) as err:
            _LOGGER.warning(
                "Energy Manager: fetching %s prices failed: %s",
                self.source.value,
                type(err).__name__,
            )
            self._fetch_status = PriceStatus.FETCH_FAILED
            fetched, market = [], []
        finally:
            self._fetching = False
        if fetched:
            self._source_slots = tariff.merge_slots(self._source_slots, fetched)
        if market:
            self._market_slots = tariff.merge_slots(self._market_slots, market)
        self._update(dt_util.utcnow())

    async def _fetch_day(self, day: date) -> tuple[list[PriceSlot], list[PriceSlot]]:
        """The day's prices, and its bare market prices where the source
        gives them separately."""
        if self.source is PriceSource.ENEVER:
            return await self._fetch_enever(day)
        if self.source is PriceSource.DAY_AHEAD:
            return await self._fetch_energyzero(day), []
        if self.source is PriceSource.ENTSOE:
            return await self._fetch_entsoe(day), []
        return await self._call_action(day), []

    # ── Sources ──────────────────────────────────────────────────────────

    async def _fetch_enever(self, day: date) -> tuple[list[PriceSlot], list[PriceSlot]]:
        today = dt_util.now().date()
        name = "vandaag" if day <= today else "morgen"
        quarter = self.supplier.key in QUARTER_HOUR_SUPPLIERS
        params = {"token": self._api_key, "resolution": "15" if quarter else "60"}
        session = async_get_clientsession(self._hass)
        async with session.get(
            ENEVER_URL.format(day=name), params=params, timeout=REQUEST_TIMEOUT
        ) as response:
            response.raise_for_status()
            payload = await response.json(content_type=None)
        error = tariff.enever_error(payload)
        if error is not None:
            raise SourceError(error)
        code = self.supplier.enever_code or ""
        tz = dt_util.get_default_time_zone()
        minutes = 15 if quarter else 60
        return (
            tariff.parse_enever(payload, code, tz, minutes),
            tariff.parse_enever(payload, ENEVER_MARKET_CODE, tz, minutes),
        )

    async def _fetch_energyzero(self, day: date) -> list[PriceSlot]:
        session = async_get_clientsession(self._hass)
        async with session.get(
            ENERGYZERO_URL,
            params={
                "energyType": "ENERGY_TYPE_ELECTRICITY",
                "date": day.strftime("%d-%m-%Y"),
                "interval": "INTERVAL_QUARTER",
            },
            timeout=REQUEST_TIMEOUT,
        ) as response:
            response.raise_for_status()
            payload = await response.json(content_type=None)
        return tariff.parse_energyzero(payload, dt_util.get_default_time_zone())

    async def _fetch_entsoe(self, day: date) -> list[PriceSlot]:
        start = dt_util.as_utc(dt_util.start_of_local_day(day))
        end = start + timedelta(days=1)
        session = async_get_clientsession(self._hass)
        async with session.get(
            ENTSOE_URL,
            params={
                "securityToken": self._api_key,
                "documentType": "A44",
                "in_Domain": self._area,
                "out_Domain": self._area,
                "contract_MarketAgreement.type": "A01",
                "periodStart": start.strftime("%Y%m%d%H%M"),
                "periodEnd": end.strftime("%Y%m%d%H%M"),
            },
            timeout=REQUEST_TIMEOUT,
        ) as response:
            response.raise_for_status()
            text = await response.text()
        return tariff.parse_entsoe(text)

    def _registry_entry(self) -> er.RegistryEntry | None:
        if not self._price_entity:
            return None
        return er.async_get(self._hass).async_get(self._price_entity)

    def _action(self) -> PriceAction | None:
        entry = self._registry_entry()
        return PRICE_ACTIONS.get(entry.platform) if entry else None

    async def _call_action(self, day: date) -> list[PriceSlot]:
        entry = self._registry_entry()
        action = PRICE_ACTIONS[entry.platform] if entry else None
        if entry is None or action is None:
            return []
        data: dict[str, Any] = {
            key: day.isoformat() if value == "{date}" else value
            for key, value in action.data.items()
        }
        if action.needs_config_entry:
            data["config_entry"] = entry.config_entry_id
        if action.datetime_range:
            start = dt_util.start_of_local_day(day)
            data["start"] = start.isoformat()
            data["end"] = (start + timedelta(days=1)).isoformat()
        response = await self._hass.services.async_call(
            action.domain,
            action.service,
            data,
            blocking=True,
            return_response=True,
        )
        return tariff.find_slot_lists(
            response, dt_util.get_default_time_zone(), action.scale
        )

    def _entity_prices(
        self, entity_id: str | None, now: datetime
    ) -> tuple[list[PriceSlot], list[PriceSlot]]:
        """The slots in an entity's attribute lists, and its state as the
        current quarter hour's price."""
        state = self._hass.states.get(entity_id) if entity_id else None
        if state is None:
            return [], []
        registry_entry = er.async_get(self._hass).async_get(state.entity_id)
        scale = tariff.unit_scale(state.attributes.get("unit_of_measurement"))
        if registry_entry is not None:
            scale = PLATFORM_SCALES.get(registry_entry.platform, scale)
        tz = dt_util.get_default_time_zone()
        listed = tariff.find_slot_lists(dict(state.attributes), tz, scale)
        price = tariff.to_float(state.state)
        if price is None:
            return listed, []
        start = now.replace(
            minute=now.minute - now.minute % 15, second=0, microsecond=0
        )
        return listed, [PriceSlot(start, start + timedelta(minutes=15), price * scale)]

    def _read_entities(self, now: datetime) -> None:
        """Merge the price entity's prices (integration source) and the
        Enever integration's market prices next to it into the known ones,
        and read the feed-in entity's."""
        if self.source is PriceSource.INTEGRATION:
            listed, self._state_slots = self._entity_prices(self._price_entity, now)
            self._source_slots = tariff.merge_slots(self._source_slots, listed)
            if market_entity := enever_market_entity(self._hass, self._price_entity):
                listed, current = self._entity_prices(market_entity, now)
                self._market_slots = tariff.merge_slots(
                    self._market_slots, current, listed
                )
        if self._feed_in_entity:
            listed, current = self._entity_prices(self._feed_in_entity, now)
            # A list wins over the state where both cover now.
            self._feed_in_slots = tariff.merge_slots(current, listed)

    # ── Advice ───────────────────────────────────────────────────────────

    def _update(self, now: datetime) -> None:
        start_of_today = dt_util.as_utc(
            dt_util.start_of_local_day(dt_util.as_local(now))
        )
        self._source_slots = [s for s in self._source_slots if s.end > start_of_today]
        self._market_slots = [s for s in self._market_slots if s.end > start_of_today]
        slots = self._source_slots
        if tariff.slot_at(slots, now) is None:
            slots = tariff.merge_slots(slots, self._state_slots)
        self.import_slots = tariff.apply_costs(slots, self._costs)
        market = self._market(slots)
        # A feed-in entity's prices replace the ones worked out here.
        self.export_slots = (
            self._feed_in_slots
            if self._feed_in_entity
            else tariff.feed_in_slots(self.import_slots, market, self._feed_in)
        )
        battery = self._battery_view()
        self.advice = (
            tariff.advise(
                self.import_slots, self.export_slots, now, battery, self._economics
            )
            if battery is not None
            else None
        )
        self._log_status(now)
        for cb in list(self._callbacks):
            cb()

    def _market(self, source_slots: list[PriceSlot]) -> list[PriceSlot]:
        """The bare market prices the feed-in price follows, and which they
        are (feed_in_basis): the market prices the source gave next to its
        all-in ones; a market price source's own prices; otherwise the
        source's prices, the best there is."""
        if self._market_slots:
            self.feed_in_basis = FeedInBasis.MARKET
            return self._market_slots
        entry = self._registry_entry()
        market_source = self.source in (PriceSource.DAY_AHEAD, PriceSource.ENTSOE) or (
            entry is not None and entry.platform in MARKET_PLATFORMS
        )
        self.feed_in_basis = FeedInBasis.MARKET if market_source else FeedInBasis.SOURCE
        return source_slots

    def _log_status(self, now: datetime) -> None:
        """Log the price status each time it changes."""
        status = self.price_status(now)
        if status is self._logged_status:
            return
        self._logged_status = status
        _LOGGER.info(
            "Energy Manager prices from %s (%s): %s, %d price slots known",
            self.source.value,
            self._price_entity if self.source is PriceSource.INTEGRATION else "-",
            status.value,
            len(self.import_slots),
        )
