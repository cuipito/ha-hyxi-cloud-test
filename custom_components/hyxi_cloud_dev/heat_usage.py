"""The heat pump's guessed use, from its history in the recorder.

HeatPumpUsage reads the heat pump's power (and, when given, the outdoor and
indoor temperature and its COP) over USAGE_HISTORY and makes two guesses
from it (comfort_preview.py): its typical use per hour of the day, and how
its use follows the gap between indoor and outdoor temperature. The
built-in planner and the dashboard card's preview both work from it.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from . import comfort_preview

_LOGGER = logging.getLogger(__name__)

# How much of the heat pump's power history its usage guess is made from,
# and how often that guess is made again.
USAGE_HISTORY = timedelta(days=7)
USAGE_RELOAD = timedelta(hours=1)


class HeatPumpUsage:
    """The heat pump's guessed use for one planner."""

    def __init__(self, hass: HomeAssistant, planner: Any) -> None:
        """Bind to the planner whose heat pump entities are read."""
        self._hass = hass
        self._planner = planner
        self.profile: dict[int, float] = {}
        self.model: comfort_preview.UsageModel | None = None
        self.outdoor_forecast: dict[datetime, float] = {}
        self.loaded: datetime | None = None

    async def async_refresh(self, now: datetime) -> None:
        """Make the guess again when it is older than USAGE_RELOAD."""
        if self.loaded is None or now - self.loaded >= USAGE_RELOAD:
            await self.async_load(now)

    async def async_load(self, now: datetime) -> None:
        """Make the guess from the history over USAGE_HISTORY: the hourly
        mean power per hour of the day, and, with an outdoor temperature
        sensor, how its power follows the gap between indoor and outdoor
        temperature (comfort_preview.fit_usage), with the weather forecast
        to apply that to."""
        self.loaded = now
        planner = self._planner
        power = planner.heat_pump_power_entity
        if not power:
            return
        self.outdoor_forecast = await planner.async_outdoor_forecast(now)
        outdoor, indoor = planner.outdoor_entity, planner.indoor_entity
        cop = planner.heat_pump_cop_entity
        history = await self._async_hourly_means(
            now, {power: "W", outdoor: "°C", indoor: "°C", cop: ""}
        )
        self.profile = comfort_preview.usage_profile(
            (dt_util.as_local(start), mean) for start, mean in history[power].items()
        )
        target = planner.heating_preview_inputs()
        # Without indoor history the house is taken to have been at its
        # target.
        indoor_history = history[indoor] if indoor else {}
        self.model = comfort_preview.fit_usage(
            (
                mean,
                indoor_history.get(start, target[0] if target else 0.0),
                history[outdoor][start],
                history[cop].get(start) if cop else None,
            )
            for start, mean in history[power].items()
            if outdoor
            and start in history[outdoor]
            and (target or start in indoor_history)
        )

    def outdoor(self, starts: list[datetime]) -> list[float] | None:
        """The outdoor temperature of each coming hour: the forecast's, else
        the outdoor sensor's now; None when one is missing."""
        now = self._planner.outdoor_now()
        temps = [self.outdoor_forecast.get(start, now) for start in starts]
        if not temps or any(temp is None for temp in temps):
            return None
        return [float(temp) for temp in temps if temp is not None]

    async def _async_hourly_means(
        self, now: datetime, units: dict[str | None, str]
    ) -> dict[str | None, dict[datetime, float]]:
        """The recorder's hourly means of the given entities, by hour start
        (UTC); empty for an entity without history or when it can't be
        read."""
        entities = {entity_id: unit for entity_id, unit in units.items() if entity_id}
        means: dict[str | None, dict[datetime, float]] = {
            entity_id: {} for entity_id in units
        }
        # Imported here: the recorder isn't loaded where Home Assistant runs
        # without it.
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import (
            statistics_during_period,
        )

        try:
            rows = await get_instance(self._hass).async_add_executor_job(
                statistics_during_period,
                self._hass,
                now - USAGE_HISTORY,
                None,
                set(entities),
                "hour",
                {"power": "W", "temperature": "°C"},
                {"mean"},
            )
        # The guess is only a convenience: any failure means no guess.
        except Exception:  # pylint: disable=broad-exception-caught
            _LOGGER.debug("Heat pump history unavailable", exc_info=True)
            return means
        for entity_id, hours in rows.items():
            means[entity_id] = {
                dt_util.utc_from_timestamp(row["start"]): mean
                for row in hours
                if (mean := row.get("mean")) is not None
            }
        return means
