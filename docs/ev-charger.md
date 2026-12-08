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
| Charge current limit | `number` or `input_number` with the maximum charge current in amps | Recommended: without it the charger runs at its minimum current only |
| Charger power sensor | `sensor` with the charger's power | Recommended: counted as a large load, so the battery doesn't discharge into the car |

And the charger's electrical settings: minimum and maximum current per phase
(most cars need at least 6 A), one or three phases (three when unsure: the
charger then waits for more surplus, never less) and the voltage per phase.

Optionally, your main fuse per phase and your grid meter's current sensors
per phase (L1, L2, L3; a DSMR P1 meter has them). With both, the charger is
held back so no phase goes over 90% of the fuse. With the fuse alone, the
maximum current stays under 90% of it. A phase sensor without a reading
counts as full: nothing more is put on it.

## Setting it up

**Settings → Devices & services → HYXI → Configure**, turn on the Energy
Manager, tick **EV charger** and fill in the next page.

This adds to the Energy Manager device:

- **EV steering** switch, off by default. The Energy Manager only touches
  the charger while it is on.
- **EV fast charge** switch, off by default: charge at the maximum current,
  whatever the surplus, still within the main fuse.
- **EV: battery first below SOC** number, 80% by default: below this SOC the
  battery gets the surplus first, up to its maximum charge power, and the
  car gets what's left. Set it to 0 to give the car the surplus first.
- **EV charger** sensor: what the Energy Manager does with the charger, with
  the reason and the figures behind it as attributes.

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
5. At or below the battery's minimum SOC the charger stops at once.

The charger's power counts as a large load: while it charges and solar
doesn't cover the house, the battery covers only the rest of the house and
the grid covers the car.

## When something is missing

- **EV steering off** or the Energy Manager switched off: the charger is
  left alone.
- **Charger switch or current entity unavailable**: nothing is sent.
- **Grid meter unavailable, stale inverter data or a failed decision**: solar
  charging stops (the charger is switched off). Fast charge goes on.
- **Dry run**: nothing is sent; the log shows what would have been.

## Seeing why

The **EV charger** sensor's `reason` attribute says why, for example
*Charging at 8 A (5520 W): the surplus is 5850 W, the battery keeps 0 W of
it*. Its other attributes show the surplus, what the battery keeps, the
target current, the phase currents and the commands sent. The EM Decision
sensor's trace and the `em_debug` log (see
[energy-manager-debug.md](energy-manager-debug.md)) include the same.
