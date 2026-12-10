# Seeing what the Energy Manager decides and why

The Energy Manager keeps a trace of its last decision: the rule that fired,
the reason in words, and the numbers it decided from.

## On the EM Decision sensor

**Developer Tools → States → `sensor.energy_manager_em_decision`** (the Energy Manager device's **EM Decision** sensor) shows
the trace as attributes:

| Attribute | Holds |
|---|---|
| `reason` | Why this decision, in words, with the numbers that made it |
| `mode` | The battery mode the Energy Manager last sent |
| `last_action` | The last command it sent |
| `dry_run` | Whether commands are only logged, not sent |
| `inputs` | SOC, soc_min/soc_max, P1 (now and averaged), solar, house load, large loads, base load, night, the charge and discharge limits |
| `night_target` | Whether the night reserve applies (it doesn't while a plan that covers now is followed: the target is then soc_min), the SOC kept for the night and how it was worked out: the average night load, the hours until an hour after sunrise, the buffer, the battery capacity and where that came from (`override`, `batCap`, `batNominalCapacity`, `batCapacityAh` or `fallback`), and the target before it is held between soc_min and soc_max |
| `switches` | Night mode, grid charging, export limiting, high-load assist, follow AI plan |
| `prices` | The import and feed-in price now, the price advice and the price status (empty without a price source) |
| `ai_plan_slot` | The AI plan's slot for now (empty without a plan) |

The recorder doesn't store these attributes, so they cost no database space.

## In the log

After every decision (every 15 seconds) the Energy Manager logs one
`EM … DECISION` line with the same trace. To switch it on without the rest
of the integration's debug output, add this to `configuration.yaml` and
restart:

```yaml
logger:
  logs:
    custom_components.hyxi_cloud_dev.em_debug: debug
```

Or, without a restart, call the `logger.set_level` action:

```yaml
action: logger.set_level
data:
  custom_components.hyxi_cloud_dev.em_debug: debug
```

**Enable debug logging** on the integration's card also switches it on, along
with every other debug line of the integration.
