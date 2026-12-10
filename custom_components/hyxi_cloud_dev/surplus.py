"""Usable solar surplus for loads outside the battery.

Turns the Energy Manager's view of the grid and the battery into a number
other loads can follow (heat pumps on SG-Ready, EV chargers, EVCC, boilers):
the power that could go to them without importing from the grid and without
taking charge the battery still needs.

Sign conventions used here:
  grid_w     positive while importing, negative while exporting (P1).
  battery_w  positive while charging, negative while discharging.

The battery holds back ``max_charge`` while its SOC is below the night
reserve target, ``battery_reserve`` while it is between that target and
``soc_max``, and nothing once it is full. While the Energy Manager follows a
plan, the night reserve target is ``soc_min``: the plan decides the battery,
so only ``battery_reserve`` is held back.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .engine import EnergyManagerEngine

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class SurplusInputs:
    """One snapshot of the readings the surplus is computed from."""

    grid_w: float
    battery_w: float
    soc: float
    soc_max: float
    night_soc_target: float
    max_charge: float
    battery_reserve: float


def battery_hold_back_w(inputs: SurplusInputs) -> float:
    """Charge power the battery keeps before anything counts as surplus."""
    if inputs.soc >= inputs.soc_max:
        return 0.0
    if inputs.soc < inputs.night_soc_target:
        return max(inputs.max_charge, 0.0)
    return max(min(inputs.battery_reserve, inputs.max_charge), 0.0)


def net_surplus_w(inputs: SurplusInputs) -> float:
    """Signed surplus: positive is spare power, negative is a shortfall.

    Export plus what the battery is charging with is what would be free for
    another load; the battery's hold-back comes off that.
    """
    return inputs.battery_w - inputs.grid_w - battery_hold_back_w(inputs)


@dataclass(frozen=True)
class Hysteresis:
    """Thresholds and delays for the surplus-available switch."""

    on_threshold: float
    off_threshold: float
    on_delay: float
    off_delay: float


class SurplusSwitch:
    """On/off with a threshold band and a dwell time on each edge.

    Turns on once the net surplus has stayed at or above ``on_threshold`` for
    ``on_delay`` seconds, and off once it has stayed below ``off_threshold``
    for ``off_delay`` seconds. The off threshold may be negative, so a load
    that has just started (and eaten the export it followed) can keep running
    on a small import or battery draw. An off threshold above the on
    threshold is treated as equal to it.
    """

    def __init__(self) -> None:
        """Start off, with no edge pending."""
        self.is_on = False
        self._pending_since: float | None = None

    def reset(self) -> None:
        """Go off and forget any pending edge."""
        self.is_on = False
        self._pending_since = None

    def update(self, net_w: float, h: Hysteresis, now: float) -> bool:
        """Feed one reading; returns the switch state afterwards."""
        off_threshold = min(h.off_threshold, h.on_threshold)
        if self.is_on:
            wants_change = net_w < off_threshold
            delay = h.off_delay
        else:
            wants_change = net_w >= h.on_threshold
            delay = h.on_delay

        if not wants_change:
            self._pending_since = None
            return self.is_on

        if self._pending_since is None:
            self._pending_since = now
        if now - self._pending_since >= delay:
            self.is_on = not self.is_on
            self._pending_since = None
        return self.is_on


class SurplusTracker:
    """Keeps the usable surplus and surplus-available state for one engine."""

    # Reads the engine's own state helpers, as the EM entities do.
    # pylint: disable=protected-access

    def __init__(self, engine: EnergyManagerEngine) -> None:
        """Bind to the engine whose readings and parameters are used."""
        self._engine = engine
        self._switch = SurplusSwitch()
        self.net_w: float = 0.0

    @property
    def usable_w(self) -> float:
        """Spare power for other loads in W, never below zero."""
        return max(self.net_w, 0.0)

    @property
    def available(self) -> bool:
        """Whether enough surplus has been there long enough to start a load."""
        return self._switch.is_on

    def _inputs(self) -> SurplusInputs:
        """Read grid, battery and SOC limits from the engine."""
        e = self._engine
        grid_w = e.p1_avg if e.has_p1_samples else e._get_p1()
        battery_w = e._get_coordinator_metric("bat_charging", 0)
        battery_w -= e._get_coordinator_metric("bat_discharging", 0)
        return SurplusInputs(
            grid_w=grid_w,
            battery_w=battery_w,
            soc=e._get_soc(),
            soc_max=e._get_protection_param("soc_max", 90),
            night_soc_target=e._soc_needed_for_night(),
            max_charge=e._get_param("max_charge_power"),
            battery_reserve=e._get_param("surplus_battery_reserve"),
        )

    def _hysteresis(self) -> Hysteresis:
        """Read the switch's thresholds and delays from the EM numbers."""
        get = self._engine._get_param
        return Hysteresis(
            on_threshold=get("surplus_on_threshold"),
            off_threshold=get("surplus_off_threshold"),
            on_delay=get("surplus_on_delay"),
            off_delay=get("surplus_off_delay"),
        )

    def update(self, now: float | None = None) -> bool:
        """Recompute from current readings. Returns whether anything
        changed. Stale data, or readings that can't be had, count as no
        surplus."""
        before = (self.net_w, self._switch.is_on)
        readings = None if self._engine.is_stale else self._readings()
        if readings is None:
            self.net_w = 0.0
            self._switch.reset()
        else:
            inputs, hysteresis = readings
            self.net_w = net_surplus_w(inputs)
            self._switch.update(
                self.net_w, hysteresis, time.monotonic() if now is None else now
            )
        return (self.net_w, self._switch.is_on) != before

    def _readings(self) -> tuple[SurplusInputs, Hysteresis] | None:
        """The current inputs and settings, or None if they can't be read."""
        try:
            return self._inputs(), self._hysteresis()
        except Exception:  # pylint: disable=broad-exception-caught
            _LOGGER.debug("EM: surplus inputs unavailable", exc_info=True)
            return None
