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
- Guessed use (green line): what the heat pump typically uses in each coming hour, from the hourly average of its power sensor over the last 7 days, per hour of the day (the recorder's statistics, so the sensor needs a state class). The expected cost is that use times the price, in the hours that heat to the target. Without a power sensor or enough history the card shows the most it can cost instead: the heat pump at its rated power the whole hour. The guess doesn't yet look at the outdoor temperature forecast.
- Temperature band: the minimum temperature, the floor for this setting and the target.

Hours with a solar surplus also heat to the target as they come, but aren't known ahead, so the chart doesn't mark them.

**EV charger.** The slider is the **EV charge level**: 0 charges from the solar surplus only, 10 charges whatever the cost.

- Best start: pick how long the car needs to charge (1 to 8 hours) and the card shows the cheapest run of hours to start in, marked green on the chart, with what that charge costs at the charger's top power. The Energy Manager doesn't start the charger at that time by itself yet; it's advice.
- Tiles: the grid power the charger may take on top of the surplus at this level, the best start time and the cost of that charge.
- Chart: blue hours may charge from the grid. The level doesn't follow the price yet: it allows the same grid power every hour.

## Look

The card follows the HYXiPower app's look: HYXI blue, a blue header, rounded tiles. It uses the dashboard theme's text and background colours, so it works in light and dark themes. The texts are in English and Dutch, following the user's language.
