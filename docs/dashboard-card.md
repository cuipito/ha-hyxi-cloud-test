# Comfort & cost dashboard card

The Energy Manager ships its own dashboard card. It shows the electricity prices of the coming hours, marks the hours in which the heat pump heats to the target (or the car may charge from the grid), and holds the slider that sets it. While you drag the slider the card shows straight away which hours change and what it roughly costs; when you let go, the setting is saved.

![Comfort & cost card](images/comfort-card.png)

## What it needs

- Prices in the Energy Manager (see [dynamic-tariffs.md](dynamic-tariffs.md)).
- A heat pump thermostat in the AI planner settings (see [ai-planner.md](ai-planner.md)), an EV charger (see [ev-charger.md](ev-charger.md)), or both.

With these the Energy Manager device gets a **Comfort and cost preview** sensor (diagnostic). The card reads only that sensor: its attributes hold the coming hours and, for every slider position, what the Energy Manager would do. The card works nothing out itself.

## The Energy Manager page

As soon as the preview sensor exists, the sidebar gets an **Energy Manager** page that shows the card, one for the heat pump and one for the EV charger, side by side where there is room. Nothing needs to be added for it. To hide it, long-press the sidebar title (or open your profile's sidebar settings) and hide **Energy Manager**, as with any sidebar item.

## Adding it to a dashboard

The card is loaded on every dashboard page by the integration, so there is no resource to add and nothing to install from HACS. Edit a dashboard, **Add card**, and pick **HYXI (Dev) Comfort & cost**, or add it in YAML:

```yaml
type: custom:hyxi-dev-comfort-card
entity: sensor.energy_manager_comfort_and_cost_preview
# Optional:
show: heat_pump   # heat_pump or ev; without it both, with tabs
title: Comfort & cost
```

After an update of the integration, reload the browser page once to get the new card.

## What it shows

**Heat pump.** The slider is the **Comfort vs cost** setting: 0 puts comfort first, 10 puts cost first.

- Tiles: how many of the coming hours heat to the target, how far the house may cool in the other hours (the comfort floor), and the expected cost of heating in those hours.
- Chart: one bar per hour, its height the import price. Blue hours heat to the target, grey hours only keep the floor. An orange dot marks an hour that changes compared with the saved setting; the dashed orange line is the price limit for the setting.
- Guessed use (green line): what the heat pump is expected to use in each coming hour, at this setting. The card picks the best estimate the data allows:
  1. **Temperature model** (with an outdoor temperature sensor that has history): from the last 7 days of hourly averages the Energy Manager learns how the heat pump's power grows with the gap between indoor and outdoor temperature (indoor from the indoor sensor, else the target). With a **COP sensor** it splits this in two: the house's heat demand per degree of gap, and the heat pump's COP against the outdoor temperature, so a cold hour costs more for both reasons. Each coming hour then uses the weather forecast (else the outdoor temperature now) and the setting's indoor temperature: the target in hours that heat, the floor in the others. The expected cost covers every hour, and the tile shows how much less it is than comfort first. The note under the card shows what was learned and how well it fits (R², 1 is perfect).
  2. **Hour-of-day history**: the heat pump's average power at that hour over the last 7 days, costed in the hours that heat to the target.
  3. **Rated power**: the most it can cost, the heat pump at full power the whole hour.

  The sensors need a state class (measurement) so the recorder keeps hourly statistics. Not taken into account yet: solar gain through the windows, and the house warming up or cooling down slowly (thermal mass), so preheating isn't modelled.
- Temperature band: the minimum temperature, the floor for this setting and the target.

Hours with a solar surplus also heat to the target as they come, but aren't known ahead, so the chart doesn't mark them.

**EV charger.** The slider is the **EV charge level**: 0 charges from the solar surplus only, 10 charges whatever the cost.

- Best start: pick how long the car needs to charge (1 to 8 hours) and the card shows the cheapest run of hours to start in, marked green on the chart, with what that charge costs at the charger's top power. The Energy Manager doesn't start the charger at that time by itself yet; it's advice.
- Tiles: the grid power the charger may take on top of the surplus at this level, the best start time and the cost of that charge.
- Chart: blue hours may charge from the grid. The level doesn't follow the price yet: it allows the same grid power every hour.

## Look

The card follows the HYXiPower app's look: HYXI blue, a blue header, rounded tiles. It uses the dashboard theme's text and background colours, so it works in light and dark themes. The texts are in English and Dutch, following the user's language.
