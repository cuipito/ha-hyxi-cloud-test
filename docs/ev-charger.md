# EV charger steering

The Energy Manager can steer an EV charger: switch it on and off and set the
current it may draw, so the car charges from solar surplus without taking
the power the house battery needs. It works with any charger Home Assistant
can control, through standard entities only; no charger brand is built in.

## What you need

From your charger's own integration (for example the Alfen Wallbox, Easee,
Zaptec, go-eCharger or OCPP integrations, or your own template entities):

| Setting | Entity | Needed |
|---|---|---|
| Charger on/off switch | `switch` or `input_boolean` that starts and stops charging | Yes |
| Charger power sensor | `sensor` with the charger's power | Yes: counted as a large load, so the battery doesn't discharge into the car, and used for what the charger really draws |
| Charge current limit | `number` or `input_number` with the maximum charge current in amps | Recommended: without it the charger runs at its minimum current only |

And the charger's electrical settings: minimum and maximum current per phase
(most cars need at least 6 A), one or three phases (three when unsure: the
charger then waits for more surplus, never less) and the voltage per phase.

Optionally, your main fuse per phase and your grid meter's current sensors
per phase (L1, L2, L3; a DSMR P1 meter has them). With both, the charger is
held back so no phase goes over 90% of the fuse. With the fuse alone, the
maximum current stays under 90% of it. A phase sensor without a reading
counts as full: nothing more is put on it.

Optionally, the car's battery, so the Energy Manager page can price the
charge the car really needs:

| Setting | What |
|---|---|
| Car charge level | `sensor`, `number` or `input_number` from the car's own integration with its state of charge, in % or as the energy in the battery in kWh (Wh works too) |
| Car battery capacity | The usable capacity in kWh. Needed with the charge level |

## Setting it up

**Settings → Devices & services → HYXI → Configure**, turn on the Energy
Manager, tick **EV charger** and fill in the next page.

This adds to the Energy Manager device:

- **EV steering** switch, off by default. The Energy Manager only touches
  the charger while it is on.
- **EV charge level** slider, 0 to 10, 0 by default: how much the charger
  may take from the grid. See below.
- **EV fast charge** switch, off by default: charge at the maximum current,
  whatever the surplus, still within the main fuse. The same as charge level
  10, whatever the slider says.
- **EV: battery first below SOC** number, 80% by default: below this SOC the
  battery gets the surplus first, up to its maximum charge power, and the
  car gets what's left. Set it to 0 to give the car the surplus first.
- **EV target charge level** number, 80% by default, only with the car's
  charge level: how full the car should get. The Energy Manager page prices
  the charge up to it (see [dashboard-card.md](dashboard-card.md)); the
  charger isn't stopped at it.
- **EV charger** sensor: what the Energy Manager does with the charger, with
  the reason and the figures behind it as attributes.

## The charge level

The slider trades cost for charging speed, linearly:

| Level | The charger may use |
|---|---|
| 0 | Solar surplus only |
| 1 to 9 | The surplus plus level/10 of its top power from the grid: at 5 half its top power, at 2 a fifth |
| 10 | Its top power straight away, whatever the surplus or the cost |

For a 3-phase charger at 16 A (11 kW) on level 5, that is the surplus plus
5.5 kW from the grid; with no surplus it charges at 7 A. The grid part
comes on top of the surplus whatever the house draws, and the battery's
first share (below its battery-first SOC) comes from the surplus only. The
main fuse limit, the minimum on and off times and the starts per hour hold
at every level.

With the built-in planner ([ai-planner.md](ai-planner.md#built-in-planner)), levels 1 to 9 and the car's charge level known, the plan places the car's charge in the cheapest hours before **EV ready by** (an hour from 0 to 23, 7 by default). While **Follow AI plan** is on the charger then charges at level 10 in the plan's charging hours and at level 0 (solar surplus only) in the others; the trace's `plan` says which.

## How it decides

After every Energy Manager decision (every loop interval, 15 s by default):

1. The surplus is the export on the grid meter (1-minute average) plus what
   the battery is charging with plus what the charger draws now, less a
   150 W margin. Battery discharge counts as import, so the battery never
   feeds the car.
2. Below the battery-first SOC the battery keeps up to its maximum charge
   power of that.
3. The charger starts once what's left covers its minimum current plus
   200 W for long enough (the longer of the Energy Manager's **surplus on
   delay** and **surplus off delay**, 300 s by default), and then follows
   the surplus in whole amps.
4. It stops once the surplus stays short of its minimum current (with the
   **surplus off threshold** as slack, 200 W by default) for as long, but
   never within 10 minutes of starting. After stopping it
   waits at least 5 minutes, and it starts at most 4 times an hour.
5. At level 0, at or below the battery's minimum SOC the charger stops at
   once. Above level 0 the grid pays, so it goes on.

The charger's power counts as a large load: while it charges and solar
doesn't cover the house, the battery covers only the rest of the house and
the grid covers the car.

## When something is missing

- **EV steering off** or the Energy Manager switched off: the charger is
  left alone.
- **Charger switch or current entity unavailable**: nothing is sent.
- **Grid meter unavailable, stale inverter data or a failed decision**:
  charging stops (the charger is switched off), except at level 10 or with
  fast charge on.
- **Dry run**: nothing is sent; the log shows what would have been.

## Seeing why

The **EV charger** sensor's `reason` attribute says why, for example
*Charging at 8 A (5520 W): the surplus is 5850 W, the battery keeps 0 W of
it, and charge level 0 adds up to 0 W from the grid*. Its other attributes show the surplus, what the battery keeps, the
target current, the phase currents and the commands sent. The EM Decision
sensor's trace and the `em_debug` log (see
[energy-manager-debug.md](energy-manager-debug.md)) include the same.
