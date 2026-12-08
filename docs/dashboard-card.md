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

- Tiles: how many of the coming hours heat to the target, how far the house may cool in the other hours (the comfort floor), and what heating in those hours costs at most (the heat pump at its rated power the whole hour).
- Chart: one bar per hour, its height the import price. Blue hours heat to the target, grey hours only keep the floor. An orange dot marks an hour that changes compared with the saved setting; the dashed orange line is the price limit for the setting.
- Temperature band: the minimum temperature, the floor for this setting and the target.

Hours with a solar surplus also heat to the target as they come, but aren't known ahead, so the chart doesn't mark them.

**EV charger.** The slider is the **EV charge level**: 0 charges from the solar surplus only, 10 charges whatever the cost.

- Tiles: the grid power the charger may take on top of the surplus, and what an hour of it costs at the average and at the dearest price of the coming hours.
- Chart: blue hours may charge from the grid. The level doesn't follow the price yet: it allows the same grid power every hour.

## Look

The card follows the HYXiPower app's look: HYXI blue, a blue header, rounded tiles. It uses the dashboard theme's text and background colours, so it works in light and dark themes. The texts are in English and Dutch, following the user's language.
