"""Dynamic electricity prices for the Energy Manager.

Holds the catalogue of Dutch energy suppliers with dynamic contracts and
where their prices can be read, the parsers that turn the price lists those
sources publish into time slots, the all-in price formula, and the price
advice that tells the Energy Manager whether a slot is one to charge the
battery from the grid, to keep the battery's energy for later, to use the
battery for the house, or to sell to the grid.

No Home Assistant imports: tariff_manager.py fetches the data and passes it in.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET  # nosec B405
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from enum import StrEnum
from typing import Any

SUPPLIER_NONE = "none"
SUPPLIER_OTHER = "other"


class PriceSource(StrEnum):
    """Where the Energy Manager reads prices from."""

    # A price sensor of another Home Assistant integration.
    INTEGRATION = "integration"
    # Enever.nl's price feed: every supplier's all-in price, with a free token.
    ENEVER = "enever"
    # EnergyZero's public day-ahead market prices (NL), no key, plus the
    # user's own markup, energy tax and VAT.
    DAY_AHEAD = "day_ahead"
    # ENTSO-E Transparency Platform day-ahead prices for any bidding zone,
    # with the user's security token, plus markup, energy tax and VAT.
    ENTSOE = "entsoe"


class PriceStatus(StrEnum):
    """Why a price entity has a price now, or why it has none."""

    OK = "ok"
    # A fetch is running.
    WAITING = "waiting"
    # The source answered, but with no price for now.
    NO_PRICES = "no_prices"
    FETCH_FAILED = "fetch_failed"
    INVALID_TOKEN = "invalid_token"
    TOKEN_LIMIT_REACHED = "token_limit_reached"
    PRICE_ENTITY_MISSING = "price_entity_missing"
    PRICE_ENTITY_UNAVAILABLE = "price_entity_unavailable"


class Advice(StrEnum):
    """What the prices say the battery should do in the current slot."""

    GRID_CHARGE = "grid_charge"
    HOLD = "hold"
    SELF_CONSUME = "self_consume"
    EXPORT = "export"


@dataclass(frozen=True)
class PriceIntegration:
    """A Home Assistant integration that publishes a supplier's prices."""

    domain: str
    name: str
    url: str
    hacs: bool = False


ENERGYZERO = PriceIntegration(
    "energyzero", "EnergyZero", "https://www.home-assistant.io/integrations/energyzero/"
)
EASYENERGY = PriceIntegration(
    "easyenergy", "easyEnergy", "https://www.home-assistant.io/integrations/easyenergy/"
)
ESSENT = PriceIntegration(
    "essent", "Essent", "https://www.home-assistant.io/integrations/essent/"
)
TIBBER = PriceIntegration(
    "tibber", "Tibber", "https://www.home-assistant.io/integrations/tibber/"
)
ZONNEPLAN = PriceIntegration(
    "zonneplan", "Zonneplan", "https://www.home-assistant.io/integrations/zonneplan/"
)
ZONNEPLAN_ONE = PriceIntegration(
    "zonneplan_one",
    "Zonneplan ONE (HACS)",
    "https://github.com/fsaris/home-assistant-zonneplan-one",
    hacs=True,
)
FRANK_ENERGIE = PriceIntegration(
    "frank_energie",
    "Frank Energie (HACS)",
    "https://github.com/archofthings/home-assistant-frank-energie",
    hacs=True,
)
ENEVER = PriceIntegration(
    "enever", "Enever (HACS)", "https://github.com/MvRens/ha-enever", hacs=True
)
# Market-price integrations that work for any supplier, with the user's own
# markup, energy tax and VAT on top.
NORDPOOL = PriceIntegration(
    "nordpool", "Nord Pool", "https://www.home-assistant.io/integrations/nordpool/"
)
ENTSOE_HACS = PriceIntegration(
    "entsoe", "ENTSO-e (HACS)", "https://github.com/JaccoR/hass-entso-e", hacs=True
)
EPEX_SPOT = PriceIntegration(
    "epex_spot",
    "EPEX Spot (HACS)",
    "https://github.com/mampfes/ha_epex_spot",
    hacs=True,
)
MARKET_INTEGRATIONS = (NORDPOOL, ENTSOE_HACS, EPEX_SPOT)


@dataclass(frozen=True)
class Supplier:
    """A supplier with a dynamic contract and where its prices can be read."""

    key: str
    name: str
    # Integrations publishing this supplier's own all-in prices.
    integrations: tuple[PriceIntegration, ...] = ()
    # The supplier's code in Enever's feed (the price field is "prijs<code>").
    enever_code: str | None = None


SUPPLIERS: tuple[Supplier, ...] = (
    Supplier("anwb", "ANWB Energie", (ENERGYZERO, ENEVER), "ANWB"),
    Supplier("budget", "Budget Energie", (ENEVER,), "BE"),
    Supplier("coolblue", "Coolblue Energie", (ENEVER,), "CB"),
    Supplier("delta", "DELTA Energie"),
    Supplier("easyenergy", "easyEnergy", (EASYENERGY, ENEVER), "EE"),
    Supplier("eneco", "Eneco", (ENEVER,), "EN"),
    Supplier("energiedirect", "Energiedirect", (ENEVER,), "ED"),
    Supplier("energiek", "Energiek", (ENEVER,), "EG"),
    Supplier("energie_vanons", "Energie VanOns", (ENERGYZERO, ENEVER), "EVO"),
    Supplier("energyzero", "EnergyZero", (ENERGYZERO, ENEVER), "EZ"),
    Supplier("engie", "ENGIE"),
    Supplier("essent", "Essent", (ESSENT, ENEVER), "ES"),
    Supplier("frank", "Frank Energie", (FRANK_ENERGIE, ENEVER), "FR"),
    Supplier("greenchoice", "Greenchoice"),
    Supplier("groenestroom_lokaal", "GroeneStroomLokaal", (ENEVER,), "GSL"),
    Supplier("hegg", "Hegg Energy", (ENEVER,), "HE"),
    Supplier("innova", "Innova Energie", (ENEVER,), "IN"),
    Supplier("mijndomein", "Mijndomein Energie", (ENERGYZERO, ENEVER), "MDE"),
    Supplier("nextenergy", "NextEnergy", (ENEVER,), "NE"),
    Supplier("oxxio", "Oxxio"),
    Supplier("powerpeers", "Powerpeers"),
    Supplier("pure_energie", "Pure Energie", (ENEVER,), "PE"),
    Supplier("quatt", "Quatt", (ENEVER,), "QU"),
    Supplier("samsam", "SamSam", (ENEVER,), "SS"),
    Supplier("tibber", "Tibber", (TIBBER, ENEVER), "TI"),
    Supplier("vandebron", "Vandebron", (ENEVER,), "VDB"),
    Supplier("vattenfall", "Vattenfall", (ENEVER,), "VF"),
    Supplier("vrij_op_naam", "Vrij op naam", (ENEVER,), "VON"),
    Supplier("wout", "Wout Energie", (ENEVER,), "WE"),
    Supplier("zondergas", "ZonderGas", (ENERGYZERO,)),
    Supplier("zonneplan", "Zonneplan", (ZONNEPLAN, ZONNEPLAN_ONE, ENEVER), "ZP"),
    Supplier(SUPPLIER_OTHER, "Other"),
)
SUPPLIERS_BY_KEY: dict[str, Supplier] = {s.key: s for s in SUPPLIERS}


def sources_for(supplier: Supplier) -> list[PriceSource]:
    """The price sources a supplier can use, the recommended one first."""
    sources = [PriceSource.INTEGRATION]
    if supplier.enever_code:
        sources.append(PriceSource.ENEVER)
    sources += [PriceSource.DAY_AHEAD, PriceSource.ENTSOE]
    return sources


def integrations_for(supplier: Supplier) -> tuple[PriceIntegration, ...]:
    """Integrations to suggest: the supplier's own, else market-price ones."""
    return supplier.integrations or MARKET_INTEGRATIONS


# ── Price slots ──────────────────────────────────────────────────────────


@dataclass(frozen=True)
class PriceSlot:
    """A price in EUR/kWh from start (inclusive) to end (exclusive)."""

    start: datetime
    end: datetime
    price: float

    def contains(self, moment: datetime) -> bool:
        """Whether moment falls in this slot."""
        return self.start <= moment < self.end

    @property
    def hours(self) -> float:
        """The slot's length in hours."""
        return (self.end - self.start).total_seconds() / 3600


_START_KEYS = (
    "start",
    "start_time",
    "startsAt",
    "starts_at",
    "from",
    "time",
    "datetime",
    "timestamp",
    "datum",
)
_END_KEYS = ("end", "end_time", "endsAt", "ends_at", "till", "to")
_PRICE_KEYS = (
    "price",
    "price_per_kwh",
    "total",
    "value",
    "electricity_price",
    "prijs",
)

# Per-unit factors to EUR/kWh, by the source's unit of measurement.
_UNIT_SCALES = {
    "eur/kwh": 1.0,
    "€/kwh": 1.0,
    "eur/mwh": 0.001,
    "€/mwh": 0.001,
    "ct/kwh": 0.01,
    "c/kwh": 0.01,
    "cent/kwh": 0.01,
}


def unit_scale(unit: str | None) -> float:
    """The factor that turns a price in unit into EUR/kWh (1 when unknown)."""
    if not unit:
        return 1.0
    return _UNIT_SCALES.get(unit.replace(" ", "").lower(), 1.0)


def to_float(value: Any) -> float | None:
    """A finite float from a number or numeric string (comma decimals too)."""
    if isinstance(value, Mapping):
        value = value.get("value")
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        value = value.strip().replace(",", ".")
    try:
        number = float(value)
    except TypeError, ValueError:
        return None
    return number if math.isfinite(number) else None


def to_datetime(value: Any, tz: tzinfo) -> datetime | None:
    """An aware datetime from a datetime or ISO string; naive ones get tz."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=tz)


def _first(item: Mapping[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in item:
            return item[key]
    return None


def parse_slots(
    items: Iterable[Any],
    tz: tzinfo,
    *,
    scale: float = 1.0,
    price_key: str | None = None,
    default_minutes: int = 60,
) -> list[PriceSlot]:
    """Turn a list of price entries into sorted slots.

    Entries are mappings with a start, an optional end and a price under one
    of the usual key names, or price_key when given. An entry without an end
    lasts until the next entry, the last one default_minutes. Unreadable
    entries are skipped.
    """
    raw: list[tuple[datetime, datetime | None, float]] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        start = to_datetime(_first(item, _START_KEYS), tz)
        price = to_float(
            item.get(price_key) if price_key else _first(item, _PRICE_KEYS)
        )
        if start is None or price is None:
            continue
        end = to_datetime(_first(item, _END_KEYS), tz)
        raw.append((start, end if end and end > start else None, price * scale))
    raw.sort(key=lambda entry: entry[0])
    slots: list[PriceSlot] = []
    for index, (start, end, price) in enumerate(raw):
        if end is None:
            following = raw[index + 1][0] if index + 1 < len(raw) else None
            end = following or start + timedelta(minutes=default_minutes)
        slots.append(PriceSlot(start, end, price))
    return merge_slots(slots)


def merge_slots(*groups: Iterable[PriceSlot]) -> list[PriceSlot]:
    """Merge slot lists by start time, a later group winning a clash."""
    by_start: dict[datetime, PriceSlot] = {}
    for group in groups:
        for slot in group:
            by_start[slot.start.astimezone(UTC)] = slot
    return [by_start[key] for key in sorted(by_start)]


def find_slot_lists(value: Any, tz: tzinfo, scale: float = 1.0) -> list[PriceSlot]:
    """All price slots in lists of entries found anywhere in value (entity
    attributes or an action's response), merged."""
    found: list[list[PriceSlot]] = []

    def walk(node: Any, depth: int) -> None:
        if depth > 4:
            return
        if isinstance(node, Mapping):
            for child in node.values():
                walk(child, depth + 1)
        elif isinstance(node, list | tuple):
            slots = parse_slots(node, tz, scale=scale)
            if slots:
                found.append(slots)
            else:
                for child in node:
                    walk(child, depth + 1)

    walk(value, 0)
    return merge_slots(*found)


def slot_at(slots: Iterable[PriceSlot], moment: datetime) -> PriceSlot | None:
    """The slot moment falls in, if any."""
    return next((slot for slot in slots if slot.contains(moment)), None)


# ── Source parsers ───────────────────────────────────────────────────────


def parse_energyzero(payload: Any, tz: tzinfo, stream: str = "base") -> list[PriceSlot]:
    """Slots from EnergyZero's public prices response (base = market price
    excluding VAT)."""
    if not isinstance(payload, Mapping):
        return []
    items = payload.get(stream)
    return parse_slots(items, tz) if isinstance(items, list) else []


# Enever's answer codes for a request it refuses.
_ENEVER_ERRORS = {
    "2": PriceStatus.INVALID_TOKEN,
    "6": PriceStatus.TOKEN_LIMIT_REACHED,
}


def enever_error(payload: Any) -> PriceStatus | None:
    """Why an Enever response holds no price list; None when it holds one."""
    if not isinstance(payload, Mapping):
        return PriceStatus.FETCH_FAILED
    if isinstance(payload.get("data"), list):
        return None
    return _ENEVER_ERRORS.get(str(payload.get("code")), PriceStatus.FETCH_FAILED)


def parse_enever(
    payload: Any, code: str, tz: tzinfo, default_minutes: int = 60
) -> list[PriceSlot]:
    """Slots for one supplier from an Enever feed response."""
    if not isinstance(payload, Mapping):
        return []
    items = payload.get("data")
    if not isinstance(items, list):
        return []
    return parse_slots(
        items, tz, price_key=f"prijs{code}", default_minutes=default_minutes
    )


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(node: ET.Element, name: str) -> ET.Element | None:
    return next((c for c in node if _local(c.tag) == name), None)


def _child_text(node: ET.Element, name: str) -> str | None:
    child = _child(node, name)
    return child.text if child is not None else None


def _resolution(text: str | None) -> timedelta | None:
    if text and text.startswith("PT") and text.endswith("M"):
        minutes = to_float(text[2:-1])
        if minutes and minutes > 0:
            return timedelta(minutes=minutes)
    return None


def _entsoe_period(period: ET.Element) -> list[PriceSlot]:
    interval = _child(period, "timeInterval")
    if interval is None:
        return []
    start = to_datetime(_child_text(interval, "start"), UTC)
    end = to_datetime(_child_text(interval, "end"), UTC)
    step = _resolution(_child_text(period, "resolution"))
    if start is None or end is None or step is None:
        return []
    prices: dict[int, float] = {}
    for point in period:
        if _local(point.tag) != "Point":
            continue
        position = to_float(_child_text(point, "position"))
        amount = to_float(_child_text(point, "price.amount"))
        if position is not None and amount is not None:
            prices[int(position)] = amount / 1000
    count = int((end - start) / step)
    slots: list[PriceSlot] = []
    last: float | None = None
    for position in range(1, count + 1):
        # A position left out repeats the previous price (curve type A03).
        last = prices.get(position, last)
        if last is not None:
            slot_start = start + step * (position - 1)
            slots.append(PriceSlot(slot_start, slot_start + step, last))
    return slots


def parse_entsoe(xml_text: str) -> list[PriceSlot]:
    """Day-ahead slots in EUR/kWh from an ENTSO-E A44 market document."""
    try:
        # The document comes from the ENTSO-E API over HTTPS; expat refuses
        # entity expansion attacks.
        root = ET.fromstring(xml_text)  # noqa: S314  # nosec B314
    except ET.ParseError:
        return []
    groups: list[list[PriceSlot]] = []
    for series in root.iter():
        if _local(series.tag) != "TimeSeries":
            continue
        for period in series:
            if _local(period.tag) == "Period":
                groups.append(_entsoe_period(period))
    # The first series wins where series overlap.
    return merge_slots(*reversed(groups))


# ── All-in prices ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Costs:
    """What turns a source price into the all-in price the user pays.

    markup and energy_tax are EUR/kWh excluding VAT; vat_pct is applied to
    the sum. All zero for a source that already publishes all-in prices.
    """

    markup: float = 0.0
    energy_tax: float = 0.0
    vat_pct: float = 0.0

    def all_in(self, price: float) -> float:
        """The all-in import price for a source price."""
        return (price + self.markup + self.energy_tax) * (1 + self.vat_pct / 100)


def apply_costs(slots: Iterable[PriceSlot], costs: Costs) -> list[PriceSlot]:
    """The all-in import slots for source slots."""
    return [PriceSlot(s.start, s.end, costs.all_in(s.price)) for s in slots]


class FeedInBasis(StrEnum):
    """What a slot's feed-in price is worked out from."""

    # Net metering: a kWh fed in cancels a kWh bought, so it is worth the
    # import price.
    NET_METERING = "net_metering"
    # The bare day-ahead market price, times the factor, plus the adjustment.
    MARKET = "market"
    # The source's own price, times the factor, plus the adjustment: the
    # source publishes no separate market price.
    SOURCE = "source"
    # The user's feed-in price sensor.
    ENTITY = "entity"


@dataclass(frozen=True)
class FeedIn:
    """How the feed-in price follows the prices.

    Before net_metering_until a kWh fed in is worth the import price; from
    then on it is factor_pct of the market price plus adjust (EUR/kWh,
    negative for a feed-in fee).
    """

    factor_pct: float = 100.0
    adjust: float = 0.0
    net_metering_until: datetime | None = None

    def net_metering(self, moment: datetime) -> bool:
        """Whether net metering still applies at moment."""
        return self.net_metering_until is not None and moment < self.net_metering_until

    def price(self, market: float) -> float:
        """The feed-in price for a market price."""
        return market * self.factor_pct / 100 + self.adjust


def feed_in_slots(
    imports: Iterable[PriceSlot],
    market: list[PriceSlot],
    feed_in: FeedIn,
) -> list[PriceSlot]:
    """The feed-in price for each import slot: the import price while net
    metering applies, after that the feed-in formula on the market price at
    the slot's start. A slot without a market price gets none."""
    slots: list[PriceSlot] = []
    for slot in imports:
        if feed_in.net_metering(slot.start):
            slots.append(slot)
            continue
        bare = slot_at(market, slot.start)
        if bare is not None:
            slots.append(PriceSlot(slot.start, slot.end, feed_in.price(bare.price)))
    return slots


# ── Price advice ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class BatteryView:
    """The battery as the price advice sees it."""

    soc: float
    soc_min: float
    soc_max: float
    capacity_wh: float
    max_charge_w: float
    max_discharge_w: float
    # The house's expected draw, to size how many slots the battery covers.
    load_w: float
    # Solar energy still expected today.
    solar_remaining_wh: float = 0.0

    @property
    def room_wh(self) -> float:
        """Energy the battery can still take up to soc_max."""
        return max(self.soc_max - self.soc, 0.0) / 100 * self.capacity_wh

    @property
    def available_wh(self) -> float:
        """Energy above soc_min."""
        return max(self.soc - self.soc_min, 0.0) / 100 * self.capacity_wh


@dataclass(frozen=True)
class Economics:
    """The user's choices for trading battery energy against prices."""

    # Round-trip efficiency of charging and discharging, 0..1.
    efficiency: float = 0.85
    # Battery wear per kWh cycled, EUR.
    wear_cost: float = 0.0
    # Charging the battery from the grid in cheap slots.
    grid_charge: bool = False
    # Selling battery energy to the grid in expensive slots.
    export: bool = False


@dataclass(frozen=True)
class AdviceResult:
    """The advice for the current slot and the numbers behind it."""

    advice: Advice
    price: float
    # What a kWh in the battery is worth: the cheapest way to put it back,
    # plus wear. None when nothing will refill the battery before the
    # prices run out.
    stored_value: float | None
    # How many of the coming slots the battery's energy covers.
    covered_slots: int
    # How many of the coming slots a full grid charge needs.
    charge_slots: int


def _slots_needed(energy_wh: float, power_w: float, slot_hours: float) -> int:
    if energy_wh <= 0 or power_w <= 0 or slot_hours <= 0:
        return 0
    return math.ceil(energy_wh / (power_w * slot_hours))


def _ranked(slots: list[PriceSlot], count: int, cheapest: bool) -> set[datetime]:
    ordered = sorted(slots, key=lambda s: (s.price if cheapest else -s.price, s.start))
    return {slot.start for slot in ordered[:count]}


def stored_value(
    ahead: list[PriceSlot],
    export_now: float | None,
    battery: BatteryView,
    econ: Economics,
) -> float | None:
    """What a kWh in the battery is worth now (see AdviceResult)."""
    candidates: list[float] = []
    if econ.grid_charge and ahead:
        candidates.append(min(s.price for s in ahead) / max(econ.efficiency, 0.01))
    if battery.solar_remaining_wh >= battery.room_wh + battery.available_wh:
        # Solar refills it; using the battery forgoes selling that solar,
        # and a kWh out of the battery takes more than a kWh of solar in.
        candidates.append(max(export_now or 0.0, 0.0) / max(econ.efficiency, 0.01))
    if not candidates:
        return None
    return min(candidates) + econ.wear_cost


@dataclass(frozen=True)
class ScheduledSlot:
    """A slot in which the price advice charges the battery from the grid
    (GRID_CHARGE) or sells its energy (EXPORT), with the energy (Wh) and
    the import or feed-in price."""

    start: datetime
    end: datetime
    advice: Advice
    energy_wh: float
    price: float


def battery_schedule(
    slots: list[PriceSlot],
    export_slots: list[PriceSlot],
    now: datetime,
    battery: BatteryView,
    econ: Economics,
) -> list[ScheduledSlot]:
    """The coming slots in which advise would charge the battery from the
    grid or sell its energy, from the battery as it is now: the cheapest
    slots that fill its room and that dearer slots after them pay back, and
    the best feed-in slots its energy covers whose price beats what a stored
    kWh is worth. Each slot takes the battery's power for the slot, up to
    the room or energy left."""
    ahead = [s for s in slots if s.end > now]
    if not ahead:
        return []
    hours = ahead[0].hours
    scheduled: list[ScheduledSlot] = []
    room = battery.room_wh
    if econ.grid_charge and battery.solar_remaining_wh < room:
        count = _slots_needed(room, battery.max_charge_w, hours)
        for slot in sorted(ahead, key=lambda s: (s.price, s.start))[:count]:
            later = [s.price for s in ahead if s.start > slot.start]
            cost = slot.price / max(econ.efficiency, 0.01) + econ.wear_cost
            if not later or max(later) <= cost:
                continue
            energy = min(battery.max_charge_w * slot.hours, room)
            room -= energy
            scheduled.append(
                ScheduledSlot(
                    slot.start, slot.end, Advice.GRID_CHARGE, energy, slot.price
                )
            )
    export_slot = slot_at(export_slots, now)
    value = stored_value(
        ahead, export_slot.price if export_slot else None, battery, econ
    )
    if econ.export and value is not None:
        available = battery.available_wh
        export_ahead = [s for s in export_slots if s.end > now]
        count = _slots_needed(available, battery.max_discharge_w, hours)
        for slot in sorted(export_ahead, key=lambda s: (-s.price, s.start))[:count]:
            if slot.price <= value:
                continue
            energy = min(battery.max_discharge_w * slot.hours, available)
            available -= energy
            scheduled.append(
                ScheduledSlot(slot.start, slot.end, Advice.EXPORT, energy, slot.price)
            )
    return sorted(scheduled, key=lambda s: s.start)


def advise(
    slots: list[PriceSlot],
    export_slots: list[PriceSlot],
    now: datetime,
    battery: BatteryView,
    econ: Economics,
) -> AdviceResult | None:
    """The advice for the slot now falls in; None without a price for now.

    - grid_charge: grid charging is allowed, the battery has room, solar won't
      fill it, this is one of the cheapest slots that fill it, and dearer
      slots follow that pay back the losses and wear.
    - export: selling is allowed and the feed-in price now beats what it
      costs to put the energy back, in one of the best feed-in slots the
      battery's energy covers.
    - self_consume: the price now is at least what a stored kWh is worth, or,
      with nothing to refill the battery, this is one of the dearest slots
      the battery's energy covers.
    - hold: otherwise; keep the energy for dearer slots.
    """
    current = slot_at(slots, now)
    if current is None:
        return None
    ahead = [s for s in slots if s.end > now]
    hours = current.hours
    covered = _slots_needed(battery.available_wh, battery.load_w, hours)
    charge_slots = _slots_needed(battery.room_wh, battery.max_charge_w, hours)
    export_slot = slot_at(export_slots, now)
    export_now = export_slot.price if export_slot else None
    value = stored_value(ahead, export_now, battery, econ)

    def result(advice: Advice) -> AdviceResult:
        return AdviceResult(advice, current.price, value, covered, charge_slots)

    if (
        econ.grid_charge
        and charge_slots
        and battery.solar_remaining_wh < battery.room_wh
        and current.start in _ranked(ahead, charge_slots, cheapest=True)
    ):
        later = [s.price for s in ahead if s.start > current.start]
        cost = current.price / max(econ.efficiency, 0.01) + econ.wear_cost
        if later and max(later) > cost:
            return result(Advice.GRID_CHARGE)

    if econ.export and export_now is not None and value is not None:
        export_ahead = [s for s in export_slots if s.end > now]
        discharge_slots = _slots_needed(
            battery.available_wh, battery.max_discharge_w, hours
        )
        if export_now > value and current.start in _ranked(
            export_ahead, discharge_slots, cheapest=False
        ):
            return result(Advice.EXPORT)

    if value is None:
        dearest = _ranked(ahead, covered, cheapest=False)
        return result(Advice.SELF_CONSUME if current.start in dearest else Advice.HOLD)
    return result(Advice.SELF_CONSUME if current.price >= value else Advice.HOLD)
