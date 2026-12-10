"""Charging the car by a ready-by time.

The car has to hold its target charge level by the ready time. This module
works out when the charger charges for that, from the prices of the coming
hours: the cheapest hours before the ready time, at the charger's top
power, until the car's need is met. Hours before the ready time without a
price yet (day-ahead prices for tomorrow come out in the afternoon) count
at the average known price, so the charge isn't pushed into dear known
hours while cheaper night hours may still come.

When the time left before the ready time is no more than what the charge
takes at top power (with a margin), the charger has to charge now,
whatever the price. Without any prices that is the only rule: the charge
starts as late as it can, leaving the hours before it to solar.

No Home Assistant imports: ev_charger.py gathers the inputs.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

# The extra time the charge is given before the ready time, for the car
# slowing down near full and the charger's start and stop delays.
MARGIN = timedelta(minutes=30)
# Below this many Wh the car counts as charged.
DONE_WH = 50.0


@dataclass(frozen=True)
class PriceHour:
    """One hour's import price, EUR/kWh."""

    start: datetime
    end: datetime
    price: float


@dataclass(frozen=True)
class ChargeHour:
    """One hour the charger charges in, the energy it takes there and its
    price; estimated when the hour has no price yet."""

    start: datetime
    end: datetime
    energy_wh: float
    price: float
    estimated: bool = False


@dataclass(frozen=True)
class ReadySchedule:
    """When the car charges to be ready in time.

    need_wh is what the charger still has to take; hours the charging
    hours, in time order; short_wh what doesn't fit before the ready time
    even at top power; must_charge_now whether the time left leaves no
    choice."""

    ready: datetime
    need_wh: float
    hours: tuple[ChargeHour, ...]
    short_wh: float
    must_charge_now: bool

    @property
    def done(self) -> bool:
        """Whether the car is at its target."""
        return self.need_wh < DONE_WH

    @property
    def cost(self) -> float:
        """What the charging hours cost, EUR (estimated hours included)."""
        return sum(hour.energy_wh / 1000 * hour.price for hour in self.hours)

    @property
    def energy_wh(self) -> float:
        """What the charging hours take."""
        return sum(hour.energy_wh for hour in self.hours)

    def charging_at(self, when: datetime) -> bool:
        """Whether the charger charges at when: in one of the charging hours,
        or because the time left leaves no choice."""
        if self.done:
            return False
        if self.must_charge_now:
            return True
        return any(hour.start <= when < hour.end for hour in self.hours)

    def as_dict(self) -> dict:
        """The schedule as the trace and the dashboard card show it."""
        return {
            "ready": self.ready.isoformat(),
            "need_kwh": round(self.need_wh / 1000, 2),
            "planned_kwh": round(self.energy_wh / 1000, 2),
            "short_kwh": round(self.short_wh / 1000, 2),
            "cost": round(self.cost, 2),
            "must_charge_now": self.must_charge_now,
            "done": self.done,
            "hours": [
                {
                    "start": hour.start.isoformat(),
                    "end": hour.end.isoformat(),
                    "kwh": round(hour.energy_wh / 1000, 2),
                    "price": round(hour.price, 4),
                    "estimated": hour.estimated,
                }
                for hour in self.hours
            ],
        }


def next_ready(now_local: datetime, hour: int) -> datetime:
    """The next time the local clock reaches hour:00, after now_local."""
    ready = now_local.replace(hour=hour % 24, minute=0, second=0, microsecond=0)
    if ready <= now_local:
        ready += timedelta(days=1)
    return ready


def _hours_before(
    prices: Sequence[PriceHour], now: datetime, ready: datetime
) -> list[tuple[datetime, datetime, float, bool]]:
    """The hours from now to the ready time, cut to that span: the priced
    ones with their price, and the gaps after them at the average known
    price (estimated). None without any price: then nothing is known to
    choose by, and only the time left decides."""
    spans: list[tuple[datetime, datetime, float, bool]] = []
    if not prices:
        return spans
    for hour in sorted(prices, key=lambda h: h.start):
        start, end = max(hour.start, now), min(hour.end, ready)
        if end > start:
            spans.append((start, end, hour.price, False))
    average = sum(h.price for h in prices) / len(prices)
    cursor = max((end for _, end, _, _ in spans), default=now)
    while cursor < ready:
        step = cursor.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        end = min(step, ready)
        spans.append((cursor, end, average, True))
        cursor = end
    return spans


def schedule(
    prices: Sequence[PriceHour],
    now: datetime,
    ready: datetime,
    need_wh: float,
    top_w: float,
) -> ReadySchedule:
    """The charging hours that make the car ready by ready: the cheapest
    hours (the earliest of equals) from now on, each at top power, until
    need_wh is met."""
    need = max(need_wh, 0.0)
    left_s = (ready - now).total_seconds()
    takes_s = need / top_w * 3600 if top_w > 0 else float("inf")
    must = need >= DONE_WH and left_s <= takes_s + MARGIN.total_seconds()
    spans = _hours_before(prices, now, ready)
    left = need if need >= DONE_WH else 0.0
    chosen: list[ChargeHour] = []
    for start, end, price, estimated in sorted(spans, key=lambda s: (s[2], s[0])):
        if left <= 0 or top_w <= 0:
            break
        energy = min(top_w * (end - start).total_seconds() / 3600, left)
        chosen.append(ChargeHour(start, end, energy, price, estimated))
        left -= energy
    chosen.sort(key=lambda hour: hour.start)
    return ReadySchedule(
        ready=ready,
        need_wh=need,
        hours=tuple(chosen),
        short_wh=max(left, 0.0),
        must_charge_now=must,
    )
