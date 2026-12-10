# Comfort & cost dashboard card

The Energy Manager ships its own dashboard card. It shows the electricity prices of the coming hours, marks the hours in which the heat pump heats to the target (or the car may charge from the grid), and holds the slider that sets it. While you drag the slider the card shows straight away which hours change, what it roughly costs and what it saves against no steering; when you let go, the setting is saved. A third tab shows when the house battery charges from the grid and sells to it, and what that costs and earns.

![Comfort & cost card](images/comfort-card.png)

## What it needs

- Prices in the Energy Manager (see [dynamic-tariffs.md](dynamic-tariffs.md)).
- For the heat pump tab, a heat pump thermostat in the AI planner settings (see [ai-planner.md](ai-planner.md)); for the EV charger tab, an EV charger (see [ev-charger.md](ev-charger.md)). The battery tab needs only the prices.

With prices the Energy Manager device gets a **Comfort and cost preview** sensor (diagnostic). The card reads only that sensor: its attributes hold the coming hours and, for every slider position, what the Energy Manager would do. The card works nothing out itself.

## The Energy Manager page

As soon as the preview sensor exists, the sidebar gets an **Energy Manager** page that shows the card, one each for the heat pump, the EV charger and the battery, side by side where there is room. Nothing needs to be added for it. To hide it, long-press the sidebar title (or open your profile's sidebar settings) and hide **Energy Manager**, as with any sidebar item.

## Adding it to a dashboard

The card is loaded on every dashboard page by the integration, so there is no resource to add and nothing to install from HACS. Edit a dashboard, **Add card**, and pick **HYXI (Dev) Comfort & cost**, or add it in YAML:

```yaml
type: custom:hyxi-dev-comfort-card
entity: sensor.energy_manager_comfort_and_cost_preview
# Optional:
show: heat_pump   # heat_pump, ev or battery; without it all, with tabs
title: Comfort & cost
```

After an update of the integration, reload the browser page once to get the new card.

## What it shows

**Plan** (with the built-in planner, see [ai-planner.md](ai-planner.md#built-in-planner)). No slider: the joint plan hour by hour.

- Tiles: what the plan costs over its hours and, when it places the car's charge, how many kWh it plans for the car (or how many don't fit).
- Saving: the cost **without steering** (the battery self-consuming, the car charging straight away, the thermostat at the target) next to the plan's.
- Table: per hour the marginal price, the solar forecast and the house's use the hour was planned with (see [learned forecasts](ai-planner.md#learned-forecasts)), what the battery does with its charge level, the car's kWh, the heat pump's action with the indoor temperature the house is planned to reach (hover it for the setpoint), and the hour's cost.
- Above the table: why the plan does what it does, in a few sentences (its cost and saving, the cheapest and dearest hour, what the battery charges and sells, the car's kWh, the heat pump's preheating), or the AI helper's summary when there is one.
- The table's **Why** column gives each hour's reasons, such as "charges from the grid at € 0.08, up to € 0.32 later" or "keeps its charge for 18:00 (€ 0.35)".
- With an AI helper: a box to type a wish for the planner, such as "car 80% full by 7:30 tomorrow"; the helper's reply shows under it (see [ai-planner.md](ai-planner.md#wishes)).
- The note says whether the Energy Manager follows the plan (**Follow plan**).

**Heat pump.** The slider is the **Comfort vs cost** setting: 0 puts comfort first, 10 puts cost first.

- Tiles: how many of the coming hours heat to the target, how far the house may cool in the other hours (the comfort floor), and the expected cost of heating in those hours.
- Chart: one bar per hour, its height the import price. Blue hours heat to the target, grey hours only keep the floor. An orange dot marks an hour that changes compared with the saved setting; the dashed orange line is the price limit for the setting.
- Guessed use (green line): what the heat pump is expected to use in each coming hour, at this setting. The card picks the best estimate the data allows:
  1. **Temperature model** (with an outdoor temperature sensor that has history): from the last 7 days of hourly averages the Energy Manager learns how the heat pump's power grows with the gap between indoor and outdoor temperature (indoor from the indoor sensor, else the target). With a **COP sensor** it splits this in two: the house's heat demand per degree of gap, and the heat pump's COP against the outdoor temperature, so a cold hour costs more for both reasons. Each coming hour then uses the weather forecast (else the outdoor temperature now) and the setting's indoor temperature: the target in hours that heat, the floor in the others. The expected cost covers every hour. The note under the card shows what was learned and how well it fits (R², 1 is perfect).
  2. **Hour-of-day history**: the heat pump's average power at that hour over the last 7 days, costed in the hours that heat to the target.
  3. **Rated power**: the most it can cost, the heat pump at full power the whole hour.

  The sensors need a state class (measurement) so the recorder keeps hourly statistics. Not taken into account yet: solar gain through the windows, and the house warming up or cooling down slowly (thermal mass), so the card doesn't model preheating. The built-in planner does: see [the house as a heat battery](ai-planner.md#the-house-as-a-heat-battery).
- Saving (with the temperature model): what heating costs **without steering**, the thermostat holding the target every hour, next to what it costs at this setting, and the difference. Comfort first saves nothing; the further you move towards cost first, the more it saves. Without the temperature model there's no fair "without steering" figure, so it isn't shown.
- Temperature band: the minimum temperature, the floor for this setting and the target.

Hours with a solar surplus also heat to the target as they come, but aren't known ahead, so the chart doesn't mark them.

**EV charger.** The slider is the **EV charge level**: 0 charges from the solar surplus only, 10 charges whatever the cost.

- Best start: pick how long the car needs to charge (1 to 8 hours) and the card shows the cheapest run of hours to start in, marked green on the chart, with what that charge costs at the charger's top power. The Energy Manager doesn't start the charger at that time by itself yet; it's advice.
- Tiles: the grid power the charger may take on top of the surplus at this level, the best start time and the cost of that charge.
- Saving: the same charge **straight away** (charging now) next to the best start, and the difference.
- With the car's charge level and battery capacity (see [ev-charger.md](ev-charger.md)): the first tile shows the car's charge level and what it needs to reach the **EV target charge level**. The best start is then for exactly that charge: the energy it needs plus about 10% charging losses, spread over as many hours as it takes at the charger's top power, so the chips to pick a length go away. The note says when the charge doesn't fit in the coming hours.
- Chart: blue hours may charge from the grid. The level doesn't follow the price yet: it allows the same grid power every hour.

**Battery.** No slider: it shows what the battery is expected to do with the grid over the coming hours.

- Tiles: the energy it charges from the grid and what that costs, the energy it sells to the grid and what that earns, and the net (earnings minus charge cost).
- Chart and list: blue hours charge from the grid, green hours sell to it, each with kWh and amount. Hover a bar for the hour's figures, with the feed-in price for a selling hour.
- Where it comes from:
  - The built-in plan's charge and discharge hours, as far as the price settings allow (charging from the grid and selling), at the plan's power or the battery's top power. The Energy Manager acts on these while **Follow plan** is on; otherwise they are a preview.
  - Without the energy planner the tab has no hours.

  The note says which, and when charging from the grid or selling is off in the price settings.

## Look

The card follows the HYXiPower app's look: HYXI blue, a blue header, rounded tiles. It uses the dashboard theme's text and background colours, so it works in light and dark themes. The texts are in English and Dutch, following the user's language.
