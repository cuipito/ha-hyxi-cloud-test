# Energy planner

The Energy Manager can plan the battery, the EV charger and the heat pump ahead. It is off by default: turn on **Energy planner** on the Energy Manager's options page, then pick a planner:

- **Built-in planner** (recommended): plans all three together on your own machine, without any AI, every 15 minutes. See [Built-in planner](#built-in-planner).
- **AI model**: asks a language model for the plan, a few times a day. See [Which model](#which-model).

## Built-in planner

The built-in planner simulates the coming hours (up to the planning horizon, as far as prices are known) and searches for the cheapest plan, the way Predbat and EMHASS do. It needs the dynamic prices ([dynamic-tariffs.md](dynamic-tariffs.md)); it uses the feed-in prices, the battery's round-trip efficiency and wear cost from the price settings, the solar forecast, the house's use and, when set up, the car and the heat pump.

It decides the three together, so they don't compete:

- **Battery:** for every hour whether to charge (from solar or, when allowed, the grid), discharge, sell, hold or self-consume, by dynamic programming over its charge level. A kWh is only stored when a later hour pays for it after the losses and the wear. A self-consume hour can come with a discharge cap, so the battery covers the house but not a big load the grid covers more cheaply.
- **Car** (EV steering on, a charge level from 1 to 9, and the car's charge level known, see [ev-charger.md](ev-charger.md)): the charge it needs to reach the EV target charge level, placed in the cheapest hours before **EV ready by** (07:00 by default), solar the battery would otherwise sell first, within the import limit (the planner's, else the main fuse).
- **Heat pump** (a thermostat set up): the house is used as a **heat battery**, see below.

Each hour gets a marginal price: what one more kWh costs then, given what the battery does (the import price, a lower feed-in price when solar is sold, or the value of the battery's stored energy). The car and the heat pump are placed by those prices and the battery is planned again around them, for a few rounds until nothing moves.

The plan is executed like any other plan, while **Follow AI plan** is on, through the same safety rules (see [Safety](#safety)). The plan sensor's `joint` attribute and the card's **Plan** tab show it hour by hour, with what it costs against not steering at all (the battery self-consuming, the car charging straight away and the thermostat at the target).

### The house as a heat battery

With the heat pump's temperature model (an outdoor temperature sensor with history, see [dashboard-card.md](dashboard-card.md)), the indoor temperature and the outdoor temperature forecast, the planner follows the indoor temperature hour by hour:

- The model's heat demand line is the house's heat loss: base plus watts per degree between indoor and outdoor. With a COP sensor the heat pump's COP follows the outdoor temperature; without it, electricity counts as heat.
- **House cooling time** (heat pump page, 40 h by default) is how long the house takes to lose about two thirds of its warmth above the outdoor temperature with the heating off. Times the heat loss per degree it gives how much heat the house stores per degree. Use a higher value for a well-insulated or heavy house.
- The temperature may move between the comfort floor and the target plus the **preheat offset**. The planner searches for the cheapest path: heat put in early, in cheap or solar hours, is stored in the house and spends itself in the dear ones, while the heat pump rests. Hours below the target cost comfort, weighted by the **Comfort vs cost** setting: at comfort first the house stays at the target; at cost first it may cool to the floor.
- Every hour gets a thermostat setpoint, which the Energy Manager gives the thermostat while **Steer heating** is on, never below the floor or above the target plus the preheat offset.

Without the temperature model the heat pump heats to the target in free hours (solar sold, or a price of zero or less, preheating there) and in the hours the comfort setting allows by marginal price, and keeps the floor in the others.

### Learned forecasts

The planner learns two forecasts from Home Assistant's own history (the recorder's hourly statistics, so the sensors need a state class), over **Learn from the last** days (14 by default, on the planner data page), recent days counting more. Both are learned again every hour and show in the plan sensor's `forecasts` attribute.

- **The house's use per hour.** From the **House consumption sensor**, else the inverter's own house load, the planner learns the house's use for every hour of the day, weekdays and weekends apart. The heat pump (while its use is planned) and the steered EV charger are taken off, since the planner plans them itself. Without history for an hour the planner uses the Energy Manager's **Avg Night Consumption**.
- **How far off the solar forecast is.** The planner keeps every hour's solar forecast as it comes in, and compares it with the measured solar power of the same hour: the **Measured solar power sensors**, else the inverter's PV power plus the Energy Manager's other PV inverters. From that it learns a factor for every hour of the day, such as 0.6 for mornings in the shade of a tree, and scales the forecast by it (for the model's plans too). An hour of the day with little history leans on the factor over all hours; the factor stays between 0.3 and 1.7. Hours with a full battery and less solar than forecast are left out, since the inverter may have held the panels back. Turn **Correct the solar forecast** off to plan with the forecast as it is; the forecasts are still kept.

The card's **Plan** tab shows the solar and house use each hour was planned with.

## Which model

Two ways to reach a model, chosen on the **AI model** page:

| Choice | Use it for | Where the key lives |
|---|---|---|
| **AI task** (recommended) | Any AI integration set up in Home Assistant: OpenAI, Google Gemini, Anthropic (Claude), Ollama, OpenRouter, ... | In that integration. Leave the entity empty to use the default from Settings > System > AI. |
| **OpenAI-compatible endpoint** | Local servers Home Assistant has no integration for: llama.cpp (`llama-server`), LM Studio, vLLM, LocalAI; also Ollama's `/v1` or a hosted service | In the Energy Manager's options (optional). It is never logged and is removed from diagnostics. |

> [!NOTE]
> **Development only:** the test repository's [Claude Code bridge](../apps/claude_code_bridge/DOCS.md) app is an OpenAI-compatible endpoint answered by Claude Code on your own Claude subscription, so development runs don't spend API credit. It counts against the subscription's usage limits and is for personal testing only; it is not part of the integration.

AI tasks keep the provider's setup in Home Assistant, where it is shared with other features and maintained by Home Assistant. The endpoint option exists because llama.cpp and similar servers have no Home Assistant integration.

The site's data (prices, battery, temperatures, the loads you list) is sent to the model you pick. Pick a local model to keep it at home.

## What the model gets

- Import and feed-in prices per hour (from the Energy Manager's dynamic prices, when set up)
- Battery state of charge, soc_min/soc_max, capacity, charge and discharge power, and whether grid charging and export are allowed
- Live solar, house load and grid power; solar energy still expected today
- An hourly solar forecast: from a sensor with lists in its attributes (such as Solcast) when you pick one, otherwise the solar forecast of Home Assistant's Energy dashboard. Optional: outdoor temperature and an hourly weather forecast
- With a heat pump thermostat: indoor, target and minimum temperature, heat pump power, rated power and COP, and the comfort setting
- The Energy Manager's large loads and the heat pump's power sensor, plus any other loads you list (switches, dryer, oven, ...), and free-text notes

## What it answers

A JSON plan in one-hour slots: per slot a battery action (`charge`, `discharge`, `hold`, `self_consume`) with an optional power, a heating action (`off`, `eco`, `normal`, `preheat`) and a note; plus time windows for the big loads.

The plan is checked before it is used. Unknown actions, unreadable times, two slots with the same start, or a plan that doesn't cover the current hour refuse the whole plan. Powers are capped at the battery limits; loads you didn't list are dropped. A refused or failed run keeps the last good plan until it ends.

## Entities

| Entity | |
|---|---|
| AI plan | `waiting`, `running`, `ok`, `failed` or `invalid` (refused), with the plan, summary, last error and `price_hours` (hours with an import price in the last request) as attributes |
| AI battery action | The plan's battery action for now |
| AI heating action | The plan's heating action for now (with a thermostat) |
| Follow AI plan | Off by default. On: the Energy Manager carries out the battery part |
| AI steers heating | Off by default (with a thermostat). On: the thermostat gets the plan's setpoint |
| Comfort vs cost | 0 (comfort first) to 10 (cost first), default 5 |
| Target indoor temperature | The target while the AI steers heating |
| Replan now | Ask for a new plan now |

## How often it plans

Two settings on the **Planner data** page decide how often the planner asks on its own:

- **Plan every** (15 minutes to 24 hours, default 6 hours): the time between scheduled plans.
- **AI plans per day** (1 to 24, default 4): at most that many automatic runs in any 24 hours. When they don't fit in the interval (say every hour with 4 a day), the scheduled runs are spread evenly over the day instead (every 6 hours).

Within that limit it asks a minute after Home Assistant starts when it has no plan, then after each interval, two hours before the plan runs out, and 15 minutes after a failed or refused run; never twice within 15 minutes. Renewals and retries count towards the limit, so after a few failed runs it waits until a run drops out of the last 24 hours. **Replan now** always asks and isn't counted.

The runs and the last plan are kept across restarts and reloads, so saving the options doesn't ask again. The **AI plan** sensor shows `runs_last_24h` and `runs_per_day`.

## When there's no plan

Look at the **AI plan** sensor's `error` attribute; the log has the same line as a warning:

| `error` | Meaning |
|---|---|
| `ServiceValidationError: ...` | Home Assistant's AI Task refused: no AI Task entity picked and no default one set, or the entity is gone |
| `no answer within 180 s` | The model took too long (a large local model, or a long horizon) |
| `HTTP 401 ...`, `HTTP 404 ...` | The OpenAI-compatible endpoint refused the key, or the URL or model is wrong (the URL normally ends in `/v1`) |
| `cannot connect to the AI endpoint` | The endpoint can't be reached from Home Assistant |
| `no JSON object in the answer`, `unknown battery action ...`, `the plan doesn't cover the current hour` | The model answered, but not with a usable plan (status `invalid`) |

`price_hours` 0 means the price source gave no prices: the planner still asks, but the model then plans without prices. Fix the prices first. For more, turn on debug logging for `custom_components.hyxi_cloud_dev.ai_planner`: each run logs the request size, the answer size and the plan it kept. Reasoning models' `<think>` blocks are skipped.

## Safety

The Energy Manager's own limits always win:

- soc_min and soc_max are checked before the plan (the plan runs after the safety and export-limit rules).
- Charging from the grid only with **Grid Charge Allowed** on, and within the optional grid import limit; otherwise only solar surplus charges.
- Discharging to the grid only with battery export allowed in the price settings, and never at soc_min.
- Without a plan for now, or with Follow AI plan off, the rule-based Energy Manager decides as before.

## Comfort vs cost

The slider (0 to 10, default 5) says what to put first: warmth or cost. **0 puts comfort first, 10 puts cost first.** It works the same with or without an AI plan, while **AI steers heating** is on.

| Slider | Heats to the target (or preheats) | Otherwise lets the house cool to |
|---|---|---|
| 0 | Every hour, whatever the price | (never below the target) |
| 5 | Solar hours, free hours and the cheapest half of the coming hours | Halfway between the target and the minimum temperature |
| 10 | Only with free energy: a solar surplus that covers the heat pump, or an import price of zero or less | The minimum temperature |

In between it scales: slider *s* heats in the cheapest *(10 − s)* × 10% of the coming hours and lets the house cool *s* × 10% of the way from the target to the minimum. A solar surplus counts as free when it covers the heat pump's rated power (1000 W when that isn't set). Without price data every hour counts as cheap, except at 10.

Which end is comfort is one constant, `SLIDER_COMFORT_END` in `ai_plan.py`; everything else works on the comfort level `comfort_level` makes of the slider (10 = comfort first), which is also the number the model gets as `heating.comfort_0_10`. The [dashboard card](dashboard-card.md) shows what each slider position does before you pick it.

The model gets the same numbers (`heating.max_heating_price_eur_kwh`, `heating.comfort_floor_c`) and the weighting (comfort level × 10%, cost the rest), so it plans heating and preheating in the right hours. The thermostat follows the rule above even when the plan asks for more: a preheat in an hour that's too expensive becomes the comfort floor. The **AI heating action** sensor shows whether now is worth heating in and the setpoint sent.
