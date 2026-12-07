"""Reading plans from external optimizers.

Optimizers such as Day Ahead Optimizer, EMHASS, EVCC or Predbat publish their
decisions as Home Assistant entities: a battery power setpoint, a battery mode
option, or a per-load on/off flag or power. These helpers turn such an
entity's state into the values the Energy Manager works with, whatever the
optimizer, so it can carry out the plan within its own safety limits.

No Home Assistant imports: the caller passes the state string, its unit and
when it last changed or was confirmed.
"""

from __future__ import annotations

import math
from collections.abc import Mapping

_ON_STATES = frozenset({"on", "true", "home", "open", "charging"})
_OFF_STATES = frozenset({"off", "false", "not_home", "closed"})

# Energy Manager battery modes an optimizer's mode option can map to.
BATTERY_MODES = frozenset({"charge", "discharge", "self_consume", "idle"})


def _number(state: str | None) -> float | None:
    if state is None:
        return None
    try:
        value = float(state)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def power_w(state: str | None, unit: str | None) -> float | None:
    """A power state in W, from W or kW; None when unreadable."""
    value = _number(state)
    if value is None:
        return None
    if unit is not None and unit.lower() == "kw":
        return value * 1000
    return value


def battery_setpoint_w(
    state: str | None, unit: str | None, positive_is_charge: bool
) -> float | None:
    """An optimizer's battery setpoint as charge-positive W.

    EMHASS publishes discharge as positive, others charge as positive; the
    user's sign setting says which.
    """
    value = power_w(state, unit)
    if value is None:
        return None
    return value if positive_is_charge else -value


def battery_mode(option: str | None, mapping: Mapping[str, str]) -> str | None:
    """The Energy Manager battery mode for an optimizer's mode option, using
    the user's mapping; None for an option the mapping does not cover."""
    if option is None:
        return None
    mode = mapping.get(option)
    return mode if mode in BATTERY_MODES else None


def load_target_w(
    state: str | None,
    unit: str | None,
    nominal_w: float,
    voltage: float = 230.0,
    phases: int = 1,
) -> float | None:
    """An optimizer's request for one load in W: 0 for off, nominal_w for a
    plain on, or its number in W, kW or A. None when unreadable."""
    if state is None:
        return None
    lowered = state.lower()
    if lowered in _ON_STATES:
        return nominal_w
    if lowered in _OFF_STATES:
        return 0.0
    value = _number(state)
    if value is None:
        return None
    if unit == "A":
        return max(value, 0.0) * voltage * phases
    return max(power_w(state, unit) or 0.0, 0.0)


def is_fresh(updated_at: float | None, now: float, timeout_s: float) -> bool:
    """Whether an external entity was updated recently enough to follow."""
    return updated_at is not None and 0 <= now - updated_at <= timeout_s
