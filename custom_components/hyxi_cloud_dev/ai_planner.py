"""The Energy Manager's planner: the built-in plan, explained.

AIPlanner gathers what the plan depends on (prices from the TariffManager,
the battery, solar forecast, outdoor and indoor temperatures, the heat pump
and the car) and has the built-in planner (joint_plan.py) plan the battery,
the EV charger and the heat pump together, every OPTIMIZER_INTERVAL, on
this machine. The engine carries out the battery part while the user's
Follow plan switch is on; this class carries out the heating part while
Steer heating is on, through the thermostat's setpoint. Without a plan for
now, both fall back to the Energy Manager's own rules and the user's own
thermostat target.

Every plan is explained (explain.py): its reasons per hour and an overview,
without a model. An optional AI helper adds two things around the plan,
never instead of it:

- a short summary of the plan in the user's language, at most the user's
  runs per day (explain.summary_request);
- turning a wish in plain language into the planner's settings, checked
  against each setting's range (wishes.py), on the energy_wish service.

Two ways to reach a model:

- A Home Assistant AI Task entity: whichever AI integration the user set up
  in Home Assistant (OpenAI, Google Gemini, Anthropic, Ollama, OpenRouter,
  ...). Home Assistant keeps the provider's key.
- An OpenAI-compatible endpoint: a base URL, model name and optional key,
  for local servers Home Assistant has no integration for (llama.cpp,
  LM Studio, vLLM, LocalAI) or any other compatible service.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, tzinfo
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import (
    ai_plan,
    comfort_preview,
    energy_dashboard,
    explain,
    joint_plan,
    learned_forecast,
    wishes,
)
from .ai_plan import Backend, HeatingAction, Plan, PlanError, PlanSlot
from .const import (
    CONF_EM_AI_API_KEY,
    CONF_EM_AI_BACKEND,
    CONF_EM_AI_CLIMATE_ENTITY,
    CONF_EM_AI_HORIZON,
    CONF_EM_AI_HOUSE_HOURS,
    CONF_EM_AI_HOUSE_POWER_ENTITY,
    CONF_EM_AI_HP_COP_ENTITY,
    CONF_EM_AI_HP_POWER_ENTITY,
    CONF_EM_AI_HP_RATED_W,
    CONF_EM_AI_IMPORT_LIMIT,
    CONF_EM_AI_INDOOR_ENTITY,
    CONF_EM_AI_INTERVAL,
    CONF_EM_AI_LEARN_DAYS,
    CONF_EM_AI_MIN_TEMP,
    CONF_EM_AI_MODEL,
    CONF_EM_AI_NOTES,
    CONF_EM_AI_OUTDOOR_ENTITY,
    CONF_EM_AI_PREHEAT_OFFSET,
    CONF_EM_AI_PV_POWER_ENTITIES,
    CONF_EM_AI_RUNS_PER_DAY,
    CONF_EM_AI_SOLAR_CORRECTION,
    CONF_EM_AI_SOLAR_ENTITY,
    CONF_EM_AI_TASK_ENTITY,
    CONF_EM_AI_URL,
    CONF_EM_AI_WEATHER_ENTITY,
    CONF_EM_TARIFF_EXPORT,
    CONF_EM_TARIFF_GRID_CHARGE,
    DOMAIN,
    EM_AI_DEFAULT_HORIZON,
    EM_AI_DEFAULT_HOUSE_HOURS,
    EM_AI_DEFAULT_INTERVAL,
    EM_AI_DEFAULT_LEARN_DAYS,
    EM_AI_DEFAULT_MIN_TEMP,
    EM_AI_DEFAULT_PREHEAT_OFFSET,
    EM_AI_DEFAULT_RUNS_PER_DAY,
)
from .heat_usage import HeatPumpUsage
from .tariff import to_float

_LOGGER = logging.getLogger(__name__)

TICK = timedelta(minutes=1)
# The user's runs per day count the AI helper's scheduled summaries and
# their retries in any window this long; Replan now and wishes aren't
# counted.
RUN_WINDOW = timedelta(days=1)
STORE_VERSION = 1
REQUEST_TIMEOUT_S = 180
# Wait after a failed summary before asking again.
RETRY_AFTER = timedelta(minutes=15)
# The first run waits for the entities and the first prices.
FIRST_RUN_AFTER = timedelta(minutes=1)
# How often the built-in planner plans again, from what is known then.
OPTIMIZER_INTERVAL = timedelta(minutes=15)
SUMMARY_TASK_NAME = "HYXI Energy Manager plan summary"
WISH_TASK_NAME = "HYXI Energy Manager wish"
# The settings a wish may change: the name the AI helper uses, the entity's
# platform and key, and what it does. Settings whose entity doesn't exist
# are left out; the target temperature only counts while the Energy Manager
# steers the thermostat.
WISH_SETTINGS = (
    (
        "target_temperature",
        "number",
        "ai_target_temperature",
        "Indoor temperature the heat pump heats the house to.",
    ),
    (
        "comfort",
        "number",
        "ai_comfort",
        "Comfort versus cost: 0 keeps the house at the target temperature "
        "whatever the price, 10 heats mostly when power is cheap or free.",
    ),
    (
        "ev_charge_level",
        "number",
        "ev_charge_level",
        "How the car charges: 0 only on solar surplus, 1 to 9 in the "
        "cheapest hours (higher charges sooner), 10 now at full power.",
    ),
    (
        "ev_target_soc",
        "number",
        "ev_target_soc",
        "Charge level (%) the car is charged to.",
    ),
    (
        "ev_ready_by",
        "number",
        "ev_ready_by",
        "Hour of the day (0-23) the car must be charged by. Whole hours "
        "only: for 7:30 give 7.",
    ),
    (
        "ev_ready_by_enabled",
        "switch",
        "ev_ready_by_enabled",
        "Whether the car must reach its charge level by the ready time.",
    ),
)
# The heat pump's draw when its rated power isn't set, for telling whether
# the solar surplus covers it.
HEAT_PUMP_DEFAULT_W = 1000.0

STATUS_WAITING = "waiting"
STATUS_RUNNING = "running"
STATUS_OK = "ok"
STATUS_FAILED = "failed"
STATUS_INVALID = "invalid"
STATUSES = [STATUS_WAITING, STATUS_RUNNING, STATUS_OK, STATUS_FAILED, STATUS_INVALID]


# Errors a run can meet in normal use; anything else is also logged with its
# traceback at debug level.
EXPECTED_ERRORS = (
    TimeoutError,
    aiohttp.ClientError,
    HomeAssistantError,
    KeyError,
    IndexError,
    TypeError,
    ValueError,
)


def describe_error(err: BaseException) -> str:
    """What went wrong, for the log and the plan sensor, without the
    request's URL or key."""
    if isinstance(err, TimeoutError):
        return f"no answer within {REQUEST_TIMEOUT_S} s"
    if isinstance(err, aiohttp.ClientResponseError):
        return f"HTTP {err.status} {err.message}".strip()
    if isinstance(err, aiohttp.ClientConnectionError):
        return "cannot connect to the AI endpoint"
    if isinstance(err, HomeAssistantError) and (text := str(err)):
        return f"{type(err).__name__}: {text}"
    if isinstance(err, KeyError | IndexError):
        return f"unexpected answer format ({type(err).__name__} {err})"
    return type(err).__name__


def run_store_key(entry_id: str) -> str:
    """The storage key of an entry's planner runs and last plan."""
    return f"{DOMAIN}_ai_planner_{entry_id}"


async def async_remove_store(hass: HomeAssistant, entry_id: str) -> None:
    """Delete an entry's planner runs, last plan and past solar forecasts."""
    await Store(hass, STORE_VERSION, run_store_key(entry_id)).async_remove()
    await learned_forecast.async_remove_store(hass, entry_id)


def chat_url(base_url: str) -> str:
    """The chat completions URL for an OpenAI-compatible base URL."""
    url = base_url.strip().rstrip("/")
    return url if url.endswith("/chat/completions") else f"{url}/chat/completions"


class AIPlanner:
    """Plans with the built-in planner, explains the plan and, with an AI
    helper, summarizes it and turns wishes into settings."""

    def __init__(
        self,
        hass: HomeAssistant,
        options: Mapping[str, Any],
        engine: Any,
        tariff: Any,
        entry_id: str,
    ) -> None:
        """Set up from the entry options; nothing runs until start()."""
        self._hass = hass
        self._engine = engine
        self._tariff = tariff
        self.backend = Backend(options.get(CONF_EM_AI_BACKEND, Backend.OPTIMIZER))
        self._task_entity: str | None = options.get(CONF_EM_AI_TASK_ENTITY)
        self._url: str = options.get(CONF_EM_AI_URL, "")
        self._model: str = options.get(CONF_EM_AI_MODEL, "")
        self._api_key: str = options.get(CONF_EM_AI_API_KEY, "")
        self.runs_per_day = max(
            1, int(options.get(CONF_EM_AI_RUNS_PER_DAY, EM_AI_DEFAULT_RUNS_PER_DAY))
        )
        # The user's interval, stretched so the scheduled summaries spread
        # over the day instead of using up the runs per day early.
        self._interval = max(
            timedelta(
                minutes=int(options.get(CONF_EM_AI_INTERVAL, EM_AI_DEFAULT_INTERVAL))
            ),
            RUN_WINDOW / self.runs_per_day,
        )
        self._horizon = timedelta(
            hours=int(options.get(CONF_EM_AI_HORIZON, EM_AI_DEFAULT_HORIZON))
        )
        self._solar_entity: str | None = options.get(CONF_EM_AI_SOLAR_ENTITY)
        self._weather_entity: str | None = options.get(CONF_EM_AI_WEATHER_ENTITY)
        self._outdoor_entity: str | None = options.get(CONF_EM_AI_OUTDOOR_ENTITY)
        self.climate_entity: str | None = options.get(CONF_EM_AI_CLIMATE_ENTITY)
        self._indoor_entity: str | None = options.get(CONF_EM_AI_INDOOR_ENTITY)
        self._hp_power_entity: str | None = options.get(CONF_EM_AI_HP_POWER_ENTITY)
        self._hp_cop_entity: str | None = options.get(CONF_EM_AI_HP_COP_ENTITY)
        self._hp_rated_w = to_float(options.get(CONF_EM_AI_HP_RATED_W))
        self._preheat_offset = float(
            options.get(CONF_EM_AI_PREHEAT_OFFSET, EM_AI_DEFAULT_PREHEAT_OFFSET)
        )
        self._min_temp = float(options.get(CONF_EM_AI_MIN_TEMP, EM_AI_DEFAULT_MIN_TEMP))
        self._house_hours = float(
            options.get(CONF_EM_AI_HOUSE_HOURS, EM_AI_DEFAULT_HOUSE_HOURS)
        )
        self._notes: str = options.get(CONF_EM_AI_NOTES, "")
        self._grid_charge = bool(options.get(CONF_EM_TARIFF_GRID_CHARGE, False))
        self._export = bool(options.get(CONF_EM_TARIFF_EXPORT, False))
        limit = to_float(options.get(CONF_EM_AI_IMPORT_LIMIT))
        self._import_limit_w = limit if limit else None
        self.usage = HeatPumpUsage(hass, self)
        # The house's use and the solar forecast's correction, learned from
        # the history of these sensors; empty for the inverter's own.
        self._house_entity: str | None = options.get(CONF_EM_AI_HOUSE_POWER_ENTITY)
        self._pv_entities: list[str] = list(
            options.get(CONF_EM_AI_PV_POWER_ENTITIES, [])
        )
        self.learned = learned_forecast.LearnedForecasts(
            hass,
            self,
            entry_id,
            int(options.get(CONF_EM_AI_LEARN_DAYS, EM_AI_DEFAULT_LEARN_DAYS)),
            bool(options.get(CONF_EM_AI_SOLAR_CORRECTION, True)),
        )
        # The built-in planner's last plan with its figures and reasons, and
        # whether it placed the car's charge.
        self.joint: joint_plan.JointPlan | None = None
        self.explanation: explain.Explanation | None = None
        self.plans_car = False

        self.status = STATUS_WAITING
        self.error: str | None = None
        self.plan: Plan | None = None
        self.last_run: datetime | None = None
        # Hours with an import price in the last plan; None without a
        # price source.
        self.price_hours: int | None = None
        self._started: datetime | None = None
        self._running = False
        self._sent_setpoint: float | None = None
        self.worth_heating_now: bool | None = None
        self._slot_start: datetime | None = None
        self._callbacks: list[Callable[[], None]] = []
        self._unsub: Callable[[], None] | None = None
        # The AI helper's last summary, when it was written and when the
        # helper was last asked; when its automatic summaries of the last
        # RUN_WINDOW started; kept across restarts and reloads.
        self.summary: str | None = None
        self.summary_at: datetime | None = None
        self.summary_error: str | None = None
        self._summary_asked: datetime | None = None
        self._summarizing = False
        self._auto_runs: list[datetime] = []
        # The last wish and what came of it, and the temporary changes to
        # undo when their time is up.
        self.last_wish: dict[str, Any] | None = None
        self._restores: list[dict[str, Any]] = []
        self._store: Store[dict[str, Any]] = Store(
            hass, STORE_VERSION, run_store_key(entry_id)
        )

    @property
    def has_helper(self) -> bool:
        """Whether an AI helper is set up."""
        return self.backend is not Backend.OPTIMIZER

    @property
    def has_heat_pump(self) -> bool:
        """Whether the user gave a thermostat for the heat pump."""
        return bool(self.climate_entity)

    @property
    def horizon(self) -> timedelta:
        """How far ahead the planner looks."""
        return self._horizon

    @property
    def heat_pump_power_entity(self) -> str | None:
        """The heat pump's power sensor, when given."""
        return self._hp_power_entity

    @property
    def heat_pump_cop_entity(self) -> str | None:
        """The heat pump's COP sensor, when given."""
        return self._hp_cop_entity

    @property
    def outdoor_entity(self) -> str | None:
        """The outdoor temperature sensor, when given."""
        return self._outdoor_entity

    @property
    def indoor_entity(self) -> str | None:
        """The indoor temperature sensor, when given."""
        return self._indoor_entity

    def house_power_entity(self) -> str | None:
        """The house's power sensor: the user's, else the inverter's own."""
        return self._house_entity or self._engine.own_sensor("home_load")

    def house_minus_entities(self) -> list[str]:
        """The loads the built-in planner plans itself, left out of the
        house's own use: the heat pump while its use is planned, and the
        steered EV charger."""
        entities = []
        if self._hp_power_entity and self.heating_preview_inputs() is not None:
            entities.append(self._hp_power_entity)
        ev = getattr(self._engine, "ev", None)
        if ev is not None:
            entities.append(ev.config.power_entity)
        return entities

    def pv_power_entities(self) -> list[str]:
        """The measured solar power sensors: the user's, else the
        inverter's own PV and the Energy Manager's other PV inverters."""
        if self._pv_entities:
            return self._pv_entities
        own = self._engine.own_sensor("ppv")
        return [*([own] if own else []), *self._engine.extra_pv_entities]

    def soc_entity(self) -> str | None:
        """The battery's charge level sensor."""
        return self._engine.own_sensor("batSoc")

    def soc_max(self) -> float:
        """The battery's maximum charge level, %."""
        return self._engine.battery_view().soc_max

    def outdoor_now(self) -> float | None:
        """The outdoor temperature now, from its sensor."""
        return self._number(self._outdoor_entity)

    async def async_outdoor_forecast(self, now: datetime) -> dict[datetime, float]:
        """The weather entity's outdoor temperature per coming hour (by the
        hour's start), when a weather entity is given."""
        if not self._weather_entity:
            return {}
        return {
            datetime.fromisoformat(row["start"]): row["temp_c"]
            for row in await self._async_weather(now)
        }

    def heating_preview_inputs(self) -> tuple[float, float, float] | None:
        """The target, minimum temperature and heat pump power (rated, else
        HEAT_PUMP_DEFAULT_W) the comfort preview works from; None without a
        heat pump or a target."""
        target = self.target_temperature() if self.has_heat_pump else None
        if target is None:
            return None
        return target, self._min_temp, self._hp_rated_w or HEAT_PUMP_DEFAULT_W

    # ── Lifecycle ────────────────────────────────────────────────────────

    async def async_load(self) -> None:
        """Pick up the AI helper's runs, its last summary, the temporary
        changes to undo and the learned forecasts' store from before a
        restart or reload."""
        await self.learned.async_load_store()
        data = await self._store.async_load() or {}
        runs = [dt_util.parse_datetime(str(value)) for value in data.get("runs", [])]
        self._auto_runs = sorted(when for when in runs if when is not None)
        if self._auto_runs:
            self._summary_asked = self._auto_runs[-1]
        summary = data.get("summary")
        created = dt_util.parse_datetime(str(data.get("summary_at")))
        if self.has_helper and isinstance(summary, str) and created is not None:
            self.summary, self.summary_at = summary, created
        self._restores = [
            restore
            for restore in data.get("restores", [])
            if isinstance(restore, dict)
            and dt_util.parse_datetime(str(restore.get("until"))) is not None
        ]

    async def _async_save(self) -> None:
        await self._store.async_save(
            {
                "runs": [when.isoformat() for when in self._auto_runs],
                "summary": self.summary,
                "summary_at": self.summary_at.isoformat() if self.summary_at else None,
                "restores": self._restores,
            }
        )

    def runs_in_window(self, now: datetime) -> int:
        """Automatic summaries in the RUN_WINDOW up to now."""
        self._auto_runs = [when for when in self._auto_runs if now - when < RUN_WINDOW]
        return len(self._auto_runs)

    def start(self) -> None:
        """Pick up the saved runs, summary and changes, and start the minute
        tick."""
        self._started = dt_util.utcnow()
        self._hass.async_create_task(self.async_load(), eager_start=True)
        self._unsub = async_track_time_interval(self._hass, self._tick, TICK)

    def stop(self) -> None:
        """Stop the tick."""
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    def register_update_callback(self, cb: Callable[[], None]) -> None:
        """Call cb whenever the plan or the status changes."""
        self._callbacks.append(cb)

    def unregister_update_callback(self, cb: Callable[[], None]) -> None:
        """Stop calling cb."""
        if cb in self._callbacks:
            self._callbacks.remove(cb)

    def _notify(self) -> None:
        for cb in list(self._callbacks):
            cb()

    # ── Results ──────────────────────────────────────────────────────────

    def current_slot(self, now: datetime | None = None) -> PlanSlot | None:
        """The plan's slot for now; None without a plan that covers now."""
        if self.plan is None:
            return None
        return self.plan.slot_at(now or dt_util.utcnow())

    def plan_attributes(self) -> dict[str, Any]:
        """The plan, its explanation and the last run, for the plan sensor."""
        plan = self.plan
        return {
            "backend": self.backend.value,
            "last_run": self.last_run.isoformat() if self.last_run else None,
            "error": self.error,
            "price_hours": self.price_hours,
            "runs_per_day": self.runs_per_day,
            "runs_last_24h": self.runs_in_window(dt_util.utcnow()),
            "summary": plan.summary if plan else None,
            "explanation": self.explanation_attributes(),
            "wish": self.last_wish,
            "created": plan.created.isoformat() if plan else None,
            "expected_cost": plan.expected_cost if plan else None,
            "slots": [slot.as_dict() for slot in plan.slots] if plan else [],
            "loads": [load.as_dict() for load in plan.loads] if plan else [],
            "joint": self.joint_attributes(),
            "forecasts": self.learned.attributes(),
        }

    def explanation_attributes(self) -> dict[str, Any]:
        """The plan's overview and the AI helper's summary of it."""
        tz = dt_util.get_default_time_zone()
        explanation = self.explanation if self.plan is not None else None
        return {
            "overview": explanation.overview.as_dict(tz) if explanation else None,
            "ai_summary": self.summary,
            "ai_summary_at": self.summary_at.isoformat() if self.summary_at else None,
            "ai_error": self.summary_error,
            "wishes": self.has_helper,
        }

    def joint_attributes(self) -> dict[str, Any] | None:
        """The built-in planner's figures for its plan, with each hour's
        reasons; None without one."""
        joint = self.joint if self.plan is not None else None
        if joint is None:
            return None
        tz = dt_util.get_default_time_zone()
        reasons = (
            explain.hour_attributes(self.explanation, tz)
            if self.explanation is not None
            else [[] for _ in joint.hours]
        )
        return {
            "cost": round(joint.cost, 2),
            "unmanaged_cost": round(joint.unmanaged_cost, 2),
            "saving": round(joint.saving, 2),
            "car_planned_kwh": round(joint.car_planned_wh / 1000, 1),
            "car_short_kwh": round(joint.car_short_wh / 1000, 1),
            "plans_car": self.plans_car,
            "summary": self.summary,
            "overview": self.explanation.overview.as_dict(tz)
            if self.explanation is not None
            else None,
            "hours": [
                hour.as_dict() | {"reasons": why}
                for hour, why in zip(joint.hours, reasons, strict=True)
            ],
        }

    # ── Tick ─────────────────────────────────────────────────────────────

    @callback
    def _tick(self, now: datetime) -> None:
        if self.plan is not None and self.plan.end <= now:
            self.plan = None
        slot = self.current_slot(now)
        slot_start = slot.start if slot else None
        if slot_start != self._slot_start:
            # The sensors show the slot for now.
            self._slot_start = slot_start
            self._notify()
        if not self._running and self._run_due(now):
            self.request_run(automatic=True)
        if self._restores:
            self._hass.async_create_background_task(
                self.async_restore(now), "hyxi_cloud_dev wish restore"
            )
        self._hass.async_create_background_task(
            self.async_apply_heating(now), "hyxi_cloud_dev AI heating"
        )

    def _run_due(self, now: datetime) -> bool:
        if self._started is not None and now - self._started < FIRST_RUN_AFTER:
            return False
        return self.last_run is None or now - self.last_run >= OPTIMIZER_INTERVAL

    def _summary_due(self, now: datetime) -> bool:
        """Whether the AI helper should summarize the plan now: there is a
        plan, the runs per day aren't used up, the last try wasn't just now
        and the summary is older than the user's interval."""
        if not self.has_helper or self.plan is None or self._summarizing:
            return False
        if self.runs_in_window(now) >= self.runs_per_day:
            return False
        if self._summary_asked is not None and now - self._summary_asked < RETRY_AFTER:
            return False
        return self.summary_at is None or now - self.summary_at >= self._interval

    @callback
    def request_run(self, *, automatic: bool = False) -> None:
        """Plan now, unless a plan is being made; then have the AI helper
        summarize it when a summary is due, or always when the user asked
        (Replan now, a wish), which isn't counted in the runs per day."""
        if self._running:
            return
        self._running = True
        self.status = STATUS_RUNNING
        self._notify()
        self._hass.async_create_background_task(
            self.async_run(automatic=automatic), "hyxi_cloud_dev plan"
        )

    async def async_run(self, *, automatic: bool = False) -> None:
        """Make a plan, explain it, and have it summarized when due."""
        now = dt_util.utcnow()
        self.last_run = now
        try:
            plan = await self._async_joint_plan(now)
        except PlanError as err:
            self.status = STATUS_INVALID
            self.error = str(err)
            _LOGGER.warning("Energy Manager: no plan: %s", err)
        except Exception as err:  # pylint: disable=broad-exception-caught
            self.status = STATUS_FAILED
            self.error = describe_error(err)
            _LOGGER.warning("Energy Manager: planning failed: %s", self.error)
            if not isinstance(err, EXPECTED_ERRORS):
                _LOGGER.debug("The planner's error", exc_info=err)
        else:
            self.plan = plan
            self.status = STATUS_OK
            self.error = None
            _LOGGER.debug(
                "Energy Manager: new plan, %d slot(s) until %s",
                len(plan.slots),
                plan.end.isoformat(),
            )
        finally:
            self._running = False
        self._notify()
        if self.plan is not None and (
            (not automatic and self.has_helper) or self._summary_due(now)
        ):
            await self.async_summarize(automatic=automatic)

    # ── AI helper ────────────────────────────────────────────────────────

    async def async_summarize(self, *, automatic: bool = False) -> None:
        """Have the AI helper write a short summary of the plan in the
        user's language; the last good one stays when it fails."""
        if self.joint is None or self.explanation is None or self._summarizing:
            return
        self._summarizing = True
        now = dt_util.utcnow()
        self._summary_asked = now
        if automatic:
            self._auto_runs.append(now)
        tz = dt_util.get_default_time_zone()
        system, message = explain.summary_request(
            explain.facts(self.explanation, self.joint, tz),
            self._hass.config.language,
            self._notes,
        )
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT_S):
                answer = await self._async_ask(
                    system, message, SUMMARY_TASK_NAME, json_answer=False
                )
            text = explain.plain_text(answer)
            if not text:
                raise PlanError("the AI helper's summary is empty")
        except Exception as err:  # pylint: disable=broad-exception-caught
            self.summary_error = (
                str(err) if isinstance(err, PlanError) else describe_error(err)
            )
            _LOGGER.warning(
                "Energy Manager: the AI helper's summary failed: %s",
                self.summary_error,
            )
            if not isinstance(err, (*EXPECTED_ERRORS, PlanError)):
                _LOGGER.debug("The AI helper's error", exc_info=err)
        else:
            self.summary, self.summary_at, self.summary_error = text, now, None
        finally:
            self._summarizing = False
        await self._async_save()
        self._notify()

    def wish_settings(self) -> list[wishes.WishSetting]:
        """The settings a wish may change, as they are now."""
        settings = []
        for key, domain, em_key, description in WISH_SETTINGS:
            if key == "target_temperature" and not (
                self.has_heat_pump and self._steering()
            ):
                continue
            entity_id = self._engine.setting_entity(domain, em_key)
            state = self._hass.states.get(entity_id) if entity_id else None
            if entity_id is None or state is None:
                continue
            attributes = state.attributes
            settings.append(
                wishes.WishSetting(
                    key=key,
                    entity_id=entity_id,
                    domain=domain,
                    description=description,
                    current=state.state == "on"
                    if domain == "switch"
                    else to_float(state.state),
                    minimum=to_float(attributes.get("min")),
                    maximum=to_float(attributes.get("max")),
                    step=to_float(attributes.get("step")),
                    unit=attributes.get("unit_of_measurement"),
                )
            )
        return settings

    async def async_wish(self, text: str) -> dict[str, Any]:
        """Have the AI helper turn a wish into setting changes, check them,
        make them and plan again. Raises WishError when the wish can't be
        used; nothing is changed then."""
        if not self.has_helper:
            raise wishes.WishError("no AI helper is set up")
        if not text.strip():
            raise wishes.WishError("the wish is empty")
        settings = self.wish_settings()
        tz = dt_util.get_default_time_zone()
        now = dt_util.utcnow()
        system, message = wishes.wish_request(
            text,
            settings,
            dt_util.as_local(now),
            self._hass.config.language,
            self._notes,
        )
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT_S):
                answer = await self._async_ask(
                    system, message, WISH_TASK_NAME, json_answer=True
                )
            wish = wishes.parse_wish(
                ai_plan.extract_json(answer), settings, dt_util.utcnow(), tz
            )
        except (wishes.WishError, PlanError) as err:
            self._record_wish(text, now, error=str(err))
            raise wishes.WishError(str(err)) from err
        except Exception as err:  # pylint: disable=broad-exception-caught
            error = describe_error(err)
            self._record_wish(text, now, error=error)
            raise wishes.WishError(error) from err
        for change in wish.changes:
            await self._async_set(change.setting, change.value)
            self._remember_restore(change)
        result = self._record_wish(text, now, wish=wish)
        await self._async_save()
        _LOGGER.info("Energy Manager: a wish changed %d setting(s)", len(wish.changes))
        if wish.changes:
            self.request_run()
        return result

    def _record_wish(
        self,
        text: str,
        now: datetime,
        *,
        wish: wishes.Wish | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        self.last_wish = {
            "text": text.strip()[: wishes.WISH_LIMIT],
            "at": now.isoformat(),
            "reply": wish.reply if wish else None,
            "changes": [change.as_dict() for change in wish.changes] if wish else [],
            "error": error,
        }
        self._notify()
        return self.last_wish

    def _remember_restore(self, change: wishes.Change) -> None:
        """Note a temporary change to undo at its end; a lasting change
        drops an earlier one's undo for the same setting."""
        entity_id = change.setting.entity_id
        earlier = next((r for r in self._restores if r["entity_id"] == entity_id), None)
        self._restores = [r for r in self._restores if r["entity_id"] != entity_id]
        if change.until is None:
            return
        self._restores.append(
            {
                "entity_id": entity_id,
                "domain": change.setting.domain,
                "restore": earlier["restore"] if earlier else change.setting.current,
                "value": change.value,
                "until": change.until.isoformat(),
            }
        )

    async def async_restore(self, now: datetime) -> None:
        """Undo the temporary changes whose time is up, unless the setting
        was changed again since."""
        due = [
            r
            for r in self._restores
            if (until := dt_util.parse_datetime(str(r["until"]))) is not None
            and until <= now
        ]
        if not due:
            return
        self._restores = [r for r in self._restores if r not in due]
        for restore in due:
            state = self._hass.states.get(restore["entity_id"])
            if state is None or restore["restore"] is None:
                continue
            if restore["domain"] == "switch":
                unchanged = (state.state == "on") == restore["value"]
            else:
                unchanged = to_float(state.state) == restore["value"]
            if unchanged:
                await self._async_set(
                    wishes.WishSetting(
                        "", restore["entity_id"], restore["domain"], "", None
                    ),
                    restore["restore"],
                )
        await self._async_save()
        self.request_run()

    async def _async_set(self, setting: wishes.WishSetting, value: Any) -> None:
        if setting.is_switch:
            await self._hass.services.async_call(
                "switch",
                "turn_on" if value else "turn_off",
                {"entity_id": setting.entity_id},
                blocking=True,
            )
            return
        await self._hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": setting.entity_id, "value": value},
            blocking=True,
        )

    # ── Built-in planner ─────────────────────────────────────────────────

    async def _async_joint_plan(self, now: datetime) -> Plan:
        """A plan for the battery, the EV charger and the heat pump together
        (joint_plan.py), worked out in the executor, with its reasons."""
        inputs = await self._async_joint_inputs(now)
        joint = await self._hass.async_add_executor_job(joint_plan.solve, inputs)
        self.joint = joint
        self.explanation = explain.explain(inputs, joint)
        _LOGGER.debug(
            "Energy Manager: built-in plan for %d hour(s), cost %.2f EUR, "
            "without steering %.2f EUR",
            len(joint.hours),
            joint.cost,
            joint.unmanaged_cost,
        )
        return self.explanation.annotate(
            joint.as_plan(now), dt_util.get_default_time_zone()
        )

    async def _async_joint_inputs(self, now: datetime) -> joint_plan.PlanInputs:
        """The coming hours with their prices, solar, house use and the heat
        pump's use, the battery, the car and the import limit."""
        if self._tariff is None:
            raise PlanError("the built-in planner needs the dynamic prices")
        rows = ai_plan.hourly_prices(
            self._tariff.import_slots, self._tariff.export_slots, now, self._horizon
        )
        self.price_hours = len(rows)
        if not rows:
            raise PlanError("no electricity prices for the coming hours")
        tz = dt_util.get_default_time_zone()
        solar = {
            datetime.fromisoformat(row["start"]): float(row["solar_w"])
            for row in await self._async_solar_forecast(tz, now)
        }
        starts = [datetime.fromisoformat(row["start"]) for row in rows]
        heat = await self._async_heat_use(now, starts)
        thermal = self._thermal(starts)
        battery = self._engine.battery_view()
        econ = self._tariff.economics
        hours: list[joint_plan.Hour] = []
        for index, (row, start) in enumerate(zip(rows, starts, strict=True)):
            begin = max(start, now)
            length = (start + ai_plan.SLOT - begin).total_seconds() / 3600
            floor_w, target_w, preheat_w = heat[index]
            hours.append(
                joint_plan.Hour(
                    start=begin,
                    end=start + ai_plan.SLOT,
                    import_price=row["import"],
                    export_price=row["export"] if row["export"] is not None else 0.0,
                    solar_wh=solar.get(start, 0.0) * length,
                    base_wh=self._house_w(start, battery.load_w) * length,
                    heat_floor_wh=floor_w * length,
                    heat_target_wh=target_w * length,
                    heat_preheat_wh=preheat_w * length,
                )
            )
        heat_spec = (
            joint_plan.HeatSpec(self._comfort(), self._preheat_offset > 0, thermal)
            if self.heating_preview_inputs() is not None
            else None
        )
        return joint_plan.PlanInputs(
            hours=tuple(hours),
            battery=joint_plan.BatterySpec(
                capacity_wh=battery.capacity_wh,
                soc=battery.soc,
                soc_min=battery.soc_min,
                soc_max=battery.soc_max,
                max_charge_w=battery.max_charge_w,
                max_discharge_w=battery.max_discharge_w,
                efficiency=econ.efficiency,
                wear_cost=econ.wear_cost,
                grid_charge=self._grid_charge,
                export=self._export,
            ),
            car=self._car_spec(now, starts),
            heat=heat_spec,
            import_limit_w=self._site_import_limit(),
        )

    def _house_w(self, start: datetime, fallback: float) -> float:
        """The house's own use (W) in an hour: learned from its history,
        else the Energy Manager's average night use."""
        learned = self.learned.house_w(start)
        return fallback if learned is None else learned

    async def _async_heat_use(
        self, now: datetime, starts: list[datetime]
    ) -> list[tuple[float, float, float]]:
        """The heat pump's power (W) per coming hour at the comfort floor, at
        the target and when preheating: by the temperature model with the
        outdoor temperature of every hour; else its typical use at that hour
        of the day, else its rated power, for heating to the target (and
        nothing at the floor). Zeros without a heat pump or a target."""
        inputs = self.heating_preview_inputs()
        if inputs is None:
            return [(0.0, 0.0, 0.0)] * len(starts)
        target, minimum, rated_w = inputs
        await self.usage.async_refresh(now)
        local = [dt_util.as_local(start) for start in starts]
        outdoor = self.usage.outdoor(local)
        model = self.usage.model
        if model is not None and outdoor is not None:
            floor = ai_plan.comfort_floor(target, minimum, self._comfort())
            return [
                (
                    model.kwh(floor, temp) * 1000,
                    model.kwh(target, temp) * 1000,
                    model.kwh(target + self._preheat_offset, temp) * 1000,
                )
                for temp in outdoor
            ]
        usage = comfort_preview.guessed_usage(local, self.usage.profile)
        watts = [kwh * 1000 for kwh in usage] if usage else [rated_w] * len(starts)
        return [(0.0, w, w) for w in watts]

    def _thermal(self, starts: list[datetime]) -> joint_plan.ThermalSpec | None:
        """The house as a heat battery, when there is a heat pump, the
        temperature model fitted on its history, the outdoor temperature of
        every hour and the indoor temperature now. Its heat demand line is
        the heat loss and, times the house's time constant, its capacity;
        without a COP line the model counts electricity as heat (COP 1)."""
        inputs = self.heating_preview_inputs()
        model = self.usage.model
        if inputs is None or model is None:
            return None
        outdoor = self.usage.outdoor([dt_util.as_local(start) for start in starts])
        indoor = self.indoor_now()
        if outdoor is None or indoor is None:
            return None
        target, minimum, rated_w = inputs
        slope = model.demand.slope
        cops = tuple(model.cop_at(temp) or 1.0 for temp in outdoor)
        return joint_plan.ThermalSpec(
            indoor=indoor,
            target=target,
            floor=ai_plan.comfort_floor(target, minimum, self._comfort()),
            top=target + self._preheat_offset,
            loss_base_w=model.demand.base,
            loss_w_per_c=slope,
            capacity_wh_per_c=slope * self._house_hours,
            max_heat_w=rated_w * min(cops),
            outdoor=tuple(outdoor),
            cop=cops,
        )

    def indoor_now(self) -> float | None:
        """The indoor temperature now: its sensor, else the thermostat's."""
        indoor = self._number(self._indoor_entity)
        if indoor is None:
            indoor = self._number(self.climate_entity, "current_temperature")
        return indoor

    def _car_spec(
        self, now: datetime, starts: list[datetime]
    ) -> joint_plan.CarSpec | None:
        """The car's charge for the plan, when the plan places it: EV
        steering on, a charge level from 1 to 9 (or 0 with Charge by ready
        time on), the car's charge level known and no car connected entity
        saying it is unplugged. Its ready time is the next time the clock
        reaches the EV ready-by hour."""
        ev = getattr(self._engine, "ev", None)
        self.plans_car = False
        if ev is None or not ev.steering or ev.connected() is False:
            return None
        level = ev.charge_level
        if level >= 10 or (level == 0 and not ev.ready_by_enabled):
            return None
        car = ev.car()
        if car is None:
            return None
        self.plans_car = True
        config = ev.config
        ready = ev.ready_time(now)
        return joint_plan.CarSpec(
            entity_id=config.switch_entity,
            need_wh=car.need_kwh / comfort_preview.EV_CHARGE_EFFICIENCY * 1000,
            top_w=config.watts(config.top_current_a),
            min_w=config.watts(config.min_current_a),
            ready_index=sum(1 for start in starts if start < ready),
        )

    def _site_import_limit(self) -> float | None:
        """The most the site may import: the planner's import limit, else
        the EV charger's main fuse on its phases."""
        if self._import_limit_w is not None:
            return self._import_limit_w
        ev = getattr(self._engine, "ev", None)
        if ev is not None and ev.config.main_fuse_a:
            config = ev.config
            return config.main_fuse_a * config.voltage * config.phases
        return None

    # ── Model ────────────────────────────────────────────────────────────

    async def _async_ask(
        self, system: str, message: str, task_name: str, *, json_answer: bool
    ) -> Any:
        """The AI helper's answer: JSON when json_answer, else text."""
        if self.backend is Backend.OPENAI:
            return await self._async_ask_openai(system, message, json_answer)
        data: dict[str, Any] = {
            "task_name": task_name,
            "instructions": f"{system}\n\n{message}",
        }
        if self._task_entity:
            data["entity_id"] = self._task_entity
        response = await self._hass.services.async_call(
            "ai_task",
            "generate_data",
            data,
            blocking=True,
            return_response=True,
        )
        return (response or {})["data"]

    async def _async_ask_openai(
        self, system: str, message: str, json_answer: bool
    ) -> Any:
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": message},
            ],
            "temperature": 0.2,
        }
        if json_answer:
            body["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        session = async_get_clientsession(self._hass)
        url = chat_url(self._url)
        async with session.post(url, json=body, headers=headers) as response:
            if response.status == 400 and json_answer:
                # Some servers don't take response_format; the prompt asks
                # for JSON anyway.
                body.pop("response_format")
                async with session.post(url, json=body, headers=headers) as retry:
                    retry.raise_for_status()
                    payload = await retry.json(content_type=None)
            else:
                response.raise_for_status()
                payload = await response.json(content_type=None)
        return payload["choices"][0]["message"]["content"]

    # ── Inputs ───────────────────────────────────────────────────────────

    def _comfort(self) -> float:
        """The comfort level (10 comfort first) the slider asks for."""
        return ai_plan.comfort_level(float(self._engine.em_param("ai_comfort")))

    def _number(self, entity_id: str | None, attribute: str | None = None) -> Any:
        state = self._hass.states.get(entity_id) if entity_id else None
        if state is None:
            return None
        return to_float(state.attributes.get(attribute) if attribute else state.state)

    def _steering(self) -> bool:
        return bool(self._engine.em_param("ai_steer_heating"))

    def target_temperature(self) -> float | None:
        """The indoor target: the Energy Manager's own target while it steers
        the thermostat, else the thermostat's."""
        if self._steering():
            return float(self._engine.em_param("ai_target_temperature"))
        return self._number(self.climate_entity, "temperature")

    async def _async_solar_forecast(
        self, tz: tzinfo, now: datetime
    ) -> list[dict[str, Any]]:
        """The forecast sensor's hourly solar power; without one, the Energy
        dashboard's solar forecast. The forecast is kept for learning how far
        off it is, and comes corrected by what was learned
        (learned_forecast.py)."""
        if self._solar_entity:
            state = self._hass.states.get(self._solar_entity)
            attributes: Mapping[str, Any] = state.attributes if state else {}
        else:
            attributes = {
                "wh_hours": await energy_dashboard.async_solar_forecast(self._hass)
            }
        rows = ai_plan.parse_solar_forecast(attributes, tz, now, self._horizon)
        await self.learned.async_refresh(now)
        self.learned.record_solar(rows, now)
        return self.learned.corrected(rows)

    async def _async_weather(self, now: datetime) -> list[dict[str, Any]]:
        try:
            response = await self._hass.services.async_call(
                "weather",
                "get_forecasts",
                {"entity_id": self._weather_entity, "type": "hourly"},
                blocking=True,
                return_response=True,
            )
        except HomeAssistantError:
            return []
        entity_forecast: Any = (response or {}).get(self._weather_entity or "")
        forecast = (
            entity_forecast.get("forecast")
            if isinstance(entity_forecast, dict)
            else None
        )
        return ai_plan.hourly_temperatures(
            forecast if isinstance(forecast, list) else [],
            dt_util.get_default_time_zone(),
            now,
            self._horizon,
        )

    # ── Heating ──────────────────────────────────────────────────────────

    def heating_action(self, now: datetime | None = None) -> HeatingAction | None:
        """The plan's heating action for now."""
        slot = self.current_slot(now)
        return slot.heating if slot else None

    def _max_heating_price(self, now: datetime) -> float | None:
        """The comfort setting's price limit over the coming hours."""
        prices = (
            [
                row["import"]
                for row in ai_plan.hourly_prices(
                    self._tariff.import_slots, [], now, self._horizon
                )
            ]
            if self._tariff is not None
            else []
        )
        return ai_plan.max_heating_price(prices, self._comfort())

    def _energy_free(self, now: datetime) -> bool:
        """Whether heating now costs nothing: the import price is zero or
        less, or the solar surplus (counting the heat pump's own draw as
        free) covers the heat pump."""
        price = self._tariff.current_price(now) if self._tariff is not None else None
        if price is not None and price <= 0:
            return True
        live = self._engine.live_power()
        heat_pump_w = self._number(self._hp_power_entity) or 0.0
        surplus = live["solar_w"] - live["home_load_w"] + heat_pump_w
        return surplus >= (self._hp_rated_w or HEAT_PUMP_DEFAULT_W)

    def worth_heating(self, now: datetime) -> bool:
        """Whether now is an hour to heat to the target in, by the comfort
        setting: free energy, or a price within its limit. The built-in
        planner has weighed that already: its plan's normal and preheat
        hours."""
        if (slot := self.current_slot(now)) is not None:
            return slot.heating in (HeatingAction.NORMAL, HeatingAction.PREHEAT)
        price = self._tariff.current_price(now) if self._tariff is not None else None
        return ai_plan.heating_affordable(
            price, self._max_heating_price(now), self._energy_free(now)
        )

    async def async_apply_heating(self, now: datetime) -> None:
        """While Steer heating is on, set the thermostat to the setpoint for
        now: the plan's heating action (normal without a plan) in hours
        worth heating in, the comfort floor in others. When it's turned off,
        give the thermostat the target back once."""
        if not self.has_heat_pump:
            return
        if not self._steering():
            if self._sent_setpoint is not None:
                self._sent_setpoint = None
                target = self._number(self.climate_entity, "temperature")
                own = float(self._engine.em_param("ai_target_temperature"))
                if target is not None and target != own:
                    await self._async_set_setpoint(own)
            return
        target = float(self._engine.em_param("ai_target_temperature"))
        settings = ai_plan.HeatingSettings(
            target, self._min_temp, self._comfort(), self._preheat_offset
        )
        slot = self.current_slot(now)
        action = (slot.heating if slot else None) or HeatingAction.NORMAL
        self.worth_heating_now = self.worth_heating(now)
        if slot is not None and slot.setpoint_c is not None:
            # The house as a heat battery: the plan's setpoint, kept within
            # the comfort floor and the top of the band.
            setpoint = round(
                min(
                    max(slot.setpoint_c, settings.floor), target + self._preheat_offset
                ),
                1,
            )
        else:
            setpoint = ai_plan.heating_setpoint(
                action, settings, self.worth_heating_now
            )
        if setpoint == self._sent_setpoint:
            return
        if await self._async_set_setpoint(setpoint):
            self._sent_setpoint = setpoint
            self._notify()

    @property
    def sent_setpoint(self) -> float | None:
        """The setpoint last given to the thermostat while steering."""
        return self._sent_setpoint

    async def _async_set_setpoint(self, setpoint: float) -> bool:
        try:
            await self._hass.services.async_call(
                "climate",
                "set_temperature",
                {"entity_id": self.climate_entity, "temperature": setpoint},
                blocking=True,
            )
        except HomeAssistantError as err:
            _LOGGER.warning(
                "Energy Manager: setting the thermostat failed: %s",
                type(err).__name__,
            )
            return False
        return True
