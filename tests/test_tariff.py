"""Tests for tariff.py: the supplier catalogue, price parsers, all-in prices
and the price advice."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.hyxi_cloud_dev import tariff
from custom_components.hyxi_cloud_dev.tariff import (
    Advice,
    BatteryView,
    Costs,
    Economics,
    PriceSlot,
    PriceSource,
    PriceStatus,
)

AMS = timezone(timedelta(hours=1))
T0 = datetime(2026, 12, 7, 0, 0, tzinfo=UTC)


def _hourly(prices: list[float], start: datetime = T0) -> list[PriceSlot]:
    return [
        PriceSlot(start + timedelta(hours=i), start + timedelta(hours=i + 1), p)
        for i, p in enumerate(prices)
    ]


def _battery(**kwargs) -> BatteryView:
    values = {
        "soc": 50.0,
        "soc_min": 10.0,
        "soc_max": 90.0,
        "capacity_wh": 10000.0,
        "max_charge_w": 4000.0,
        "max_discharge_w": 4000.0,
        "load_w": 1000.0,
        "solar_remaining_wh": 0.0,
    }
    values.update(kwargs)
    return BatteryView(**values)


# ── Catalogue ────────────────────────────────────────────────────────────


def test_every_supplier_has_a_unique_key_and_other_comes_last():
    keys = [s.key for s in tariff.SUPPLIERS]
    assert len(keys) == len(set(keys))
    assert keys[-1] == tariff.SUPPLIER_OTHER
    assert tariff.SUPPLIER_NONE not in keys


def test_sources_put_the_integration_first_and_enever_only_with_a_code():
    frank = tariff.SUPPLIERS_BY_KEY["frank"]
    assert tariff.sources_for(frank) == [
        PriceSource.INTEGRATION,
        PriceSource.ENEVER,
        PriceSource.DAY_AHEAD,
        PriceSource.ENTSOE,
    ]
    greenchoice = tariff.SUPPLIERS_BY_KEY["greenchoice"]
    assert PriceSource.ENEVER not in tariff.sources_for(greenchoice)


def test_suppliers_without_an_integration_are_offered_market_ones():
    greenchoice = tariff.SUPPLIERS_BY_KEY["greenchoice"]
    assert tariff.integrations_for(greenchoice) == tariff.MARKET_INTEGRATIONS
    tibber = tariff.SUPPLIERS_BY_KEY["tibber"]
    assert tariff.integrations_for(tibber)[0] is tariff.TIBBER


# ── Parsing ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("unit", "scale"),
    [
        (None, 1.0),
        ("EUR/kWh", 1.0),
        ("€/MWh", 0.001),
        ("ct/kWh", 0.01),
        ("c / kWh", 0.01),
        ("NOK/kWh", 1.0),
    ],
)
def test_unit_scale(unit, scale):
    assert tariff.unit_scale(unit) == scale


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0.25, 0.25),
        ("0,25", 0.25),
        (" 0.3 ", 0.3),
        ({"value": "0.1"}, 0.1),
        (True, None),
        (None, None),
        ("abc", None),
        ([1], None),
        ("nan", None),
    ],
)
def test_to_float(value, expected):
    assert tariff.to_float(value) == expected


def test_to_datetime():
    aware = datetime(2026, 1, 1, tzinfo=UTC)
    assert tariff.to_datetime(aware, AMS) is aware
    assert tariff.to_datetime("2026-01-01 10:00:00", AMS) == datetime(
        2026, 1, 1, 10, tzinfo=AMS
    )
    assert tariff.to_datetime("not a date", AMS) is None
    assert tariff.to_datetime(12345, AMS) is None


def test_parse_slots_reads_the_usual_shapes_and_fills_missing_ends():
    items = [
        {"start_time": "2026-12-07T01:00:00+00:00", "price_per_kwh": 0.2},
        {
            "from": "2026-12-07T00:00:00+00:00",
            "till": "2026-12-07T01:00:00+00:00",
            "price": "0.1",
        },
        {"time": "2026-12-07T02:00:00+00:00", "total": 0.3},
        {
            "start": "2026-12-07T05:00:00+00:00",
            "end": "2026-12-07T05:00:00+00:00",
            "value": 0.5,
        },
        {"start": "bad", "price": 1},
        {"start": "2026-12-07T09:00:00+00:00"},
        "not a mapping",
    ]
    slots = tariff.parse_slots(items, AMS, scale=2)
    assert [(s.start.hour, s.end.hour, s.price) for s in slots] == [
        (0, 1, 0.2),
        (1, 2, 0.4),
        (2, 5, 0.6),
        (5, 6, 1.0),
    ]


def test_parse_slots_with_a_price_key():
    slots = tariff.parse_slots(
        [{"datum": "2026-12-07 00:00:00", "prijsFR": "0.21", "prijs": "0.1"}],
        AMS,
        price_key="prijsFR",
        default_minutes=15,
    )
    assert slots == [
        PriceSlot(
            datetime(2026, 12, 7, tzinfo=AMS),
            datetime(2026, 12, 7, 0, 15, tzinfo=AMS),
            0.21,
        )
    ]


def test_merge_slots_lets_the_later_group_win():
    first = _hourly([0.1, 0.2])
    second = _hourly([0.9], start=T0 + timedelta(hours=1))
    assert [s.price for s in tariff.merge_slots(first, second)] == [0.1, 0.9]


def test_find_slot_lists_walks_attributes_and_responses():
    response = {
        "prices": {
            "Home": [{"start_time": "2026-12-07T00:00:00+00:00", "price": 0.2}],
        },
        "nested": [[{"start": "2026-12-07T01:00:00+00:00", "price": 0.3}]],
        "deep": {"a": {"b": {"c": {"d": [{"start": T0, "price": 9}]}}}},
        "unit": "EUR/kWh",
    }
    slots = tariff.find_slot_lists(response, AMS, scale=1)
    assert [s.price for s in slots] == [0.2, 0.3]


def test_slot_at_and_hours():
    slots = _hourly([0.1, 0.2])
    assert tariff.slot_at(slots, T0 + timedelta(minutes=90)).price == 0.2
    assert tariff.slot_at(slots, T0 + timedelta(hours=3)) is None
    assert slots[0].hours == 1


def test_parse_energyzero():
    payload = {
        "base": [
            {
                "start": "2026-12-07T00:00:00Z",
                "end": "2026-12-07T00:15:00Z",
                "price": {"value": "0.0912"},
            }
        ]
    }
    assert tariff.parse_energyzero(payload, AMS)[0].price == pytest.approx(0.0912)
    assert tariff.parse_energyzero({"base": None}, AMS) == []
    assert tariff.parse_energyzero([], AMS) == []


def test_parse_enever():
    payload = {
        "status": "true",
        "data": [{"datum": "2026-12-07T00:00:00+01:00", "prijsZP": "0.2512"}],
    }
    slots = tariff.parse_enever(payload, "ZP", AMS, 15)
    assert slots[0].price == pytest.approx(0.2512)
    assert slots[0].hours == 0.25
    assert tariff.parse_enever({"data": "x"}, "ZP", AMS) == []
    assert tariff.parse_enever(None, "ZP", AMS) == []


def test_parse_enever_feed_with_local_times():
    """Enever's feed gives local times without an offset and prices as
    strings; each hour lasts until the next."""
    payload = {
        "status": "true",
        "data": [
            {"datum": "2026-12-08 00:00:00", "prijs": "0.11", "prijsBE": "0.286865"},
            {"datum": "2026-12-08 01:00:00", "prijs": "0.09", "prijsBE": "0.262629"},
        ],
        "code": "5",
    }
    slots = tariff.parse_enever(payload, "BE", AMS)
    assert [slot.price for slot in slots] == [0.286865, 0.262629]
    assert slots[0].start == datetime(2026, 12, 7, 23, 0, tzinfo=UTC)
    assert slots[0].end == slots[1].start
    assert slots[1].hours == 1


def test_enever_error():
    assert tariff.enever_error({"status": "true", "data": []}) is None
    assert tariff.enever_error({"data": "Token ongeldig", "code": "2"}) is (
        PriceStatus.INVALID_TOKEN
    )
    assert tariff.enever_error({"data": "Limiet bereikt", "code": 6}) is (
        PriceStatus.TOKEN_LIMIT_REACHED
    )
    assert tariff.enever_error({"data": "x", "code": "9"}) is PriceStatus.FETCH_FAILED
    assert tariff.enever_error("<html>") is PriceStatus.FETCH_FAILED


# Enever's supplier codes, as the Enever integration lists them.
ENEVER_CODES = {
    "ANWB": "anwb",
    "BE": "budget",
    "CB": "coolblue",
    "ED": "energiedirect",
    "EE": "easyenergy",
    "EG": "energiek",
    "EN": "eneco",
    "ES": "essent",
    "EVO": "energie_vanons",
    "EZ": "energyzero",
    "FR": "frank",
    "GSL": "groenestroom_lokaal",
    "HE": "hegg",
    "IN": "innova",
    "MDE": "mijndomein",
    "NE": "nextenergy",
    "PE": "pure_energie",
    "QU": "quatt",
    "SS": "samsam",
    "TI": "tibber",
    "VDB": "vandebron",
    "VF": "vattenfall",
    "VON": "vrij_op_naam",
    "WE": "wout",
    "ZP": "zonneplan",
}


def test_enever_codes_match_enevers_list():
    """Every supplier Enever lists has its code, and no other supplier has
    one."""
    assert {
        s.enever_code: s.key for s in tariff.SUPPLIERS if s.enever_code
    } == ENEVER_CODES


def test_enever_integration_attributes():
    """The Enever integration's prices_today list holds datetimes under
    "time"; prices_tomorrow is None until tomorrow's prices are out."""
    start = datetime(2026, 12, 8, 0, 0, tzinfo=AMS)
    attributes = {
        "today_average": 0.3,
        "prices_today": [
            {"time": start + timedelta(hours=hour), "price": price}
            for hour, price in enumerate((0.31, 0.29))
        ],
        "prices_tomorrow": None,
    }
    slots = tariff.find_slot_lists(attributes, AMS)
    assert [slot.price for slot in slots] == [0.31, 0.29]
    assert slots[0].end == slots[1].start


ENTSOE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Publication_MarketDocument xmlns="urn:iec62325.351:tc57wg16:451-3:publicationdocument:7:3">
  <TimeSeries>
    <Period>
      <timeInterval><start>2026-12-06T23:00Z</start><end>2026-12-07T00:00Z</end></timeInterval>
      <resolution>PT15M</resolution>
      <Point><position>1</position><price.amount>100.00</price.amount></Point>
      <Point><position>3</position><price.amount>80</price.amount></Point>
    </Period>
    <Period>
      <resolution>PT15M</resolution>
    </Period>
    <Period>
      <timeInterval><start>2026-12-07T00:00Z</start><end>2026-12-07T01:00Z</end></timeInterval>
      <resolution>P1D</resolution>
    </Period>
    <Period>
      <timeInterval><start>2026-12-07T00:00Z</start><end>2026-12-07T01:00Z</end></timeInterval>
      <resolution>PT60M</resolution>
      <Point><position>x</position><price.amount>1</price.amount></Point>
    </Period>
    <Other/>
  </TimeSeries>
  <TimeSeries>
    <Period>
      <timeInterval><start>2026-12-06T23:00Z</start><end>2026-12-06T23:15Z</end></timeInterval>
      <resolution>PT15M</resolution>
      <Point><position>1</position><price.amount>999</price.amount></Point>
    </Period>
  </TimeSeries>
</Publication_MarketDocument>
"""


def test_parse_entsoe_fills_left_out_positions_and_first_series_wins():
    slots = tariff.parse_entsoe(ENTSOE_XML)
    assert [round(s.price, 3) for s in slots] == [0.1, 0.1, 0.08, 0.08]
    assert slots[0].start == datetime(2026, 12, 6, 23, tzinfo=UTC)
    assert slots[-1].end == datetime(2026, 12, 7, 0, tzinfo=UTC)


def test_parse_entsoe_rejects_bad_xml():
    assert tariff.parse_entsoe("<not xml") == []


def test_parse_entsoe_period_without_points_before_the_first_price():
    xml = """<doc><TimeSeries><Period>
      <timeInterval><start>2026-12-07T00:00Z</start><end>2026-12-07T00:30Z</end></timeInterval>
      <resolution>PT15M</resolution>
      <Point><position>2</position><price.amount>50</price.amount></Point>
    </Period></TimeSeries></doc>"""
    slots = tariff.parse_entsoe(xml)
    assert [(s.start.minute, s.price) for s in slots] == [(15, 0.05)]


# ── Costs ────────────────────────────────────────────────────────────────


def test_costs_turn_market_prices_into_all_in():
    costs = Costs(markup=0.02, energy_tax=0.1, vat_pct=21)
    imports = tariff.apply_costs(_hourly([0.1]), costs)
    assert imports[0].price == pytest.approx(0.22 * 1.21)


def test_feed_in_follows_the_import_price_until_net_metering_ends():
    imports = _hourly([0.30, 0.31, 0.32, 0.33])
    market = _hourly([0.10, 0.11, -0.02])
    feed_in = tariff.FeedIn(
        factor_pct=90, adjust=-0.01, net_metering_until=T0 + timedelta(hours=1)
    )
    slots = tariff.feed_in_slots(imports, market, feed_in)
    # Net metering in the first hour; the formula after it; no market price
    # for the last hour, so no feed-in price either.
    assert [s.price for s in slots] == pytest.approx([0.30, 0.089, -0.028])
    assert feed_in.net_metering(T0)
    assert not feed_in.net_metering(T0 + timedelta(hours=1))
    assert not tariff.FeedIn().net_metering(T0)
    assert [
        s.price for s in tariff.feed_in_slots(imports, market, tariff.FeedIn())
    ] == (pytest.approx([0.10, 0.11, -0.02]))


# ── Battery view ─────────────────────────────────────────────────────────


def test_battery_room_and_available():
    battery = _battery(soc=30)
    assert battery.room_wh == 6000
    assert battery.available_wh == 2000
    assert _battery(soc=95).room_wh == 0
    assert _battery(soc=5).available_wh == 0


# ── Advice ───────────────────────────────────────────────────────────────


def test_no_advice_without_a_price_now():
    assert tariff.advise([], [], T0, _battery(), Economics()) is None


def test_without_a_refill_the_battery_serves_the_dearest_slots():
    # 4000 Wh available at 1000 W covers 4 hourly slots.
    slots = _hourly([0.10, 0.30, 0.40, 0.35, 0.33, 0.20, 0.31])
    battery = _battery()
    now = T0 + timedelta(minutes=5)
    cheap = tariff.advise(slots, [], now, battery, Economics())
    assert cheap.advice is Advice.HOLD
    assert cheap.stored_value is None
    assert cheap.covered_slots == 4
    dear = tariff.advise(slots, [], T0 + timedelta(hours=2), battery, Economics())
    assert dear.advice is Advice.SELF_CONSUME


def test_with_solar_refill_using_the_battery_beats_a_lower_feed_in_price():
    slots = _hourly([0.25, 0.30])
    exports = _hourly([0.05, 0.05])
    battery = _battery(solar_remaining_wh=20000)
    result = tariff.advise(slots, exports, T0, battery, Economics(wear_cost=0.02))
    assert result.advice is Advice.SELF_CONSUME
    # The feed-in price forgone for the solar it takes to refill a kWh,
    # with the losses, plus wear.
    assert result.stored_value == pytest.approx(0.05 / 0.85 + 0.02)
    # Without a feed-in price, a solar refill makes the stored kWh worth
    # only the wear.
    result = tariff.advise(slots, [], T0, battery, Economics())
    assert result.stored_value == 0


def test_grid_refill_holds_the_battery_in_cheap_slots():
    slots = _hourly([0.20, 0.10, 0.40])
    econ = Economics(efficiency=0.8, grid_charge=True)
    # Full battery: no room, so no grid charge; stored value = 0.10 / 0.8.
    battery = _battery(soc=90)
    result = tariff.advise(slots, [], T0, battery, econ)
    assert result.stored_value == pytest.approx(0.125)
    assert result.advice is Advice.SELF_CONSUME
    result = tariff.advise(slots, [], T0 + timedelta(hours=1), battery, econ)
    assert result.advice is Advice.HOLD


def test_grid_charge_in_the_cheapest_slots_when_dearer_ones_follow():
    slots = _hourly([0.30, 0.05, 0.06, 0.40])
    econ = Economics(efficiency=0.8, grid_charge=True, wear_cost=0.02)
    battery = _battery(soc=10)  # 8000 Wh room at 4000 W: two slots
    result = tariff.advise(slots, [], T0 + timedelta(hours=1), battery, econ)
    assert result.advice is Advice.GRID_CHARGE
    assert result.charge_slots == 2
    # Not one of the cheapest slots.
    result = tariff.advise(slots, [], T0, battery, econ)
    assert result.advice is not Advice.GRID_CHARGE


def test_no_grid_charge_without_a_spread_or_when_solar_fills_it():
    econ = Economics(efficiency=0.5, grid_charge=True)
    flat = _hourly([0.10, 0.11])
    result = tariff.advise(flat, [], T0, _battery(soc=10), econ)
    assert result.advice is not Advice.GRID_CHARGE
    last = tariff.advise(flat, [], T0 + timedelta(hours=1), _battery(soc=10), econ)
    assert last.advice is not Advice.GRID_CHARGE
    spread = _hourly([0.05, 0.50])
    sunny = _battery(soc=10, solar_remaining_wh=9000)
    result = tariff.advise(spread, [], T0, sunny, econ)
    assert result.advice is not Advice.GRID_CHARGE


def test_export_when_the_feed_in_price_beats_the_refill_cost():
    slots = _hourly([0.30, 0.10, 0.12])
    exports = _hourly([0.40, 0.02, 0.05])
    battery = _battery(soc=20)  # 1000 Wh available: one slot
    econ = Economics(efficiency=1.0, grid_charge=True, export=True)
    result = tariff.advise(slots, exports, T0, battery, econ)
    assert result.advice is Advice.EXPORT
    # Not the best feed-in slot.
    result = tariff.advise(slots, exports, T0 + timedelta(hours=2), battery, econ)
    assert result.advice is not Advice.EXPORT


def test_no_export_when_selling_is_off_or_nothing_refills():
    slots = _hourly([0.30, 0.10])
    exports = _hourly([0.40, 0.02])
    battery = _battery()
    off = tariff.advise(slots, exports, T0, battery, Economics(grid_charge=True))
    assert off.advice is Advice.SELF_CONSUME
    no_refill = tariff.advise(slots, exports, T0, battery, Economics(export=True))
    assert no_refill.advice is Advice.SELF_CONSUME
    assert no_refill.stored_value is None


# ── Battery schedule ─────────────────────────────────────────────────────


def test_battery_schedule_charges_cheap_and_sells_dear():
    now = T0 + timedelta(minutes=10)
    econ = Economics(grid_charge=True, export=True)
    schedule = tariff.battery_schedule(
        _hourly([0.30, 0.10, 0.40, 0.20]),
        _hourly([0.05, 0.05, 0.35, 0.10]),
        now,
        _battery(),
        econ,
    )
    assert [(s.start, s.advice, s.energy_wh, s.price) for s in schedule] == [
        (T0 + timedelta(hours=1), Advice.GRID_CHARGE, 4000.0, 0.10),
        (T0 + timedelta(hours=2), Advice.EXPORT, 4000.0, 0.35),
    ]


def test_battery_schedule_needs_a_payback_and_the_options():
    now = T0
    # The cheapest slot is the last: nothing dearer after it pays it back.
    assert (
        tariff.battery_schedule(
            _hourly([0.30, 0.20, 0.10]),
            [],
            now,
            _battery(),
            Economics(grid_charge=True),
        )
        == []
    )
    # Solar fills the battery; selling isn't allowed.
    assert (
        tariff.battery_schedule(
            _hourly([0.30, 0.10, 0.40]),
            _hourly([0.5, 0.5, 0.5]),
            now,
            _battery(solar_remaining_wh=9000),
            Economics(grid_charge=True),
        )
        == []
    )
    assert tariff.battery_schedule([], [], now, _battery(), Economics()) == []


def test_battery_schedule_sells_only_above_the_stored_value():
    schedule = tariff.battery_schedule(
        _hourly([0.30, 0.10, 0.40]),
        _hourly([0.05, 0.10, 0.11]),
        T0,
        _battery(soc=90, max_discharge_w=2000),
        Economics(grid_charge=True, export=True),
    )
    # A stored kWh is worth 0.10 / 0.85: no feed-in price beats it.
    assert schedule == []
