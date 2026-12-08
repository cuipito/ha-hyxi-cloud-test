# Local Home Assistant sandbox

`manage.sh` runs a Home Assistant container (`ha_dev_hyxi`, on
<http://localhost:8123>) with `custom_components/hyxi_cloud_dev` mounted live.

## One-command sandbox

```bash
./dev_env/manage.sh sandbox            # stable Home Assistant
./dev_env/manage.sh sandbox beta       # or beta / dev
```

This:

1. reads the exact `hyxi-cloud-api==X.Y.Z` that `manifest.json` requires,
2. starts a clean Home Assistant (or one seeded from `dev_env/ha_testing_seed`)
   and installs that release from PyPI in the container, then checks the
   container imports exactly that version,
3. runs `sandbox_setup.py`, which fills in onboarding (user `dev`, password
   `dev`), the integration's config flow and its options flow through Home
   Assistant's REST API.

By default it sets up the simulated Modbus inverter with battery control on.
The VS Code task "HA: Start Sandbox (pinned API, auto setup)" does the same.

`./dev_env/manage.sh start` still mounts a sibling `../hyxi-cloud-api`
checkout instead, for working on both repositories at once.

## Answers

`sandbox_answers.json` holds the answers, keyed by screen (`step_id`) and
field. For your own values (a cloud API key, a P1 meter entity, other user
credentials) create `sandbox_answers.local.json` next to it: it is laid over
the shared file and ignored by git. For example, to turn the Energy Manager on
with a meter Home Assistant can reach from the sandbox:

```json
{
  "options_flow": {
    "init": {"enable_energy_manager": true},
    "energy_manager": {"em_p1_entity": "$entity:sensor.*p1*active_power*"}
  }
}
```

- A field without an answer keeps its default; a screen without answers is
  submitted with its defaults; a menu without an answer takes its first option
  that isn't a back button. New, renamed or reordered screens need no script
  change. When a screen has a required field with no default and no answer,
  the script stops and names it.
- `"$entity:<glob>"` picks the first entity whose id matches; `"$first"` picks
  a dropdown's first option.
- Set `config_flow` or `options_flow` to `null` to skip it.

`sandbox_setup.py` also works on its own against a running sandbox:
`python3 dev_env/sandbox_setup.py` signs in, reuses the existing entry and
runs the options flow again; `--new-entry` adds another entry, and
`--answers FILE` (repeatable) replaces the default answer files.

## AI planner on your Claude subscription (development only)

To test the AI planner without API credit, run the
[Claude Code bridge](../apps/claude_code_bridge/DOCS.md) next to the sandbox:

```bash
echo "CLAUDE_CODE_OAUTH_TOKEN=<token from claude setup-token>" > dev_env/.env
(cd dev_env && docker compose --profile claude up -d claude-bridge)
```

Then choose **OpenAI-compatible endpoint** on the Energy Manager's **AI model**
page with base URL `http://claude-bridge:8099/v1` and model `haiku`. Each plan
counts against your subscription's usage limits.
