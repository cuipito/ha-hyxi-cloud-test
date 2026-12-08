"""An OpenAI-compatible chat completions endpoint answered by Claude Code.

Each request runs ``claude -p`` once, signed in with the owner's Claude
subscription (a token from ``claude setup-token``), with Claude Code's own
system prompt, tools, MCP servers, skills and settings switched off. The
answer comes back in the OpenAI chat completions format, so anything that
talks to an OpenAI-compatible server (the HYXI Energy Manager's AI planner)
can use it.

Personal development use only: every request counts against the
subscription's usage limits. Standard library only, so it runs on a plain
Alpine image.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger("claude_bridge")

OPTIONS_FILE = Path("/data/options.json")
DEFAULT_CONFIG_DIR = "/data/claude"
DEFAULT_PORT = 8099
DEFAULT_MODEL = "haiku"
DEFAULT_TIMEOUT_S = 150
MAX_BODY_BYTES = 2 * 1024 * 1024
MODEL_ALIASES = ("haiku", "sonnet", "opus", "fable")
# Request model names that mean "the app's default model".
DEFAULT_MODEL_NAMES = frozenset({"", "default", "claude", "claude-code"})
EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max"})
AUTH_ERRORS = frozenset(
    {"no_credential", "authentication_failed", "oauth_org_not_allowed"}
)
# Reason phrases are sent as Latin-1; keep them plain ASCII.
NON_ASCII_RE = re.compile(r"[^\x20-\x7e\s]")
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,99}$")
JSON_ONLY = "Answer with one JSON object and nothing else: no prose, no code fences."
# Environment passed on to Claude Code. Anthropic API keys are left out on
# purpose: with one set, Claude Code would bill the API instead of the
# subscription.
PASSED_ENV = (
    "PATH",
    "TZ",
    "LANG",
    "LC_ALL",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "https_proxy",
    "http_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "NODE_EXTRA_CA_CERTS",
)


class BridgeError(Exception):
    """A request that can't be answered, with the HTTP status to send."""

    def __init__(self, status: int, message: str, kind: str = "bridge_error"):
        super().__init__(message)
        self.status = status
        self.message = message
        self.kind = kind


@dataclass(frozen=True)
class Settings:
    """The app's options."""

    model: str = DEFAULT_MODEL
    timeout: int = DEFAULT_TIMEOUT_S
    effort: str = ""
    api_key: str = field(default="", repr=False)
    oauth_token: str = field(default="", repr=False)
    config_dir: str = DEFAULT_CONFIG_DIR
    port: int = DEFAULT_PORT
    claude: str = "claude"
    log_level: str = "info"


def load_settings(
    options_file: Path = OPTIONS_FILE, environ: dict[str, str] | None = None
) -> Settings:
    """Read the options: the app's options file, then environment variables
    (``CLAUDE_BRIDGE_*`` and ``CLAUDE_CODE_OAUTH_TOKEN``) on top."""
    env = os.environ if environ is None else environ
    options: dict[str, Any] = {}
    if options_file.is_file():
        options = json.loads(options_file.read_text(encoding="utf-8"))

    def pick(key: str, default: Any) -> Any:
        value = env.get(f"CLAUDE_BRIDGE_{key.upper()}")
        if value is None:
            value = options.get(key)
        return default if value is None or value == "" else value

    effort = str(pick("effort", "")).strip().lower()
    model = str(pick("model", DEFAULT_MODEL)).strip()
    if not MODEL_RE.match(model):
        raise ValueError(f"invalid model name {model!r}")
    return Settings(
        model=model,
        timeout=max(10, int(pick("timeout", DEFAULT_TIMEOUT_S))),
        effort=effort if effort in EFFORTS else "",
        api_key=str(pick("api_key", "")).strip(),
        oauth_token=clean_token(
            env.get("CLAUDE_CODE_OAUTH_TOKEN") or options.get("oauth_token") or ""
        ),
        config_dir=str(pick("config_dir", DEFAULT_CONFIG_DIR)),
        port=int(pick("port", DEFAULT_PORT)),
        claude=str(pick("claude", "claude")),
        log_level=str(pick("log_level", "info")).lower(),
    )


def clean_token(value: Any) -> str:
    """The token without the line breaks, spaces and quotes a copy from a
    terminal can bring along."""
    return re.sub(r"\s+", "", str(value)).strip("'\"")


# ── Request → prompt ─────────────────────────────────────────────────────


def _text(content: Any) -> str:
    """A message's text: a string, or the text parts of a content list."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict) and part.get("type") in ("text", "input_text")
        )
    return "" if content is None else str(content)


def build_prompt(body: dict[str, Any]) -> tuple[str, str]:
    """The system prompt and the prompt for one chat completions request."""
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise BridgeError(400, "messages must be a non-empty list", "invalid_request")
    system: list[str] = []
    turns: list[tuple[str, str]] = []
    for message in messages:
        if not isinstance(message, dict):
            raise BridgeError(400, "each message must be an object", "invalid_request")
        role = str(message.get("role", "user"))
        text = _text(message.get("content"))
        if role in ("system", "developer"):
            system.append(text)
        else:
            turns.append((role, text))
    if not turns:
        raise BridgeError(400, "no user message", "invalid_request")
    response_format = body.get("response_format")
    if isinstance(response_format, dict) and response_format.get("type") in (
        "json_object",
        "json_schema",
    ):
        system.append(JSON_ONLY)
    if len(turns) == 1:
        prompt = turns[0][1]
    else:
        prompt = "\n\n".join(f"{role.capitalize()}: {text}" for role, text in turns)
    return "\n\n".join(part for part in system if part), prompt


def pick_model(settings: Settings, requested: Any) -> str:
    """The request's model, or the app's default for an empty or generic one."""
    name = str(requested or "").strip()
    if name.lower() in DEFAULT_MODEL_NAMES:
        return settings.model
    if not MODEL_RE.match(name):
        raise BridgeError(400, f"invalid model name {name[:40]!r}", "invalid_request")
    return name


# ── Claude Code ──────────────────────────────────────────────────────────


def child_env(settings: Settings) -> dict[str, str]:
    """The environment Claude Code runs with."""
    env = {key: value for key in PASSED_ENV if (value := os.environ.get(key))}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env["HOME"] = settings.config_dir
    env["CLAUDE_CONFIG_DIR"] = settings.config_dir
    env["DISABLE_AUTOUPDATER"] = "1"
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    if settings.oauth_token:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = settings.oauth_token
    return env


def claude_args(settings: Settings, model: str, system_file: Path) -> list[str]:
    """The command line for one answer: no tools, no MCP servers, no skills,
    no settings files, one turn, nothing saved."""
    args = [
        settings.claude,
        "-p",
        "--output-format",
        "json",
        "--model",
        model,
        "--system-prompt-file",
        str(system_file),
        "--tools",
        "",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--setting-sources",
        "",
        "--no-session-persistence",
        "--max-turns",
        "1",
    ]
    if settings.effort:
        args += ["--effort", settings.effort]
    return args


def parse_result(stdout: str) -> dict[str, Any]:
    """The ``result`` message from Claude Code's JSON output."""
    for line in reversed(stdout.strip().splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("type") == "result":
            return data
    try:
        data = json.loads(stdout)
    except ValueError:
        data = None
    if isinstance(data, dict) and data.get("type") == "result":
        return data
    raise BridgeError(502, "Claude Code gave no result", "claude_error")


def one_line(text: str, limit: int = 200) -> str:
    """A message fit for a log line and an HTTP reason phrase."""
    flat = " ".join(NON_ASCII_RE.sub("-", str(text)).split())
    return flat[:limit] or "unknown error"


def result_error(result: dict[str, Any]) -> BridgeError:
    """The HTTP error for a failed Claude Code run."""
    kind = str(result.get("api_error") or "claude_error")
    message = one_line(str(result.get("result") or kind))
    if kind == "rate_limit" or result.get("api_error_status") == 429:
        return BridgeError(429, f"Claude usage limit: {message}", kind)
    if kind in AUTH_ERRORS or result.get("api_error_status") in (401, 403):
        return BridgeError(503, f"Claude Code is not signed in: {message}", kind)
    if kind == "model_not_found":
        return BridgeError(404, f"unknown model: {message}", kind)
    return BridgeError(502, f"Claude Code: {message}", kind)


class Claude:
    """Runs Claude Code, one request at a time."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.Lock()
        Path(settings.config_dir).mkdir(parents=True, exist_ok=True)

    def version(self) -> str:
        """Claude Code's version, or why it can't run."""
        try:
            done = subprocess.run(  # noqa: S603
                [self.settings.claude, "--version"],
                capture_output=True,
                text=True,
                timeout=30,
                env=child_env(self.settings),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as err:
            return f"not runnable ({type(err).__name__})"
        return (done.stdout or done.stderr).strip() or f"exit {done.returncode}"

    def signed_in(self) -> bool:
        """Whether a token or a stored login is there to use."""
        return (
            bool(self.settings.oauth_token)
            or (Path(self.settings.config_dir) / ".credentials.json").is_file()
        )

    def ask(self, model: str, system: str, prompt: str) -> dict[str, Any]:
        """Claude Code's ``result`` message for one prompt."""
        if not self._lock.acquire(  # pylint: disable=consider-using-with
            timeout=self.settings.timeout
        ):
            raise BridgeError(503, "busy with another request", "busy")
        try:
            with tempfile.TemporaryDirectory(prefix="claude-bridge-") as work:
                system_file = Path(work) / "system.txt"
                system_file.write_text(system, encoding="utf-8")
                try:
                    done = subprocess.run(  # noqa: S603
                        claude_args(self.settings, model, system_file),
                        input=prompt,
                        capture_output=True,
                        text=True,
                        timeout=self.settings.timeout,
                        cwd=work,
                        env=child_env(self.settings),
                        check=False,
                    )
                except subprocess.TimeoutExpired as err:
                    raise BridgeError(
                        504,
                        f"no answer from Claude Code within {self.settings.timeout} s",
                        "timeout",
                    ) from err
                except OSError as err:
                    raise BridgeError(
                        502,
                        f"cannot start Claude Code ({err.strerror})",
                        "claude_error",
                    ) from err
        finally:
            self._lock.release()
        try:
            result = parse_result(done.stdout)
        except BridgeError:
            if done.stderr.strip():
                raise BridgeError(
                    502, f"Claude Code: {one_line(done.stderr)}", "claude_error"
                ) from None
            raise
        if result.get("is_error") or done.returncode:
            raise result_error(result)
        return result


def completion(model: str, result: dict[str, Any]) -> dict[str, Any]:
    """An OpenAI chat completion for Claude Code's result."""
    usage = result.get("usage") or {}
    prompt_tokens = sum(
        int(usage.get(key) or 0)
        for key in (
            "input_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
        )
    )
    completion_tokens = int(usage.get("output_tokens") or 0)
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": str(result["result"])},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


# ── HTTP ─────────────────────────────────────────────────────────────────


class Handler(BaseHTTPRequestHandler):
    """The HTTP endpoints: chat completions, models and health."""

    server_version = "ClaudeCodeBridge/1"
    claude: Claude  # set on the subclass that serve() builds

    def log_message(self, format: str, *args: Any) -> None:
        _LOGGER.debug("%s %s", self.address_string(), format % args)

    def _path(self) -> str:
        path = self.path.split("?", 1)[0].rstrip("/")
        return path.removeprefix("/v1")

    def _send(self, status: int, payload: dict[str, Any], reason: str = "") -> None:
        data = json.dumps(payload).encode()
        self.send_response(status, reason or None)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _error(self, err: BridgeError) -> None:
        self._send(
            err.status,
            {"error": {"message": err.message, "type": err.kind, "code": err.status}},
            reason=one_line(err.message),
        )

    def _authorized(self) -> bool:
        key = self.claude.settings.api_key
        if not key:
            return True
        given = self.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        return hmac.compare_digest(given.encode(), key.encode())

    def do_GET(self) -> None:  # pylint: disable=invalid-name
        """Health and model list."""
        path = self._path()
        if path in ("", "/health"):
            self._send(200, {"status": "ok", "signed_in": self.claude.signed_in()})
        elif path == "/models":
            if not self._authorized():
                self._error(BridgeError(401, "wrong API key", "invalid_api_key"))
                return
            names = dict.fromkeys((self.claude.settings.model, *MODEL_ALIASES))
            self._send(
                200,
                {
                    "object": "list",
                    "data": [
                        {"id": name, "object": "model", "owned_by": "anthropic"}
                        for name in names
                    ],
                },
            )
        else:
            self._error(BridgeError(404, "not found", "not_found"))

    def do_POST(self) -> None:  # pylint: disable=invalid-name
        """Chat completions."""
        try:
            if self._path() != "/chat/completions":
                raise BridgeError(404, "not found", "not_found")
            if not self._authorized():
                raise BridgeError(401, "wrong API key", "invalid_api_key")
            body = self._read_body()
            if body.get("stream"):
                raise BridgeError(400, "streaming is not supported", "invalid_request")
            model = pick_model(self.claude.settings, body.get("model"))
            system, prompt = build_prompt(body)
            started = time.monotonic()
            result = self.claude.ask(model, system, prompt)
        except BridgeError as err:
            _LOGGER.warning("Request refused: HTTP %s %s", err.status, err.message)
            self._error(err)
            return
        answer = completion(model, result)
        _LOGGER.info(
            "Answered with %s in %.1f s: %d characters in, %d out, %d+%d tokens",
            model,
            time.monotonic() - started,
            len(system) + len(prompt),
            len(answer["choices"][0]["message"]["content"]),
            answer["usage"]["prompt_tokens"],
            answer["usage"]["completion_tokens"],
        )
        self._send(200, answer)

    def _read_body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length <= 0 or length > MAX_BODY_BYTES:
            raise BridgeError(400, "missing or too large body", "invalid_request")
        try:
            body = json.loads(self.rfile.read(length))
        except ValueError as err:
            raise BridgeError(400, "body is not JSON", "invalid_request") from err
        if not isinstance(body, dict):
            raise BridgeError(400, "body must be a JSON object", "invalid_request")
        return body


def make_server(settings: Settings, host: str = "0.0.0.0") -> ThreadingHTTPServer:  # noqa: S104
    """The HTTP server, not yet serving."""
    handler = type("BoundHandler", (Handler,), {"claude": Claude(settings)})
    return ThreadingHTTPServer((host, settings.port), handler)


def main() -> None:
    """Start the endpoint with the app's options."""
    settings = load_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stdout,
    )
    server = make_server(settings)
    claude: Claude = server.RequestHandlerClass.claude  # type: ignore[attr-defined]
    _LOGGER.info(
        "Claude Code %s at %s", claude.version(), shutil.which(settings.claude)
    )
    if not claude.signed_in():
        _LOGGER.warning(
            "No Claude sign-in: run `claude setup-token` on a computer with a "
            "browser and paste the token into the oauth_token option"
        )
    _LOGGER.info(
        "Listening on port %d, default model %s, timeout %d s%s",
        settings.port,
        settings.model,
        settings.timeout,
        ", API key required" if settings.api_key else "",
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
