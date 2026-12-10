# Energy planner

The Energy Manager can plan the battery, the EV charger and the heat pump ahead. It is off by default: turn on **Energy planner** on the Energy Manager's options page. The **built-in planner** then plans all three together on your own machine, without any AI, every 15 minutes (see [Built-in planner](#built-in-planner)), and explains every plan (see [Why the plan does what it does](#why-the-plan-does-what-it-does)).

An **AI helper** is optional, picked on the next page. It works around the plan, never instead of it:

- it writes a short summary of the plan in your language, see [AI summary](#ai-summary);
- it turns a wish in plain language, such as "car 80% full by 7:30 tomorrow", into the planner's settings, see [Wishes](#wishes).

The planner keeps making every decision, so a wrong AI answer never steers a device.

## Built-in planner

The built-in planner simulates the coming hours (up to the planning horizon, as far as prices are known) and searches for the cheapest plan, the way Predbat and EMHASS do. It needs the dynamic prices ([dynamic-tariffs.md](dynamic-tariffs.md)); it uses the feed-in prices, the battery's round-trip efficiency and wear cost from the price settings, the solar forecast, the house's use and, when set up, the car and the heat pump.

It decides the three together, so they don't compete:

- **Battery:** for every hour whether to charge (from solar or, when allowed, the grid), discharge, sell, hold or self-consume, by dynamic programming over its charge level. A kWh is only stored when a later hour pays for it after the losses and the wear. A self-consume hour can come with a discharge cap, so the battery covers the house but not a big load the grid covers more cheaply.
- **Car** (EV steering on, a charge level from 1 to 9, and the car's charge level known, see [ev-charger.md](ev-charger.md)): the charge it needs to reach the EV target charge level, placed in the cheapest hours before **EV ready by** (07:00 by default), solar the battery would otherwise sell first, within the import limit (the planner's, else the main fuse).
- **Heat pump** (a thermostat set up): the house is used as a **heat battery**, see below.

Each hour gets a marginal price: what one more kWh costs then, given what the battery does (the import price, a lower feed-in price when solar is sold, or the value of the battery's stored energy). The car and the heat pump are placed by those prices and the battery is planned again around them, for a few rounds until nothing moves.

The Energy Manager carries out the plan while **Follow plan** is on, through the same safety rules (see [Safety](#safety)). The plan sensor's `joint` attribute and the card's **Plan** tab show it hour by hour, with what it costs against not steering at all (the battery self-consuming, the car charging straight away and the thermostat at the target).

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
- **How far off the solar forecast is.** The planner keeps every hour's solar forecast as it comes in, and compares it with the measured solar power of the same hour: the **Measured solar power sensors**, else the inverter's PV power plus the Energy Manager's other PV inverters. From that it learns a factor for every hour of the day, such as 0.6 for mornings in the shade of a tree, and scales the forecast by it. An hour of the day with little history leans on the factor over all hours; the factor stays between 0.3 and 1.7. Hours with a full battery and less solar than forecast are left out, since the inverter may have held the panels back. Turn **Correct the solar forecast** off to plan with the forecast as it is; the forecasts are still kept.

The card's **Plan** tab shows the solar and house use each hour was planned with.

## Why the plan does what it does

Every plan is explained from its own figures, without a model. Each hour gets its reasons:

| Reason | When |
|---|---|
| `grid_charge` | The battery charges from the grid at this hour's price, with the dearest later price it saves against |
| `solar_charge` | The battery stores the solar surplus |
| `sell` | The battery sells at this hour's feed-in price, with the cheapest later import price and when |
| `hold` | The battery keeps its charge for a dearer later hour, with when and at what price |
| `cover` | The battery covers the house instead of buying at this hour's price |
| `car_cheap`, `car_solar` | The car charges in a cheap hour before its ready time, or on solar |
| `preheat`, `let_cool` | The house is heated above the target, or may cool below it, with the setpoint and the price |

The overview adds the plan's cost and saving, the cheapest and dearest hour, the kWh charged from the grid and sold with their average prices, the car's kWh and the hours the heat pump preheats or lets the house cool. The **Energy plan** sensor has them as attributes (`explanation`, and `reasons` in every hour of `joint`; each slot's `note` holds the reasons in English), and the card's **Plan** tab shows them in your language, with a **Why** column.

## AI helper

Two ways to reach a model, on the **Planner** page:

| Choice | Use it for | Where the key lives |
|---|---|---|
| **AI task** (recommended) | Any AI integration set up in Home Assistant: OpenAI, Google Gemini, Anthropic (Claude), Ollama, OpenRouter, ... | In that integration. Leave the entity empty to use the default from Settings > System > AI. |
| **OpenAI-compatible endpoint** | Local servers Home Assistant has no integration for: llama.cpp (`llama-server`), LM Studio, vLLM, LocalAI; also Ollama's `/v1` or a hosted service | In the Energy Manager's options (optional). It is never logged and is removed from diagnostics. |

> [!NOTE]
> **Development only:** the test repository's [Claude Code bridge](../apps/claude_code_bridge/DOCS.md) app is an OpenAI-compatible endpoint answered by Claude Code on your own Claude subscription, so development runs don't spend API credit. It counts against the subscription's usage limits and is for personal testing only; it is not part of the integration.

What goes to the model: the plan's overview and the hours that have a reason (times, battery action and charge level, prices), your notes, and for a wish the settings it may change with their ranges and the wish itself. Pick a local model to keep it at home.

### AI summary

After a new plan, when a summary is due, the helper writes at most five plain sentences on what the battery, the car and the heat pump do and why, in Home Assistant's language. It only words the facts it gets. The card shows it above the plan, and the **Energy plan** sensor has it as `explanation.ai_summary` with its time. A failed summary keeps the last good one and shows the error as `explanation.ai_error`.

### Wishes

The **Energy wish** action (`hyxi_cloud_dev.energy_wish`, field `text`) and the box under the card's **Plan** tab send a wish to the helper, such as "car 80% full by 7:30 tomorrow" or "keep it warm tonight, we have guests". The helper answers which settings to change; these are the ones it may change, when they exist:

| Setting | Entity |
|---|---|
| `target_temperature` | Target indoor temperature (only while the Energy Manager steers the thermostat) |
| `comfort` | Comfort vs cost |
| `ev_charge_level` | EV charge level |
| `ev_target_soc` | EV target charge level |
| `ev_ready_by` | EV ready by (whole hours) |
| `ev_ready_by_enabled` | EV charge by ready time |

The answer is checked before anything changes: an unknown setting, a value outside the entity's minimum and maximum, a setting changed twice, or an end time in the past or more than 48 hours ahead refuses the whole wish. A change can last until a time ("tonight", "until tomorrow morning"): the old value comes back then, unless you changed the setting yourself in between. The changes go through the entities' own `number.set_value` and `switch.turn_on`/`turn_off`, so they show in the logbook, and the planner plans again straight away. The action answers with the helper's reply and the changes; the **Energy plan** sensor's `wish` attribute keeps the last one.

## Entities

| Entity | |
|---|---|
| Energy plan | `waiting`, `running`, `ok`, `failed` or `invalid` (no plan), with the plan, its explanation, the AI summary, the last wish, the last error and `price_hours` (hours with an import price in the last plan) as attributes |
| Planned battery action | The plan's battery action for now |
| Planned heating action | The plan's heating action for now (with a thermostat) |
| Follow plan | Off by default. On: the Energy Manager carries out the battery part |
| Plan steers heating | Off by default (with a thermostat). On: the thermostat gets the plan's setpoint |
| Comfort vs cost | 0 (comfort first) to 10 (cost first), default 5 |
| Target indoor temperature | The target while the plan steers heating |
| Replan now | Plan again now, and have the AI helper summarize the new plan |

## How often it plans

The built-in planner plans a minute after Home Assistant starts and then every 15 minutes, from the prices, forecasts and states known then.

With an AI helper, two settings on the **Planner data** page decide how often it summarizes on its own:

- **AI summary every** (15 minutes to 24 hours, default 6 hours): the time between scheduled summaries.
- **AI summaries per day** (1 to 24, default 4): at most that many automatic summaries in any 24 hours, retries after an error included. When they don't fit in the interval (say every hour with 4 a day), they are spread evenly over the day instead (every 6 hours).

A failed summary is tried again after 15 minutes at the soonest. **Replan now** and wishes always ask and aren't counted. The runs and the last summary are kept across restarts and reloads, so saving the options doesn't ask again. The **Energy plan** sensor shows `runs_last_24h` and `runs_per_day`.

## When there's no plan

Look at the **Energy plan** sensor's `error` attribute; the log has the same line as a warning. `no electricity prices for the coming hours` (or `price_hours` 0) means the price source gave no prices: fix the prices first ([dynamic-tariffs.md](dynamic-tariffs.md)).

The AI helper's errors are in `explanation.ai_error` (summary) and `wish.error` (wish):

| Error | Meaning |
|---|---|
| `ServiceValidationError: ...` | Home Assistant's AI Task refused: no AI Task entity picked and no default one set, or the entity is gone |
| `no answer within 180 s` | The model took too long |
| `HTTP 401 ...`, `HTTP 404 ...` | The OpenAI-compatible endpoint refused the key, or the URL or model is wrong (the URL normally ends in `/v1`) |
| `cannot connect to the AI endpoint` | The endpoint can't be reached from Home Assistant |
| `no JSON object in the answer`, `unknown setting ...`, `... can't go above ...` | The model answered a wish, but not with usable changes; nothing was changed |

For more, turn on debug logging for `custom_components.hyxi_cloud_dev.ai_planner`. Reasoning models' `<think>` blocks are skipped.

## Safety

The Energy Manager's own limits always win:

- soc_min and soc_max are checked before the plan (the plan runs after the safety and export-limit rules).
- Charging from the grid only with **Grid Charge Allowed** on, and within the optional grid import limit; otherwise only solar surplus charges.
- Discharging to the grid only with battery export allowed in the price settings, and never at soc_min.
- Without a plan for now, or with Follow plan off, the rule-based Energy Manager decides as before.
- The AI helper never sets a mode or a device: it only changes the settings listed under [Wishes](#wishes), within their ranges.

## Comfort vs cost

The slider (0 to 10, default 5) says what to put first: warmth or cost. **0 puts comfort first, 10 puts cost first.** It works the same with or without a plan, while **Plan steers heating** is on.

| Slider | Heats to the target (or preheats) | Otherwise lets the house cool to |
|---|---|---|
| 0 | Every hour, whatever the price | (never below the target) |
| 5 | Solar hours, free hours and the cheapest half of the coming hours | Halfway between the target and the minimum temperature |
| 10 | Only with free energy: a solar surplus that covers the heat pump, or an import price of zero or less | The minimum temperature |

In between it scales: slider *s* heats in the cheapest *(10 − s)* × 10% of the coming hours and lets the house cool *s* × 10% of the way from the target to the minimum. A solar surplus counts as free when it covers the heat pump's rated power (1000 W when that isn't set). Without price data every hour counts as cheap, except at 10.

Which end is comfort is one constant, `SLIDER_COMFORT_END` in `ai_plan.py`; everything else works on the comfort level `comfort_level` makes of the slider (10 = comfort first). The [dashboard card](dashboard-card.md) shows what each slider position does before you pick it.

The built-in planner weighs the same setting in its plan (see [The house as a heat battery](#the-house-as-a-heat-battery)); without a plan for now, the thermostat follows the rule above. The **Planned heating action** sensor shows whether now is worth heating in and the setpoint sent.
