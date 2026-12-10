"""Energy Manager decision trace: what the engine decided and why.

After every decision the engine logs one line through this module's logger,
`custom_components.hyxi_cloud_dev.em_debug`, at debug level: the decision,
the reason in words, and the inputs it was made from (SOC, P1, solar, load,
the night target and how it was worked out, the feature switches, the
prices and the AI plan's slot). The EM Decision sensor shows the same
trace as its attributes.

To switch the log on without the rest of the integration's debug output:

    logger:
      logs:
        custom_components.hyxi_cloud_dev.em_debug: debug

The trace only reads the engine; removing this module, its call in
EnergyManagerEngine._async_decide_or_fall_back and EMDecisionSensor in
sensor.py removes it whole.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from .const import mask_sn

if TYPE_CHECKING:
    from .engine import DecisionState, EnergyManagerEngine

_LOGGER = logging.getLogger(__name__)

# The attributes of a trace.
TRACE_KEYS = (
    "reason",
    "mode",
    "last_action",
    "dry_run",
    "inputs",
    "night_target",
    "switches",
    "prices",
    "ai_plan_slot",
    "ev_charger",
)

# Why each decision label was chosen, filled in from the decision's inputs.
_REASONS: dict[str, str] = {
    "emergency_solar_charge": (
        "SOC {soc:.0f}% is at or below the minimum {soc_min:.0f}% (or battery "
        "protection holds it low) and solar makes {solar:.0f} W: charge from solar"
    ),
    "grid_charge_emergency": (
        "SOC {soc:.0f}% is at or below the minimum {soc_min:.0f}% without solar "
        "and grid charging is allowed: charge from the grid"
    ),
    "low_soc_idle": (
        "SOC {soc:.0f}% is at or below the minimum {soc_min:.0f}% without solar "
        "and grid charging is off: hold the battery"
    ),
    "forced_discharge_over_max": (
        "SOC {soc:.0f}% is above the maximum {soc_max:.0f}%: discharge"
    ),
    "export_limit_charge": (
        "Export {export:.0f} W is above the export limit: charge the battery "
        "with the excess"
    ),
    "export_limit_pv_curtail": (
        "Export {export:.0f} W is above the export limit and the battery is "
        "full: curtail solar"
    ),
    "export_limit_pv_resume": "Export is within the limit again: release solar",
    "export_limit_ok": (
        "Export is within the limit again: stop the export-limit charge"
    ),
    "ai_plan_hold": "The AI plan holds the battery now",
    "ai_plan_export_not_allowed": (
        "The AI plan discharges, but export is not allowed: self-consume"
    ),
    "ai_plan_discharge_at_soc_min": (
        "The AI plan discharges, but SOC {soc:.0f}% is at the minimum: hold"
    ),
    "ai_plan_self_consume": "The AI plan self-consumes now",
    "ai_plan_discharge": "The AI plan discharges now",
    "ai_plan_battery_full": (
        "The AI plan charges, but the battery is full: self-consume"
    ),
    "ai_plan_grid_charge": "The AI plan charges now, partly from the grid",
    "ai_plan_charge": "The AI plan charges now",
    "ai_plan_no_charge_power": (
        "The AI plan charges, but there is no power to charge with: self-consume"
    ),
    "big_load_battery_base_only": (
        "Large loads draw {big_load:.0f} W and solar {solar:.0f} W doesn't cover "
        "the house: the battery covers only the rest of the house "
        "({base_load:.0f} W base load)"
    ),
    "big_load_battery_hold": (
        "Large loads draw {big_load:.0f} W and solar {solar:.0f} W doesn't cover "
        "the house: the battery holds (SOC {soc:.0f}%, night target "
        "{night_target:.0f}%) and the grid covers the large loads"
    ),
    "high_load_battery_assist": (
        "Base load {base_load:.0f} W is high and SOC {soc:.0f}% stays above the "
        "night target {night_target:.0f}%: the battery assists"
    ),
    "high_load_grid_only": (
        "Base load {base_load:.0f} W is high but assisting would take SOC "
        "{soc:.0f}% below the night target {night_target:.0f}%: grid only"
    ),
    "night_self_consume": (
        "Night without solar and SOC {soc:.0f}% is above the minimum "
        "{soc_min:.0f}%: self-consume"
    ),
    "night_reserve_hold": (
        "Night without solar and SOC {soc:.0f}% is at the minimum "
        "{soc_min:.0f}%: hold the battery"
    ),
    "night_preserve_idle": (
        "Daytime, SOC {soc:.0f}% is at or below the night target "
        "{night_target:.0f}%, the house imports {p1:.0f} W and solar won't "
        "refill the battery: keep the charge for the night"
    ),
    "solar_battery_full": (
        "Solar {solar:.0f} W and SOC {soc:.0f}% is at the maximum "
        "{soc_max:.0f}%: self-consume"
    ),
    "solar_self_consume": (
        "Solar {solar:.0f} W, no lasting export to charge from (P1 {p1:.0f} W): "
        "self-consume"
    ),
    "solar_export_waiting": (
        "Exporting {export:.0f} W: waiting for more readings before charging"
    ),
    "solar_charge": (
        "Exporting solar: charge the battery with it (P1 {p1:.0f} W, solar "
        "{solar:.0f} W)"
    ),
    "pre_night_charge": (
        "Sunset is near and SOC {soc:.0f}% is below the night target "
        "{night_target:.0f}%: charge from the exported solar"
    ),
    "solar_charge_reduced": (
        "Charging takes power from the grid (P1 {p1:.0f} W): charge at the lowest power"
    ),
    "idle_default": "No rule applies: self-consume",
    "disabled": "The Energy Manager is switched off: self-consume",
    "error": "The decision failed: self-consume as a fallback",
}


def _reason(decision: str, s: DecisionState, night_target: float) -> str:
    """The reason for decision, in words."""
    template = _REASONS.get(decision)
    if template is None:
        return f"Decision {decision!r}"
    return template.format(
        soc=s.soc,
        soc_min=s.soc_min,
        soc_max=s.soc_max,
        solar=s.solar,
        p1=s.p1,
        export=max(0.0, -s.p1),
        big_load=s.big_load,
        base_load=s.base_load,
        night_target=night_target,
    )


def _switch(engine: EnergyManagerEngine, key: str) -> bool:
    return engine._get_ha_state_bool(engine._find_entity_id("switch", key))


def _number(value: Any) -> float | None:
    """value rounded, or None when it isn't a number."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return round(float(value), 4)


def _prices(engine: EnergyManagerEngine) -> dict[str, Any] | None:
    """The prices and the price advice, without a price source None."""
    tariff = getattr(engine._coordinator, "tariff", None)
    if tariff is None:
        return None
    advice = getattr(tariff, "advice", None)
    action = getattr(advice, "advice", None)
    status = tariff.price_attributes().get("status")
    return {
        "price": _number(tariff.current_price()),
        "feed_in_price": _number(tariff.current_feed_in_price()),
        "advice": action if isinstance(action, str) else None,
        "status": status if isinstance(status, str) else None,
    }


def _ai_slot(engine: EnergyManagerEngine) -> dict[str, Any] | None:
    """The AI plan's slot for now, while the plan is followed."""
    planner = getattr(engine._coordinator, "ai_planner", None)
    if planner is None:
        return None
    slot = planner.current_slot()
    return slot.as_dict() if slot is not None else None


def decision_trace(engine: EnergyManagerEngine) -> dict[str, Any]:
    """The last decision, its reason and its inputs."""
    s = engine._last_state
    if s is None:
        return {"reason": _REASONS.get(engine.decision, "No decision yet")}
    night = engine._night_target()
    return {
        "reason": _reason(engine.decision, s, s.night_soc_target),
        "mode": engine.current_mode,
        "last_action": engine.last_action,
        "dry_run": engine.dry_run,
        "inputs": {
            "soc": s.soc,
            "soc_min": s.soc_min,
            "soc_max": s.soc_max,
            "p1_w": round(s.p1),
            "p1_avg_w": round(engine.p1_avg),
            "solar_w": round(s.solar),
            "home_load_w": round(s.home_load),
            "big_load_w": round(s.big_load),
            "base_load_w": round(s.base_load),
            "night": s.is_night,
            "max_charge_w": round(s.max_charge),
            "max_discharge_w": round(s.max_discharge),
        },
        "night_target": {
            "applies": night.applies,
            "soc": round(night.soc, 1),
            "unclamped_soc": round(night.unclamped_soc, 1),
            "wh_needed": round(night.wh_needed),
            "avg_night_load_w": round(night.avg_load_w),
            "hours": round(night.hours, 2),
            "buffer_pct": night.buffer_pct,
            "capacity_wh": round(night.capacity_wh),
            "capacity_source": night.capacity_source,
        },
        "switches": {
            "night_mode": _switch(engine, "em_night_mode"),
            "grid_charge_allowed": _switch(engine, "em_grid_charge_allowed"),
            "export_limiting": _switch(engine, "em_export_limiting"),
            "high_load_battery_assist": _switch(engine, "em_high_load_battery_assist"),
            "follow_ai_plan": bool(engine._get_param("ai_follow_plan")),
            "ev_steering": bool(engine._get_param("ev_steering")),
            "ev_fast_charge": bool(engine._get_param("ev_fast_charge")),
            "ev_charge_level": engine._get_param("ev_charge_level"),
            "ev_ready_by_enabled": bool(engine._get_param("ev_ready_by_enabled")),
        },
        "prices": _prices(engine),
        "ai_plan_slot": _ai_slot(engine),
        "ev_charger": engine.ev.trace() if engine.ev is not None else None,
    }


def log_decision(engine: EnergyManagerEngine) -> None:
    """Log the last decision's trace at debug level."""
    if not _LOGGER.isEnabledFor(logging.DEBUG):
        return
    trace = decision_trace(engine)
    _LOGGER.debug(
        "EM %s DECISION %s -> mode %s: %s | inputs %s | night target %s | "
        "switches %s | prices %s | AI plan slot %s | EV charger %s",
        mask_sn(engine.sn),
        engine.decision,
        trace.get("mode"),
        trace["reason"],
        trace.get("inputs"),
        trace.get("night_target"),
        trace.get("switches"),
        trace.get("prices"),
        trace.get("ai_plan_slot"),
        trace.get("ev_charger"),
    )
