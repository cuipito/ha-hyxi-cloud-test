# Claude Code bridge (dev)

This app runs [Claude Code](https://code.claude.com/docs/en/overview) headless (`claude -p`) behind a small OpenAI-compatible chat completions endpoint. The HYXI (Dev) AI energy planner sends its request there instead of to a paid API, and the answer comes from your own Claude subscription.

> [!WARNING]
> **Personal development use only.** It runs on your own Claude Pro or Max subscription, for your own testing. Every plan counts against that subscription's usage limits, which you share with claude.ai and Claude Code. Don't share the endpoint or the token with anyone. It is not part of the HYXI integration and never goes upstream; for real use, pick Home Assistant's Anthropic integration (an API key) as the planner's AI task.

## Install

1. In Home Assistant go to **Settings** > **Apps** > **Install app**, open the top-right menu, select **Repositories**, add `https://github.com/cuipito/ha-hyxi-cloud-test` and select **Add**.
2. Find **Claude Code bridge (dev)** in the list and install it. Home Assistant builds it on the device, which takes a few minutes; the build installs Claude Code from Anthropic's signed Alpine repository.

## Sign in with your subscription

1. On a computer with a browser and Claude Code installed, run:

   ```bash
   claude setup-token
   ```

   Approve in the browser; the terminal prints a token that is valid for one year and starts with `sk-ant-oat`. It isn't saved anywhere. Copy all of it: the terminal may wrap it over two lines, and the app drops line breaks and spaces from it.
2. Paste it into the app's **Configuration** tab as `oauth_token`, save, and start the app.
3. The **Log** tab shows the Claude Code version and `Listening on port 8099`. A warning `No Claude sign-in` means the token is missing.

The app never passes an Anthropic API key to Claude Code, so a run can't end up on API billing.

## Point the AI planner at it

1. On the app's **Info** tab, note the **Hostname**, for example `a1b2c3d4-claude-code-bridge`.
2. In **Settings** > **Devices & services** > **HYXI (Dev)** > **Configure**, open the Energy Manager's **AI model** page and choose **OpenAI-compatible endpoint**.
3. Fill in:

   | Field | Value |
   |---|---|
   | Base URL | `http://<hostname>:8099/v1` |
   | Model | `haiku` (cheapest on your limits), `sonnet`, `opus`, a full model name, or `default` for the app's `model` option |
   | API key | The app's `api_key` option, if you set one; otherwise empty |

4. Press **Replan now** on the Energy Manager and watch the app's log: each answer logs a line like `Answered with haiku in 14.2 s: 6120 characters in, 1830 out, 2400+700 tokens`. The **AI plan** sensor should go to `ok`.

## Options

| Option | Default | |
|---|---|---|
| `oauth_token` | | The token from `claude setup-token` |
| `model` | `haiku` | Model for requests whose model is empty or `default` |
| `timeout` | `150` | Seconds before a run is stopped. Keep it under the planner's 180 s |
| `effort` | `default` | Claude Code's effort level; `default` leaves it to the model |
| `api_key` | | Optional key callers must send as `Authorization: Bearer ...` |
| `log_level` | `info` | `debug` also logs each HTTP request |

Port 8099 isn't opened on the host: Home Assistant reaches the app by its hostname. To call it from another computer, set a host port on the **Configuration** tab's **Network** section and set an `api_key`.

## What happens per request

- One `claude -p` run at a time; a second request waits its turn.
- The request's system messages become the system prompt, replacing Claude Code's own, and the rest goes in as the prompt. With `response_format` JSON, the system prompt also asks for JSON only.
- Claude Code runs with no tools, no MCP servers, no skills or slash commands, no settings files, one turn, and no saved session, in an empty scratch folder that is deleted afterwards.
- Prompts and answers aren't logged; the token and the API key never are.

## Errors

The planner's **AI plan** sensor shows the HTTP status and reason in its `error` attribute:

| `error` | Meaning |
|---|---|
| `HTTP 503 Claude Code is not signed in: ...` | No token, or Anthropic rejected it (`Invalid bearer token`: copied incompletely, expired or revoked). Run `claude setup-token` again |
| `HTTP 429 Claude usage limit: ...` | Your subscription's usage limit is reached; the planner retries after 15 minutes |
| `HTTP 504 no answer from Claude Code within 150 s` | The run took longer than `timeout`. Try `haiku`, or a shorter planner horizon |
| `HTTP 404 unknown model: ...` | The model name isn't one Claude Code knows |
| `HTTP 401 wrong API key` | The planner's API key doesn't match the app's `api_key` |
| `cannot connect to the AI endpoint` | Wrong hostname or port, or the app isn't running |

## Without the Supervisor

On a Home Assistant Container install there are no apps; run the same image with Docker instead:

```yaml
services:
  claude-bridge:
    build: ./apps/claude_code_bridge
    restart: unless-stopped
    ports:
      - "8099:8099"
    environment:
      CLAUDE_CODE_OAUTH_TOKEN: ${CLAUDE_CODE_OAUTH_TOKEN}
      CLAUDE_BRIDGE_MODEL: haiku
      CLAUDE_BRIDGE_API_KEY: ${CLAUDE_BRIDGE_API_KEY:-}
    volumes:
      - claude-bridge-data:/data
volumes:
  claude-bridge-data:
```

Every option has a `CLAUDE_BRIDGE_<OPTION>` environment variable (`CLAUDE_BRIDGE_TIMEOUT`, `CLAUDE_BRIDGE_EFFORT`, ...). The planner's base URL is then `http://<docker host>:8099/v1`. The test repository's `dev_env` sandbox has this service under the `claude` profile.
