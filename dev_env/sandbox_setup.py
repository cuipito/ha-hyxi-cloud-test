#!/usr/bin/env python3
"""Fill in the sandbox Home Assistant's setup screens.

Talks to a running Home Assistant over its REST API, the same calls the
frontend makes, and:

1. finishes onboarding (creates the sandbox user) or logs in as that user,
2. runs this integration's config flow, unless an entry already exists,
3. waits for the entry to load and runs its options flow.

Every screen is answered from sandbox_answers.json, keyed by the screen's
step_id, then field name. sandbox_answers.local.json, when present, is laid
over it (ignored by git, for an API key or other personal values). The
driver is generic: a field with no answer keeps its default, a screen with
no answers is submitted with its defaults, and a menu with no answer takes
its first option that isn't a back button. Screens can be added, renamed or
reordered without changing this script; only a required field with no
default and no answer stops it, and it names that field.

Answer values may use:
- "$entity:<glob>": the first entity_id matching the glob, e.g.
  "$entity:sensor.*grid_power*".
- "$first": the first option of a dropdown.

Standard library only, so it runs with any python3 on the host.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_ANSWERS = HERE / "sandbox_answers.json"
LOCAL_ANSWERS = HERE / "sandbox_answers.local.json"
MAX_STEPS = 50
CONFIG_FLOW = "/api/config/config_entries/flow"
OPTIONS_FLOW = "/api/config/config_entries/options/flow"
SECRET_WORDS = ("key", "password", "secret", "token")


class SandboxError(Exception):
    """A step the sandbox setup can't get past."""


def integration_domain() -> str:
    """The domain of the integration in this repo's custom_components."""
    manifests = sorted(REPO.glob("custom_components/*/manifest.json"))
    if len(manifests) != 1:
        raise SandboxError(
            f"expected one integration under custom_components, found {len(manifests)}"
        )
    return json.loads(manifests[0].read_text())["domain"]


def deep_merge(base: dict, override: dict) -> dict:
    """base with override laid over it, merging nested dicts."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_answers(paths: list[Path]) -> dict:
    """The answer files merged in order, without "_comment" keys."""
    answers: dict = {}
    for path in paths:
        answers = deep_merge(answers, json.loads(path.read_text()))

    def strip(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: strip(v) for k, v in value.items() if not k.startswith("_")}
        return value

    return strip(answers)


def shown(name: str, value: Any) -> str:
    """A field value for the log, with secrets hidden."""
    if any(word in name.lower() for word in SECRET_WORDS) and value:
        return "***"
    return json.dumps(value)


class HomeAssistant:
    """A minimal REST client for one Home Assistant instance."""

    def __init__(self, url: str) -> None:
        if not url.startswith(("http://", "https://")):
            raise SandboxError(f"--url must be an http(s) URL, not {url!r}")
        self.url = url.rstrip("/")
        self.client_id = f"{self.url}/"
        self.redirect_uri = f"{self.url}/?auth_callback=1"
        self.token: str | None = None
        # The sandbox is local: never send it through an HTTP(S) proxy.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        form: dict | None = None,
        allow: tuple[int, ...] = (),
    ) -> tuple[int, Any]:
        """Send one request; return the status and the decoded JSON body."""
        headers = {}
        data = None
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        # __init__ only accepts http(s) URLs.
        req = urllib.request.Request(  # noqa: S310
            self.url + path, data=data, headers=headers, method=method
        )
        try:
            with self._opener.open(req, timeout=60) as resp:
                status, raw = resp.status, resp.read()
        except urllib.error.HTTPError as err:
            status, raw = err.code, err.read()
            if status not in allow:
                raise SandboxError(
                    f"{method} {path} -> HTTP {status}: {raw.decode(errors='replace')}"
                ) from None
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, raw.decode(errors="replace")

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.request("GET", path, **kwargs)[1]

    def post(self, path: str, body: Any = None, **kwargs: Any) -> Any:
        return self.request("POST", path, body, **kwargs)[1]

    def wait_until_up(self, timeout: float) -> None:
        """Wait for the auth API to answer: 200 once onboarded, 400 before."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                status, _ = self.request(
                    "GET", "/auth/providers", allow=(400, 404, 502, 503, 504)
                )
                if status in (200, 400):
                    return
            except OSError:  # not listening yet; URLError is an OSError
                pass
            if time.monotonic() > deadline:
                raise SandboxError(f"Home Assistant at {self.url} didn't come up")
            time.sleep(2)

    def _exchange(self, code: str) -> None:
        tokens = self.post(
            "/auth/token",
            form={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": self.client_id,
            },
        )
        self.token = tokens["access_token"]

    def sign_in(self, user: dict) -> None:
        """Finish onboarding as the sandbox user, or log in as that user."""
        status, steps = self.request("GET", "/api/onboarding", allow=(404,))
        pending = (
            {s["step"] for s in steps if not s["done"]} if status == 200 else set()
        )
        if "user" in pending:
            print(f"Onboarding: creating user {user['username']!r}")
            result = self.post(
                "/api/onboarding/users",
                {
                    "client_id": self.client_id,
                    "name": user.get("name", user["username"]),
                    "username": user["username"],
                    "password": user["password"],
                    "language": user.get("language", "en"),
                },
            )
            self._exchange(result["auth_code"])
        else:
            print(f"Logging in as {user['username']!r}")
            flow = self.post(
                "/auth/login_flow",
                {
                    "client_id": self.client_id,
                    "handler": ["homeassistant", None],
                    "redirect_uri": self.redirect_uri,
                },
            )
            result = self.post(
                f"/auth/login_flow/{flow['flow_id']}",
                {
                    "client_id": self.client_id,
                    "username": user["username"],
                    "password": user["password"],
                },
            )
            if result.get("type") != "create_entry":
                raise SandboxError(
                    "login failed (wrong sandbox username or password?): "
                    f"{result.get('errors')}"
                )
            self._exchange(result["result"])
        for step in ("core_config", "analytics"):
            if step in pending:
                self.post(f"/api/onboarding/{step}", {})
        if "integration" in pending:
            self.post(
                "/api/onboarding/integration",
                {"client_id": self.client_id, "redirect_uri": self.redirect_uri},
            )
        if pending:
            print("Onboarding: done")

    def entries(self, domain: str) -> list[dict]:
        return self.get(f"/api/config/config_entries/entry?domain={domain}")

    def entity_ids(self) -> list[str]:
        return sorted(state["entity_id"] for state in self.get("/api/states"))


def resolve(ha: HomeAssistant, value: Any, field: dict) -> Any:
    """Expand "$entity:" and "$first" in an answer."""
    if isinstance(value, list):
        return [resolve(ha, item, field) for item in value]
    if not isinstance(value, str) or not value.startswith("$"):
        return value
    if value.startswith("$entity:"):
        pattern = value.removeprefix("$entity:")
        matches = fnmatch.filter(ha.entity_ids(), pattern)
        if not matches:
            raise SandboxError(f"{field['name']}: no entity matches {pattern!r}")
        return matches[0]
    if value == "$first":
        options = (field.get("selector", {}).get("select") or {}).get("options") or []
        if not options:
            raise SandboxError(f"{field['name']}: '$first' needs a dropdown")
        first = options[0]
        return first["value"] if isinstance(first, dict) else first
    raise SandboxError(f"{field['name']}: unknown placeholder {value!r}")


def fill_form(ha: HomeAssistant, result: dict, answers: dict) -> dict:
    """The payload for one form: answers for the fields it shows, defaults for
    the rest."""
    payload = {}
    missing = []
    for field in result.get("data_schema") or []:
        name = field["name"]
        if name in answers:
            payload[name] = resolve(ha, answers[name], field)
        elif field.get("required") and "default" not in field:
            missing.append(name)
    if missing:
        raise SandboxError(
            f"screen {result['step_id']!r} needs {', '.join(missing)}: add "
            "them to dev_env/sandbox_answers.local.json under "
            f"{result['step_id']!r}"
        )
    return payload


def choose_menu(result: dict, answer: Any) -> str:
    """The menu option to take."""
    options = result.get("menu_options") or []
    if isinstance(options, dict):
        options = list(options)
    if isinstance(answer, str):
        if answer not in options:
            raise SandboxError(
                f"menu {result['step_id']!r} has no option {answer!r} "
                f"(it offers {', '.join(options)})"
            )
        return answer
    for option in options:
        if "back" not in option:
            return option
    raise SandboxError(f"menu {result['step_id']!r} offers nothing to choose")


def run_flow(
    ha: HomeAssistant, label: str, base: str, handler: str, answers: dict
) -> dict:
    """Drive one config or options flow, started at base, to its end."""
    result = ha.post(base, {"handler": handler, "show_advanced_options": True})
    submitted: set[str] = set()
    for _ in range(MAX_STEPS):
        kind_of = result.get("type")
        step = result.get("step_id")
        if kind_of == "create_entry":
            print(f"{label}: done")
            return result
        if kind_of == "abort":
            raise SandboxError(f"{label} aborted: {result.get('reason')}")
        if result.get("errors"):
            raise SandboxError(f"{label} > {step}: {result['errors']}")
        answer = answers.get(step)
        if kind_of == "menu":
            payload: dict = {"next_step_id": choose_menu(result, answer)}
            print(f"{label} > {step}: {payload['next_step_id']}")
        elif kind_of == "form":
            payload = fill_form(ha, result, answer if isinstance(answer, dict) else {})
            shown_fields = ", ".join(f"{k}={shown(k, v)}" for k, v in payload.items())
            print(f"{label} > {step}: {shown_fields or 'defaults'}")
        else:
            raise SandboxError(f"{label} > {step}: can't handle a {kind_of!r} step")
        fingerprint = json.dumps([step, payload], sort_keys=True)
        if fingerprint in submitted:
            raise SandboxError(f"{label} keeps coming back to {step!r}")
        submitted.add(fingerprint)
        result = ha.post(f"{base}/{result['flow_id']}", payload)
    raise SandboxError(f"{label} didn't finish in {MAX_STEPS} screens")


def wait_until_loaded(ha: HomeAssistant, domain: str, entry_id: str, timeout: float):
    """Wait for the entry to finish setting up."""
    deadline = time.monotonic() + timeout
    while True:
        entry = next(e for e in ha.entries(domain) if e["entry_id"] == entry_id)
        state = entry["state"]
        if state == "loaded":
            print(f"Entry {entry['title']!r} loaded")
            return
        if state in ("setup_error", "migration_error", "failed_unload"):
            raise SandboxError(
                f"entry {entry['title']!r} is {state}: {entry.get('reason')}"
            )
        if time.monotonic() > deadline:
            raise SandboxError(
                f"entry {entry['title']!r} still {state} after {timeout:.0f}s: "
                f"{entry.get('reason')} (see the Home Assistant log)"
            )
        time.sleep(3)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://localhost:8123")
    parser.add_argument(
        "--answers",
        type=Path,
        action="append",
        help="answer file(s), laid over each other in order "
        "(default: sandbox_answers.json, then sandbox_answers.local.json)",
    )
    parser.add_argument(
        "--new-entry",
        action="store_true",
        help="run the config flow even when an entry already exists",
    )
    parser.add_argument("--timeout", type=float, default=300)
    args = parser.parse_args()

    paths = args.answers or [p for p in (DEFAULT_ANSWERS, LOCAL_ANSWERS) if p.exists()]
    answers = load_answers(paths)
    try:
        domain = integration_domain()
        ha = HomeAssistant(args.url)
        ha.wait_until_up(args.timeout)
        ha.sign_in(answers["user"])

        existing = ha.entries(domain)
        if existing and not args.new_entry:
            entry_id = existing[0]["entry_id"]
            print(f"Using existing entry {existing[0]['title']!r}")
        elif answers.get("config_flow") is None:
            print("No config_flow answers: stopping after sign-in")
            return 0
        else:
            result = run_flow(
                ha, "Config flow", CONFIG_FLOW, domain, answers["config_flow"]
            )
            entry_id = result["result"]["entry_id"]

        if answers.get("options_flow") is not None:
            wait_until_loaded(ha, domain, entry_id, args.timeout)
            run_flow(
                ha, "Options flow", OPTIONS_FLOW, entry_id, answers["options_flow"]
            )
            wait_until_loaded(ha, domain, entry_id, args.timeout)
    except SandboxError as err:
        print(f"❌ {err}", file=sys.stderr)
        return 1

    print(f"✅ Sandbox ready at {args.url} (user {answers['user']['username']!r})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
