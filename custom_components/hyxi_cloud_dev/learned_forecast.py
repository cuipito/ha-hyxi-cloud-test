"""Forecasts the planner learns from the house's own history.

Two guesses, both made from the recorder's hourly statistics over the
user's learning period and made again every LEARN_RELOAD:

- The house's own use per hour of the day, weekdays and weekends apart,
  with recent days counting more (house_use). It is the house power sensor
  less the loads the built-in planner plans itself (the heat pump, the EV
  charger), so they aren't counted twice. Without history the planner keeps
  the Energy Manager's average night use.
- How far the solar forecast is off at each hour of the day (solar_correction):
  the measured solar power over the forecast for the same hours. The
  forecasts are kept here as they come in (SolarForecastLog), since the
  forecast sensors don't keep their past. Hours in which the battery was
  full and the panels may have been held back are left out.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# How often the guesses are made again.
LEARN_RELOAD = timedelta(hours=1)
# A day this many days old counts half as much as today in the house's use.
HALF_LIFE_DAYS = 7.0
# Hours of history a weekday or weekend hour needs before it is used apart;
# with fewer, the same hour on any day is used.
MIN_BUCKET_HOURS = 2
# Forecast hours below this power aren't compared: dawn and dusk say little
# about how far off the forecast is.
SOLAR_MIN_W = 50.0
# Each hour of the day's correction starts as the overall correction and
# moves to its own as its forecast energy grows past this many Wh; the
# overall correction starts at 1 the same way.
SOLAR_PRIOR_WH = 1500.0
# The correction stays within these factors.
FACTOR_MIN = 0.3
FACTOR_MAX = 1.7
# A battery within this many percent of its maximum counts as full.
FULL_MARGIN_PCT = 1.0
STORE_VERSION = 1


def store_key(entry_id: str) -> str:
    """The storage key of an entry's past solar forecasts."""
    return f"{DOMAIN}_learned_forecast_{entry_id}"


async def async_remove_store(hass: HomeAssistant, entry_id: str) -> None:
    """Delete an entry's past solar forecasts."""
    await Store(hass, STORE_VERSION, store_key(entry_id)).async_remove()


def _hour(moment: datetime) -> datetime:
    return moment.replace(minute=0, second=0, microsecond=0)


def _clamp(factor: float) -> float:
    return min(max(factor, FACTOR_MIN), FACTOR_MAX)


# ── The guesses ──────────────────────────────────────────────────────────


@dataclass(frozen=True)
class HouseUse:
    """The house's own use (W) per hour of the day, from its history."""

    # (weekend, hour of the day) -> W, for buckets with enough history.
    by_day_kind: dict[tuple[bool, int], float]
    # Hour of the day -> W, over every day.
    by_hour: dict[int, float]
    days: int

    def at(self, moment: datetime) -> float | None:
        """The use at moment's hour (local time); None without history for
        that hour."""
        key = (moment.weekday() >= 5, moment.hour)
        if key in self.by_day_kind:
            return self.by_day_kind[key]
        return self.by_hour.get(moment.hour)

    def as_dict(self) -> dict[str, Any]:
        """For an entity attribute: the days learned from and the use per
        hour of the day over every day."""
        return {
            "days": self.days,
            "by_hour_w": {hour: round(w) for hour, w in sorted(self.by_hour.items())},
        }


def house_use(
    samples: Iterable[tuple[datetime, float]], now: datetime
) -> HouseUse | None:
    """The house's use per hour from hourly means (local start, W): a mean
    per hour of the day, weekdays and weekends apart, weighting each day by
    its age (HALF_LIFE_DAYS). None without any sample."""
    kinds: dict[tuple[bool, int], list[float]] = {}
    hours: dict[int, list[float]] = {}
    days: set[Any] = set()
    for moment, watts in samples:
        age = max((now - moment).total_seconds(), 0.0) / 86400
        weight = 0.5 ** (age / HALF_LIFE_DAYS)
        for row in (
            kinds.setdefault((moment.weekday() >= 5, moment.hour), [0.0, 0.0, 0.0]),
            hours.setdefault(moment.hour, [0.0, 0.0, 0.0]),
        ):
            row[0] += weight
            row[1] += weight * watts
            row[2] += 1
        days.add(moment.date())
    if not hours:
        return None
    return HouseUse(
        by_day_kind={
            key: total / weight
            for key, (weight, total, count) in kinds.items()
            if count >= MIN_BUCKET_HOURS
        },
        by_hour={hour: total / weight for hour, (weight, total, _) in hours.items()},
        days=len(days),
    )


@dataclass(frozen=True)
class SolarCorrection:
    """How much of the solar forecast came true, per hour of the day."""

    overall: float
    by_hour: dict[int, float]
    hours: int

    def factor(self, hour: int) -> float:
        """The factor for an hour of the day (local)."""
        return self.by_hour.get(hour, self.overall)

    def as_dict(self) -> dict[str, Any]:
        """For an entity attribute."""
        return {
            "overall": round(self.overall, 2),
            "by_hour": {hour: round(f, 2) for hour, f in sorted(self.by_hour.items())},
            "hours_compared": self.hours,
        }


def solar_correction(
    pairs: Iterable[tuple[datetime, float, float]],
) -> SolarCorrection | None:
    """The correction from (local hour start, forecast W, measured W): per
    hour of the day the measured over the forecast energy, drawn towards
    the overall factor while that hour has little forecast energy
    (SOLAR_PRIOR_WH), within FACTOR_MIN and FACTOR_MAX. Hours forecast
    below SOLAR_MIN_W are left out; None when none is left."""
    sums: dict[int, list[float]] = {}
    for moment, forecast, measured in pairs:
        if forecast < SOLAR_MIN_W:
            continue
        row = sums.setdefault(moment.hour, [0.0, 0.0, 0.0])
        row[0] += forecast
        row[1] += measured
        row[2] += 1
    if not sums:
        return None
    forecast_wh = sum(row[0] for row in sums.values())
    measured_wh = sum(row[1] for row in sums.values())
    overall = _clamp((measured_wh + SOLAR_PRIOR_WH) / (forecast_wh + SOLAR_PRIOR_WH))
    return SolarCorrection(
        overall=overall,
        by_hour={
            hour: _clamp(
                (measured + SOLAR_PRIOR_WH * overall) / (forecast + SOLAR_PRIOR_WH)
            )
            for hour, (forecast, measured, _) in sums.items()
        },
        hours=int(sum(row[2] for row in sums.values())),
    )


# ── History ──────────────────────────────────────────────────────────────


async def async_hourly_means(
    hass: HomeAssistant, start: datetime, entity_ids: Iterable[str | None]
) -> dict[str, dict[datetime, float]]:
    """The recorder's hourly means since start of the given entities (power
    in W, temperatures in °C), by hour start (UTC); empty for an entity
    without history, or for all when the recorder can't be read."""
    wanted = {entity_id for entity_id in entity_ids if entity_id}
    means: dict[str, dict[datetime, float]] = {entity_id: {} for entity_id in wanted}
    if not wanted:
        return means
    # Imported here: the recorder isn't loaded where Home Assistant runs
    # without it.
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import (
        statistics_during_period,
    )

    try:
        rows = await get_instance(hass).async_add_executor_job(
            statistics_during_period,
            hass,
            start,
            None,
            wanted,
            "hour",
            {"power": "W", "temperature": "°C"},
            {"mean"},
        )
    # The guesses are only a convenience: any failure means no guess.
    except Exception:  # pylint: disable=broad-exception-caught
        _LOGGER.debug("Energy Manager: history unavailable", exc_info=True)
        return means
    for entity_id, hours in rows.items():
        means[entity_id] = {
            dt_util.utc_from_timestamp(row["start"]): mean
            for row in hours
            if (mean := row.get("mean")) is not None
        }
    return means


@dataclass
class SolarForecastLog:
    """The solar forecast (W) of each hour as last seen before the hour
    ended, kept for the learning period."""

    hours: dict[datetime, float] = field(default_factory=dict)

    def record(self, rows: Iterable[Mapping[str, Any]], now: datetime) -> None:
        """Keep the forecast of now's hour and the coming hours."""
        current = _hour(now)
        for row in rows:
            start = datetime.fromisoformat(row["start"])
            if start >= current:
                self.hours[dt_util.as_utc(start)] = float(row["solar_w"])

    def prune(self, oldest: datetime) -> None:
        """Forget hours before oldest."""
        self.hours = {start: w for start, w in self.hours.items() if start >= oldest}

    def as_data(self) -> dict[str, float]:
        """For the store."""
        return {start.isoformat(): w for start, w in self.hours.items()}

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> SolarForecastLog:
        """From the store; unreadable entries are skipped."""
        hours: dict[datetime, float] = {}
        for key, watts in data.items():
            start = dt_util.parse_datetime(str(key))
            if start is not None and isinstance(watts, int | float):
                hours[dt_util.as_utc(start)] = float(watts)
        return cls(hours)


class LearnedForecasts:
    """The house's use and the solar correction for one planner."""

    def __init__(
        self,
        hass: HomeAssistant,
        planner: Any,
        entry_id: str,
        days: int,
        correct_solar: bool,
    ) -> None:
        """Bind to the planner whose entities are read."""
        self._hass = hass
        self._planner = planner
        self.period = timedelta(days=days)
        self.correct_solar = correct_solar
        self.house: HouseUse | None = None
        self.solar: SolarCorrection | None = None
        self.log = SolarForecastLog()
        self.loaded: datetime | None = None
        self._store: Store[dict[str, Any]] = Store(
            hass, STORE_VERSION, store_key(entry_id)
        )

    async def async_load_store(self) -> None:
        """Pick up the past solar forecasts."""
        data = await self._store.async_load() or {}
        solar = data.get("solar_forecast")
        self.log = SolarForecastLog.from_data(solar if isinstance(solar, dict) else {})

    def record_solar(self, rows: list[dict[str, Any]], now: datetime) -> None:
        """Keep the solar forecast as it comes in, for comparing later."""
        if not rows:
            return
        self.log.record(rows, now)
        self.log.prune(_hour(now) - self.period)
        self._store.async_delay_save(lambda: {"solar_forecast": self.log.as_data()}, 60)

    def corrected(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The forecast rows with the correction applied, when it is on and
        learned."""
        solar = self.solar
        if solar is None or not self.correct_solar:
            return rows
        return [
            row
            | {
                "solar_w": round(
                    row["solar_w"]
                    * solar.factor(
                        dt_util.as_local(datetime.fromisoformat(row["start"])).hour
                    )
                )
            }
            for row in rows
        ]

    def house_w(self, start: datetime) -> float | None:
        """The house's own use (W) in the hour starting at start; None
        without history for it."""
        if self.house is None:
            return None
        return self.house.at(dt_util.as_local(start))

    def attributes(self) -> dict[str, Any]:
        """What was learned, for the plan sensor."""
        return {
            "learn_days": self.period.days,
            "house_use": self.house.as_dict() if self.house else None,
            "solar_correction": self.solar.as_dict() if self.solar else None,
            "solar_correction_on": self.correct_solar,
        }

    async def async_refresh(self, now: datetime) -> None:
        """Learn again when the last guess is older than LEARN_RELOAD."""
        if self.loaded is None or now - self.loaded >= LEARN_RELOAD:
            await self.async_learn(now)

    async def async_learn(self, now: datetime) -> None:
        """Make both guesses from the history over the learning period."""
        self.loaded = now
        planner = self._planner
        house = planner.house_power_entity()
        minus = planner.house_minus_entities()
        pv = planner.pv_power_entities()
        soc = planner.soc_entity()
        means = await async_hourly_means(
            self._hass, now - self.period, [house, *minus, *pv, soc]
        )
        self.house = (
            house_use(
                (
                    (
                        dt_util.as_local(start),
                        max(
                            abs(watts)
                            - sum(abs(means[e].get(start, 0.0)) for e in minus),
                            0.0,
                        ),
                    )
                    for start, watts in means[house].items()
                ),
                now,
            )
            if house
            else None
        )
        self.solar = self._solar(now, means, pv, soc, planner.soc_max())

    def _solar(
        self,
        now: datetime,
        means: dict[str, dict[datetime, float]],
        pv: list[str],
        soc: str | None,
        soc_max: float,
    ) -> SolarCorrection | None:
        if not pv:
            return None
        full = means[soc] if soc else {}
        pairs = []
        for start, forecast in self.log.hours.items():
            if start >= _hour(now) or any(start not in means[e] for e in pv):
                continue
            measured = sum(abs(means[e][start]) for e in pv)
            # A full battery may have held the panels back.
            if (
                measured < forecast
                and full.get(start, 0.0) >= soc_max - FULL_MARGIN_PCT
            ):
                continue
            pairs.append((dt_util.as_local(start), forecast, measured))
        return solar_correction(pairs)
