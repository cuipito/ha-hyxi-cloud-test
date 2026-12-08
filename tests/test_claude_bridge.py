"""Tests for the Claude Code bridge app (apps/claude_code_bridge).

A fake ``claude`` script stands in for Claude Code: it records how it was
called in its config directory and answers as that directory's
``fake.json`` says.
"""

from __future__ import annotations

import importlib.util
import json
import socket
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

APP_DIR = Path(__file__).parent.parent / "apps" / "claude_code_bridge"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "claude_bridge", APP_DIR / "claude_bridge.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bridge = _load()

FAKE_CLAUDE = """\
import json, os, sys, time
from pathlib import Path

config = Path(os.environ["CLAUDE_CONFIG_DIR"])
args = sys.argv[1:]
if args == ["--version"]:
    print("9.9.9 (Claude Code)")
    sys.exit(0)
system = Path(args[args.index("--system-prompt-file") + 1]).read_text()
(config / "last.json").write_text(json.dumps({
    "args": args,
    "stdin": sys.stdin.read(),
    "system": system,
    "env": dict(os.environ),
    "cwd": os.getcwd(),
}))
mode = json.loads((config / "fake.json").read_text())
time.sleep(mode.get("sleep", 0))
if "stderr" in mode:
    sys.stderr.write(mode["stderr"])
if "stdout" in mode:
    sys.stdout.write(mode["stdout"])
else:
    print(json.dumps({"type": "system", "subtype": "init"}))
    print(json.dumps({
        "type": "result",
        "is_error": mode.get("is_error", False),
        "result": mode.get("result", '{"slots": []}'),
        "api_error": mode.get("api_error"),
        "api_error_status": mode.get("api_error_status"),
        "usage": {"input_tokens": 10, "cache_read_input_tokens": 5,
                  "output_tokens": 7},
    }))
sys.exit(mode.get("exit", 0))
"""


@pytest.fixture
def fake_claude(tmp_path: Path) -> Path:
    """The fake Claude Code executable."""
    script = tmp_path / "claude"
    script.write_text(f"#!{sys.executable}\n{FAKE_CLAUDE}")
    script.chmod(0o755)
    return script


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    """Claude Code's config directory, with the fake's default answer."""
    path = tmp_path / "config"
    path.mkdir()
    (path / "fake.json").write_text("{}")
    return path


def _settings(fake_claude: Path, config_dir: Path, **kwargs: Any) -> Any:
    values: dict[str, Any] = {
        "claude": str(fake_claude),
        "config_dir": str(config_dir),
        "port": 0,
        "oauth_token": "tok-123",
    }
    values.update(kwargs)
    return bridge.Settings(**values)


@pytest.fixture
def serve(fake_claude: Path, config_dir: Path, socket_enabled: None) -> Iterator[Any]:
    """Start the bridge on a free local port; yields a function that starts
    one. The bridge is a real HTTP server, so the test needs sockets."""
    servers: list[Any] = []

    def start(**kwargs: Any) -> str:
        server = bridge.make_server(
            _settings(fake_claude, config_dir, **kwargs), host="127.0.0.1"
        )
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{server.server_address[1]}"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def _request(
    url: str,
    body: Any = None,
    headers: dict[str, str] | None = None,
    raw: bytes | None = None,
) -> tuple[int, str, dict[str, Any]]:
    data = (
        raw if raw is not None else None if body is None else json.dumps(body).encode()
    )
    request = urllib.request.Request(  # noqa: S310
        url, data=data, headers={"Content-Type": "application/json", **(headers or {})}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            return response.status, response.reason, json.loads(response.read())
    except urllib.error.HTTPError as err:
        return err.code, err.reason, json.loads(err.read())


CHAT = {
    "model": "haiku",
    "messages": [
        {"role": "system", "content": "You plan energy."},
        {"role": "user", "content": "Plan the next hours."},
    ],
    "temperature": 0.2,
    "response_format": {"type": "json_object"},
}


def test_chat_completion(serve: Any, config_dir: Path) -> None:
    """A request runs Claude Code once, locked down, and answers in the
    OpenAI format."""
    base = serve()
    status, _, payload = _request(f"{base}/v1/chat/completions", CHAT)
    assert status == 200
    assert payload["object"] == "chat.completion"
    assert payload["model"] == "haiku"
    assert payload["choices"][0]["message"] == {
        "role": "assistant",
        "content": '{"slots": []}',
    }
    assert payload["usage"] == {
        "prompt_tokens": 15,
        "completion_tokens": 7,
        "total_tokens": 22,
    }
    last = json.loads((config_dir / "last.json").read_text())
    args = last["args"]
    assert args[:4] == ["-p", "--output-format", "json", "--model"]
    assert args[4] == "haiku"
    assert args[args.index("--tools") + 1] == ""
    assert args[args.index("--setting-sources") + 1] == ""
    assert args[args.index("--max-turns") + 1] == "1"
    for flag in (
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
    ):
        assert flag in args
    assert "--effort" not in args
    assert last["stdin"] == "Plan the next hours."
    assert last["system"] == f"You plan energy.\n\n{bridge.JSON_ONLY}"
    env = last["env"]
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "tok-123"
    assert env["CLAUDE_CONFIG_DIR"] == str(config_dir)
    assert env["HOME"] == str(config_dir)
    assert not any(key.startswith("ANTHROPIC_") for key in env)
    # Runs in a scratch directory that is gone afterwards.
    assert not Path(last["cwd"]).exists()


def test_anthropic_keys_never_reach_claude(
    serve: Any, config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An API key in the app's environment would bill the API instead of the
    subscription, so Claude Code never sees one."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-pass")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "should-not-pass")
    base = serve(oauth_token="")
    assert _request(f"{base}/chat/completions", CHAT)[0] == 200
    env = json.loads((config_dir / "last.json").read_text())["env"]
    assert not any(key.startswith("ANTHROPIC_") for key in env)
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env


def test_default_model_and_effort(serve: Any, config_dir: Path) -> None:
    """A generic model name uses the app's model; the effort option is passed."""
    base = serve(model="sonnet", effort="low")
    body = {**CHAT, "model": "default"}
    status, _, payload = _request(f"{base}/v1/chat/completions", body)
    assert status == 200
    assert payload["model"] == "sonnet"
    args = json.loads((config_dir / "last.json").read_text())["args"]
    assert args[args.index("--model") + 1] == "sonnet"
    assert args[args.index("--effort") + 1] == "low"


def test_conversation_and_content_parts(serve: Any, config_dir: Path) -> None:
    """Several turns become one transcript; content lists keep their text."""
    base = serve()
    body = {
        "model": "claude-haiku-5-5",
        "messages": [
            {"role": "developer", "content": [{"type": "text", "text": "Be brief."}]},
            {"role": "user", "content": [{"type": "text", "text": "Hi"}, {"x": 1}]},
            {"role": "assistant", "content": "Hello"},
            {"role": "user", "content": None},
        ],
    }
    assert _request(f"{base}/v1/chat/completions", body)[0] == 200
    last = json.loads((config_dir / "last.json").read_text())
    assert last["system"] == "Be brief."
    assert last["stdin"] == "User: Hi\n\nAssistant: Hello\n\nUser: "
    assert last["args"][last["args"].index("--model") + 1] == "claude-haiku-5-5"


@pytest.mark.parametrize(
    ("fake", "status", "reason_start"),
    [
        (
            {
                "is_error": True,
                "result": "Not logged in \u00b7 Please run /login",
                "api_error": "no_credential",
            },
            503,
            "Claude Code is not signed in: Not logged in - Please run /login",
        ),
        (
            {
                "is_error": True,
                "result": "Failed to authenticate. API Error: 401 Invalid bearer token",
                "api_error_status": 401,
            },
            503,
            "Claude Code is not signed in: Failed to authenticate",
        ),
        (
            {"is_error": True, "result": "limit", "api_error": "rate_limit"},
            429,
            "Claude usage limit",
        ),
        (
            {"is_error": True, "result": "slow down", "api_error_status": 429},
            429,
            "Claude usage limit",
        ),
        (
            {"is_error": True, "result": "no", "api_error": "model_not_found"},
            404,
            "unknown model",
        ),
        ({"exit": 1, "result": "boom\nagain"}, 502, "Claude Code: boom again"),
        ({"stdout": "garbage", "stderr": "fatal: bad flag"}, 502, "Claude Code: fatal"),
        ({"stdout": ""}, 502, "Claude Code gave no result"),
        (
            {"stdout": json.dumps({"type": "result", "result": "a\nb"}, indent=1)},
            200,
            "OK",
        ),
    ],
)
def test_claude_failures(
    serve: Any,
    config_dir: Path,
    fake: dict[str, Any],
    status: int,
    reason_start: str,
) -> None:
    """Failed runs map to HTTP errors whose reason phrase says what went wrong
    (the AI planner shows the reason in its error)."""
    (config_dir / "fake.json").write_text(json.dumps(fake))
    base = serve()
    got_status, reason, payload = _request(f"{base}/v1/chat/completions", CHAT)
    assert got_status == status
    assert reason.startswith(reason_start)
    if status != 200:
        assert payload["error"]["message"].startswith(reason_start)


def test_timeout(serve: Any, config_dir: Path) -> None:
    """A run past the timeout is stopped and answered with 504."""
    (config_dir / "fake.json").write_text(json.dumps({"sleep": 5}))
    bridge_settings = serve(timeout=1)
    status, reason, _ = _request(f"{bridge_settings}/v1/chat/completions", CHAT)
    assert status == 504
    assert "within 1 s" in reason


def test_busy(fake_claude: Path, config_dir: Path) -> None:
    """A request that can't get its turn within the timeout is refused."""
    claude = bridge.Claude(_settings(fake_claude, config_dir, timeout=0))
    claude._lock.acquire()
    with pytest.raises(bridge.BridgeError) as err:
        claude.ask("haiku", "", "hi")
    assert err.value.status == 503


def test_cannot_start(serve: Any, tmp_path: Path) -> None:
    """A missing Claude Code binary gives a 502 and a readable version line."""
    base = serve(claude=str(tmp_path / "missing"))
    status, reason, _ = _request(f"{base}/v1/chat/completions", CHAT)
    assert status == 502
    assert reason.startswith("cannot start Claude Code")


def test_version_and_sign_in(
    fake_claude: Path, config_dir: Path, tmp_path: Path
) -> None:
    """The start-up checks: version, and whether there's a sign-in to use."""
    claude = bridge.Claude(_settings(fake_claude, config_dir))
    assert claude.version() == "9.9.9 (Claude Code)"
    assert claude.signed_in()
    unsigned = bridge.Claude(_settings(fake_claude, config_dir, oauth_token=""))
    assert not unsigned.signed_in()
    (config_dir / ".credentials.json").write_text("{}")
    assert unsigned.signed_in()
    missing = bridge.Claude(_settings(tmp_path / "missing", config_dir))
    assert missing.version().startswith("not runnable")


def test_api_key(serve: Any) -> None:
    """With an API key set, requests need it as a bearer token."""
    base = serve(api_key="secret")
    url = f"{base}/v1/chat/completions"
    assert _request(url, CHAT)[0] == 401
    assert _request(url, CHAT, {"Authorization": "Bearer wrong"})[0] == 401
    assert _request(url, CHAT, {"Authorization": "Bearer secret"})[0] == 200
    assert _request(f"{base}/v1/models")[0] == 401
    assert (
        _request(f"{base}/v1/models", headers={"Authorization": "Bearer secret"})[0]
        == 200
    )
    # Health needs no key.
    assert _request(f"{base}/health")[0] == 200


def test_get_endpoints(serve: Any) -> None:
    """Health, the model list and unknown paths."""
    base = serve(model="sonnet")
    assert _request(f"{base}/health") == (
        200,
        "OK",
        {"status": "ok", "signed_in": True},
    )
    _, _, models = _request(f"{base}/v1/models")
    assert [m["id"] for m in models["data"]] == ["sonnet", "haiku", "opus", "fable"]
    assert _request(f"{base}/nope")[0] == 404
    assert _request(f"{base}/v1/embeddings", CHAT)[0] == 404


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"not json", "body is not JSON"),
        (b"[]", "body must be a JSON object"),
        (json.dumps({**CHAT, "stream": True}).encode(), "streaming is not supported"),
        (json.dumps({**CHAT, "model": "--evil"}).encode(), "invalid model name"),
        (json.dumps({"messages": []}).encode(), "messages must be a non-empty list"),
        (json.dumps({"messages": ["x"]}).encode(), "each message must be an object"),
        (
            json.dumps({"messages": [{"role": "system", "content": "s"}]}).encode(),
            "no user message",
        ),
    ],
)
def test_bad_requests(serve: Any, raw: bytes, message: str) -> None:
    """Malformed requests are refused with 400 before Claude Code runs."""
    base = serve()
    status, _, payload = _request(f"{base}/v1/chat/completions", raw=raw)
    assert status == 400
    assert payload["error"]["message"].startswith(message)


def _raw_post(base: str, content_length: str) -> bytes:
    """Send only the headers of a POST with this Content-Length; the answer."""
    host, port = base.removeprefix("http://").split(":")
    with socket.create_connection((host, int(port)), timeout=10) as conn:
        conn.sendall(
            b"POST /v1/chat/completions HTTP/1.1\r\nHost: x\r\n"
            + f"Content-Length: {content_length}\r\n".encode()
            + b"Connection: close\r\n\r\n"
        )
        return conn.recv(4096)


@pytest.mark.parametrize("content_length", ["0", "abc", str(bridge.MAX_BODY_BYTES + 1)])
def test_body_length_refused(serve: Any, content_length: str) -> None:
    """A request without a body, with an unreadable Content-Length or past the
    size limit is refused before anything is read."""
    answer = _raw_post(serve(), content_length)
    assert answer.startswith(b"HTTP/1.0 400 missing or too large body")


def test_load_settings(tmp_path: Path) -> None:
    """Options come from the app's options file, with environment variables
    on top; invalid values fall back or are refused."""
    options = tmp_path / "options.json"
    assert bridge.load_settings(options, {}) == bridge.Settings()
    options.write_text(
        json.dumps(
            {
                "oauth_token": ' "sk-ant-oat01-abc\n def" ',
                "model": "sonnet",
                "timeout": 5,
                "effort": "default",
                "log_level": "DEBUG",
            }
        )
    )
    settings = bridge.load_settings(options, {})
    assert settings.oauth_token == "sk-ant-oat01-abcdef"
    assert settings.model == "sonnet"
    assert settings.timeout == 10
    assert settings.effort == ""
    assert settings.log_level == "debug"
    env = {
        "CLAUDE_CODE_OAUTH_TOKEN": "from-env",
        "CLAUDE_BRIDGE_MODEL": "opus",
        "CLAUDE_BRIDGE_EFFORT": "High",
        "CLAUDE_BRIDGE_PORT": "9000",
        "CLAUDE_BRIDGE_API_KEY": " key ",
    }
    settings = bridge.load_settings(options, env)
    assert (settings.oauth_token, settings.model, settings.effort) == (
        "from-env",
        "opus",
        "high",
    )
    assert (settings.port, settings.api_key) == (9000, "key")
    assert "from-env" not in repr(settings)
    with pytest.raises(ValueError, match="invalid model name"):
        bridge.load_settings(options, {"CLAUDE_BRIDGE_MODEL": "-x"})


def test_app_files_agree() -> None:
    """The app's options and the bridge's settings stay in step."""
    config = (APP_DIR / "config.yaml").read_text()
    for key in ("oauth_token", "model", "timeout", "effort", "api_key", "log_level"):
        assert f"  {key}:" in config
        assert key in bridge.Settings.__dataclass_fields__
    assert f"{bridge.DEFAULT_PORT}/tcp" in config
    assert f"model: {bridge.DEFAULT_MODEL}" in config
    assert f"timeout: {bridge.DEFAULT_TIMEOUT_S}" in config
    assert "claude_bridge.py" in (APP_DIR / "Dockerfile").read_text()


def test_main_logs_start(
    fake_claude: Path,
    config_dir: Path,
    socket_enabled: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Start-up logs the version and warns when there's no sign-in, without
    the token."""
    settings = _settings(fake_claude, config_dir, oauth_token="", api_key="k")
    monkeypatch.setattr(bridge, "load_settings", lambda: settings)
    served: list[Any] = []

    def serve_forever(server: Any) -> None:
        served.append(server)
        server.server_close()

    monkeypatch.setattr(bridge.ThreadingHTTPServer, "serve_forever", serve_forever)
    with caplog.at_level("INFO", logger="claude_bridge"):
        bridge.main()
    assert served
    assert "Claude Code 9.9.9 (Claude Code)" in caplog.text
    assert "No Claude sign-in" in caplog.text
    assert "API key required" in caplog.text
