"""The optional AI energy planner of the Energy Manager.

AIPlanner gathers what the plan depends on (prices from the TariffManager,
the battery, solar forecast, outdoor and indoor temperatures, the heat pump
and the user's big loads), asks a language model for a plan and keeps the
last plan that checked out (ai_plan.validate_plan). The engine carries out
the battery part while the user's Follow AI plan switch is on; this class
carries out the heating part while Steer heating is on, through the
thermostat's setpoint. Without a plan for now, both fall back to the
Energy Manager's own rules and the user's own thermostat target.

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
import dataclasses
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

from . import ai_plan, energy_dashboard
from .ai_plan import Backend, HeatingAction, Plan, PlanError, PlanLimits, PlanSlot
from .const import (
    CONF_EM_AI_API_KEY,
    CONF_EM_AI_BACKEND,
    CONF_EM_AI_CLIMATE_ENTITY,
    CONF_EM_AI_HORIZON,
    CONF_EM_AI_HP_COP_ENTITY,
    CONF_EM_AI_HP_POWER_ENTITY,
    CONF_EM_AI_HP_RATED_W,
    CONF_EM_AI_INDOOR_ENTITY,
    CONF_EM_AI_INTERVAL,
    CONF_EM_AI_LOAD_ENTITIES,
    CONF_EM_AI_MIN_TEMP,
    CONF_EM_AI_MODEL,
    CONF_EM_AI_NOTES,
    CONF_EM_AI_OUTDOOR_ENTITY,
    CONF_EM_AI_PREHEAT_OFFSET,
    CONF_EM_AI_RUNS_PER_DAY,
    CONF_EM_AI_SOLAR_ENTITY,
    CONF_EM_AI_TASK_ENTITY,
    CONF_EM_AI_URL,
    CONF_EM_AI_WEATHER_ENTITY,
    CONF_EM_TARIFF_EXPORT,
    CONF_EM_TARIFF_GRID_CHARGE,
    DOMAIN,
    EM_AI_DEFAULT_HORIZON,
    EM_AI_DEFAULT_INTERVAL,
    EM_AI_DEFAULT_MIN_TEMP,
    EM_AI_DEFAULT_PREHEAT_OFFSET,
    EM_AI_DEFAULT_RUNS_PER_DAY,
    large_load_entities,
)
from .tariff import to_float

_LOGGER = logging.getLogger(__name__)

TICK = timedelta(minutes=1)
# The user's runs per day count the scheduled runs, renewals and retries
# in any window this long; Replan now isn't counted.
RUN_WINDOW = timedelta(days=1)
STORE_VERSION = 1
REQUEST_TIMEOUT_S = 180
# Wait after a failed run before trying again, and at least this long
# between any two runs of the schedule.
RETRY_AFTER = timedelta(minutes=15)
# Ask again this long before the plan runs out.
RENEW_BEFORE = timedelta(hours=2)
# The first run waits for the entities and the first prices.
FIRST_RUN_AFTER = timedelta(minutes=1)
TASK_NAME = "HYXI Energy Manager plan"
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
    """Delete an entry's planner runs and last plan."""
    await Store(hass, STORE_VERSION, run_store_key(entry_id)).async_remove()


def chat_url(base_url: str) -> str:
    """The chat completions URL for an OpenAI-compatible base URL."""
    url = base_url.strip().rstrip("/")
    return url if url.endswith("/chat/completions") else f"{url}/chat/completions"


class AIPlanner:
    """Asks the configured model for an energy plan and keeps the last good one."""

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
        self.backend = Backend(options.get(CONF_EM_AI_BACKEND, Backend.AI_TASK))
        self._task_entity: str | None = options.get(CONF_EM_AI_TASK_ENTITY)
        self._url: str = options.get(CONF_EM_AI_URL, "")
        self._model: str = options.get(CONF_EM_AI_MODEL, "")
        self._api_key: str = options.get(CONF_EM_AI_API_KEY, "")
        self.runs_per_day = max(
            1, int(options.get(CONF_EM_AI_RUNS_PER_DAY, EM_AI_DEFAULT_RUNS_PER_DAY))
        )
        # The user's interval, stretched so the scheduled runs spread over
        # the day instead of using up the runs per day early.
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
        # The Energy Manager's large loads, then the planner's other loads.
        self._load_entities: list[str] = list(
            dict.fromkeys(
                [
                    *large_load_entities(options),
                    *options.get(CONF_EM_AI_LOAD_ENTITIES, []),
                ]
            )
        )
        self._notes: str = options.get(CONF_EM_AI_NOTES, "")
        self._grid_charge = bool(options.get(CONF_EM_TARIFF_GRID_CHARGE, False))
        self._export = bool(options.get(CONF_EM_TARIFF_EXPORT, False))

        self.status = STATUS_WAITING
        self.error: str | None = None
        self.plan: Plan | None = None
        self.last_run: datetime | None = None
        # Hours with an import price in the last request; None without a
        # price source.
        self.price_hours: int | None = None
        self._started: datetime | None = None
        self._running = False
        self._sent_setpoint: float | None = None
        self.worth_heating_now: bool | None = None
        self._slot_start: datetime | None = None
        self._callbacks: list[Callable[[], None]] = []
        self._unsub: Callable[[], None] | None = None
        # When the automatic runs of the last RUN_WINDOW started, and the
        # model's answer behind the plan; kept across restarts and reloads.
        self._auto_runs: list[datetime] = []
        self._plan_answer: dict[str, Any] | None = None
        self._store: Store[dict[str, Any]] = Store(
            hass, STORE_VERSION, run_store_key(entry_id)
        )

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
        """Pick up the runs and the plan from before a restart or reload.

        The plan is checked again against the current settings; one that
        doesn't check out or no longer covers now is dropped.
        """
        data = await self._store.async_load() or {}
        runs = [dt_util.parse_datetime(str(value)) for value in data.get("runs", [])]
        self._auto_runs = sorted(when for when in runs if when is not None)
        if self._auto_runs:
            self.last_run = self._auto_runs[-1]
        answer = data.get("answer")
        created = dt_util.parse_datetime(str(data.get("created")))
        if not isinstance(answer, dict) or created is None:
            return
        try:
            plan = ai_plan.validate_plan(
                answer,
                dt_util.utcnow(),
                dt_util.get_default_time_zone(),
                self._limits(),
            )
        except PlanError as err:
            _LOGGER.debug("Energy Manager: the saved AI plan is dropped: %s", err)
            return
        self.plan = dataclasses.replace(plan, created=created)
        self._plan_answer = answer
        self.status = STATUS_OK

    async def _async_save(self) -> None:
        plan = self.plan
        await self._store.async_save(
            {
                "runs": [when.isoformat() for when in self._auto_runs],
                "answer": self._plan_answer if plan else None,
                "created": plan.created.isoformat() if plan else None,
            }
        )

    def runs_in_window(self, now: datetime) -> int:
        """Automatic runs in the RUN_WINDOW up to now."""
        self._auto_runs = [when for when in self._auto_runs if now - when < RUN_WINDOW]
        return len(self._auto_runs)

    def start(self) -> None:
        """Pick up the saved runs and plan, and start the minute tick."""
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
        """The plan and the last run, for the plan sensor."""
        plan = self.plan
        return {
            "backend": self.backend.value,
            "last_run": self.last_run.isoformat() if self.last_run else None,
            "error": self.error,
            "price_hours": self.price_hours,
            "runs_per_day": self.runs_per_day,
            "runs_last_24h": self.runs_in_window(dt_util.utcnow()),
            "summary": plan.summary if plan else None,
            "created": plan.created.isoformat() if plan else None,
            "expected_cost": plan.expected_cost if plan else None,
            "slots": [slot.as_dict() for slot in plan.slots] if plan else [],
            "loads": [load.as_dict() for load in plan.loads] if plan else [],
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
        self._hass.async_create_background_task(
            self.async_apply_heating(now), "hyxi_cloud_dev AI heating"
        )

    def _run_due(self, now: datetime) -> bool:
        if self._started is not None and now - self._started < FIRST_RUN_AFTER:
            return False
        if self.runs_in_window(now) >= self.runs_per_day:
            return False
        if self.last_run is None:
            return True
        if now - self.last_run < RETRY_AFTER:
            # Also keeps a plan shorter than RENEW_BEFORE from asking again
            # every minute.
            return False
        if self.status in (STATUS_FAILED, STATUS_INVALID):
            return True
        if self.plan is None or self.plan.end - now <= RENEW_BEFORE:
            return True
        return now - self.last_run >= self._interval

    @callback
    def request_run(self, *, automatic: bool = False) -> None:
        """Ask for a new plan now, unless one is being asked for.

        Automatic runs count towards the runs per day; a run the user asks
        for (Replan now) doesn't.
        """
        if self._running:
            return
        self._running = True
        self.status = STATUS_RUNNING
        self._notify()
        self._hass.async_create_background_task(
            self.async_run(automatic=automatic), "hyxi_cloud_dev AI plan"
        )

    async def async_run(self, *, automatic: bool = False) -> None:
        """Ask the model for a plan and keep it when it checks out."""
        now = dt_util.utcnow()
        self.last_run = now
        if automatic:
            self._auto_runs.append(now)
            await self._async_save()
        try:
            plan, answer = await self._async_plan(now)
        except PlanError as err:
            self.status = STATUS_INVALID
            self.error = str(err)
            _LOGGER.warning("Energy Manager: the AI plan was refused: %s", err)
        except Exception as err:  # pylint: disable=broad-exception-caught
            self.status = STATUS_FAILED
            self.error = describe_error(err)
            _LOGGER.warning(
                "Energy Manager: asking the AI for a plan failed: %s", self.error
            )
            if not isinstance(err, EXPECTED_ERRORS):
                _LOGGER.debug("The AI planner's error", exc_info=err)
        else:
            self.plan = plan
            self._plan_answer = answer
            self.status = STATUS_OK
            await self._async_save()
            self.error = None
            _LOGGER.debug(
                "Energy Manager: new AI plan, %d slot(s) until %s",
                len(plan.slots),
                plan.end.isoformat(),
            )
        finally:
            self._running = False
        self._notify()

    async def _async_plan(self, now: datetime) -> tuple[Plan, dict[str, Any]]:
        """A checked plan and the model's answer it came from."""
        snapshot = await self._async_snapshot(now)
        if self._tariff is not None:
            self.price_hours = len(snapshot["prices_eur_kwh"])
            if not self.price_hours:
                _LOGGER.warning(
                    "Energy Manager: no electricity prices for the coming hours; "
                    "the AI plans without them"
                )
        system, message = ai_plan.build_request(
            snapshot,
            int(self._horizon.total_seconds() // 3600),
            self._comfort(),
            self._notes,
        )
        _LOGGER.debug(
            "Energy Manager: asking the AI (%s) for a plan, %d characters",
            self.backend.value,
            len(system) + len(message),
        )
        async with asyncio.timeout(REQUEST_TIMEOUT_S):
            answer = await self._async_ask(system, message)
        _LOGGER.debug(
            "Energy Manager: the AI answered with %s",
            f"{len(answer)} characters"
            if isinstance(answer, str)
            else type(answer).__name__,
        )
        raw = ai_plan.extract_json(answer)
        plan = ai_plan.validate_plan(
            raw,
            dt_util.utcnow(),
            dt_util.get_default_time_zone(),
            self._limits(),
        )
        return plan, dict(raw)

    # ── Model ────────────────────────────────────────────────────────────

    async def _async_ask(self, system: str, message: str) -> Any:
        if self.backend is Backend.OPENAI:
            return await self._async_ask_openai(system, message)
        data: dict[str, Any] = {
            "task_name": TASK_NAME,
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

    async def _async_ask_openai(self, system: str, message: str) -> Any:
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": message},
            ],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        session = async_get_clientsession(self._hass)
        url = chat_url(self._url)
        async with session.post(url, json=body, headers=headers) as response:
            if response.status == 400:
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

    def _limits(self) -> PlanLimits:
        return PlanLimits(
            horizon=self._horizon,
            max_charge_w=float(self._engine.em_param("max_charge_power")),
            max_discharge_w=float(self._engine.em_param("max_discharge_power")),
            heating=self.has_heat_pump,
            load_ids=frozenset(self._load_entities),
        )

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

    async def _async_snapshot(self, now: datetime) -> dict[str, Any]:
        tz = dt_util.get_default_time_zone()
        battery = self._engine.battery_view()
        snapshot: dict[str, Any] = {
            "now": dt_util.as_local(now).isoformat(timespec="minutes"),
            "battery": {
                "soc_pct": battery.soc,
                "soc_min_pct": battery.soc_min,
                "soc_max_pct": battery.soc_max,
                "capacity_wh": battery.capacity_wh,
                "max_charge_w": battery.max_charge_w,
                "max_discharge_w": battery.max_discharge_w,
                "grid_charge_allowed": self._grid_charge,
                "export_allowed": self._export,
            },
            "live": self._engine.live_power(),
            "night_load_w": battery.load_w,
            "solar_remaining_today_wh": round(battery.solar_remaining_wh),
        }
        if self._tariff is not None:
            econ = self._tariff.economics
            snapshot["battery"] |= {
                "round_trip_efficiency": econ.efficiency,
                "wear_cost_eur_kwh": econ.wear_cost,
            }
            snapshot["prices_eur_kwh"] = ai_plan.hourly_prices(
                self._tariff.import_slots,
                self._tariff.export_slots,
                now,
                self._horizon,
                tz,
            )
        if solar := await self._async_solar_forecast(tz, now):
            snapshot["solar_forecast"] = solar
        if (outdoor := self._number(self._outdoor_entity)) is not None:
            snapshot["outdoor_temp_c"] = outdoor
        if self._weather_entity:
            snapshot["outdoor_forecast"] = await self._async_weather(now)
        if self.has_heat_pump:
            snapshot["heating"] = self._heating_inputs(now)
        if self._load_entities:
            snapshot["loads"] = self._load_inputs()
        return snapshot

    async def _async_solar_forecast(
        self, tz: tzinfo, now: datetime
    ) -> list[dict[str, Any]]:
        """The forecast sensor's hourly solar power; without one, the Energy
        dashboard's solar forecast."""
        if self._solar_entity:
            state = self._hass.states.get(self._solar_entity)
            attributes: Mapping[str, Any] = state.attributes if state else {}
        else:
            attributes = {
                "wh_hours": await energy_dashboard.async_solar_forecast(self._hass)
            }
        return ai_plan.parse_solar_forecast(attributes, tz, now, self._horizon)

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

    def _heating_inputs(self, now: datetime) -> dict[str, Any]:
        climate = self._hass.states.get(self.climate_entity or "")
        indoor = self._number(self._indoor_entity)
        if indoor is None:
            indoor = self._number(self.climate_entity, "current_temperature")
        target = self.target_temperature()
        return {
            "indoor_temp_c": indoor,
            "target_temp_c": target,
            "comfort_floor_c": None
            if target is None
            else round(
                ai_plan.comfort_floor(target, self._min_temp, self._comfort()), 1
            ),
            "max_heating_price_eur_kwh": self._max_heating_price(now),
            "min_temp_c": self._min_temp,
            "preheat_offset_c": self._preheat_offset,
            "hvac_mode": climate.state if climate else None,
            "hvac_action": climate.attributes.get("hvac_action") if climate else None,
            "heat_pump_power_w": self._number(self._hp_power_entity),
            "heat_pump_rated_w": self._hp_rated_w,
            "heat_pump_cop": self._number(self._hp_cop_entity),
            "comfort_0_10": self._comfort(),
        }

    def _load_inputs(self) -> list[dict[str, Any]]:
        loads = []
        for entity_id in self._load_entities:
            state = self._hass.states.get(entity_id)
            loads.append(
                {
                    "entity_id": entity_id,
                    "name": state.name if state else entity_id,
                    "state": state.state if state else None,
                    "unit": state.attributes.get("unit_of_measurement")
                    if state
                    else None,
                }
            )
        return loads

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
        setting: free energy, or a price within its limit."""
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
        action = self.heating_action(now) or HeatingAction.NORMAL
        self.worth_heating_now = self.worth_heating(now)
        setpoint = ai_plan.heating_setpoint(
            action,
            ai_plan.HeatingSettings(
                target, self._min_temp, self._comfort(), self._preheat_offset
            ),
            self.worth_heating_now,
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
