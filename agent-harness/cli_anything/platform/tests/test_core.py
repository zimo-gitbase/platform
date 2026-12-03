"""Unit tests for cli-anything-platform (no real backend required)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import click
import pytest
from click.testing import CliRunner

from cli_anything.platform.core import config as config_mod
from cli_anything.platform.core.client import PlatformClient, PlatformError, normalize_path
from cli_anything.platform.core.output import display_width, table, truncate
from cli_anything.platform.core.parsing import load_json_object, load_json_value
from cli_anything.platform.core.projects import require_project
from cli_anything.platform.platform_cli import cli


# ---------------------------------------------------------------------------
# fake platform backend
# ---------------------------------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    server_version = "FakePlatform/1.0"

    def log_message(self, fmt, *args):  # silence
        return

    def _respond(self, status: int, payload, content_type: str = "application/json"):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self, method: str):
        parsed = self.server.urlparse(self.path)
        path = parsed.path
        query = parsed.query
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        self.server.requests.append(
            {
                "method": method,
                "path": path,
                "query": query,
                "headers": dict(self.headers),
                "body": body,
            }
        )

        if path == "/api/health/":
            return self._respond(200, {"status": "ok", "database": True})
        if path == "/api/projects/" and method == "GET":
            return self._respond(
                200,
                {
                    "projects": [
                        {"id": 2, "name": "Demo", "key": "DEMO", "role": "owner", "can_write": True}
                    ]
                },
            )
        if path == "/api/projects/" and method == "POST":
            payload = json.loads(body or b"{}")
            return self._respond(201, {"id": 9, **payload, "role": "owner", "can_write": True})
        if path == "/api/auth/login":
            return self._respond(200, {"token": "tok-abcdefghijklmnop", "username": "tester"})
        if path == "/api/auth/me":
            return self._respond(
                200,
                {"setup_needed": False, "auth_required": False, "username": "tester", "is_staff": True},
            )
        if path == "/api/bad":
            return self._respond(400, {"error": "required field missing"})
        if path == "/api/unauthorized":
            return self._respond(401, {"error": "token expired"})
        if path == "/api/blob":
            return self._respond(200, b"\x00\x01\x02", "application/octet-stream")
        if path == "/api/upload":
            content_type = self.headers.get("Content-Type", "")
            return self._respond(
                200,
                {
                    "multipart": content_type.startswith("multipart/form-data"),
                    "has_filename": b'filename="sample.txt"' in body,
                    "has_field": b'name="title"' in body,
                },
            )
        if path == "/api/echo":
            return self._respond(200, {"query": query, "method": method})
        return self._respond(404, {"error": "not found"})

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_DELETE(self):
        self._handle("DELETE")

    def do_PATCH(self):
        self._handle("PATCH")


@pytest.fixture()
def fake_backend():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.requests = []
    import urllib.parse

    server.urlparse = urllib.parse.urlparse
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    yield {"url": url, "server": server}
    server.shutdown()
    server.server_close()


@pytest.fixture()
def isolated_config(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setenv(config_mod.CONFIG_PATH_ENV, str(path))
    monkeypatch.delenv("PLATFORM_BASE_URL", raising=False)
    monkeypatch.delenv("PLATFORM_TOKEN", raising=False)
    monkeypatch.delenv("PLATFORM_PROJECT", raising=False)
    monkeypatch.delenv("PLATFORM_TIMEOUT", raising=False)
    return path


# ---------------------------------------------------------------------------
# core.client
# ---------------------------------------------------------------------------


def test_normalize_path_prefixes_api():
    assert normalize_path("projects/") == "/api/projects/"
    assert normalize_path("/projects/") == "/api/projects/"
    assert normalize_path("/api/projects/") == "/api/projects/"


def test_client_get_json_and_auth(fake_backend):
    client = PlatformClient(fake_backend["url"], token="secret-token")
    payload = client.get("/api/auth/me")
    assert payload["username"] == "tester"
    request = fake_backend["server"].requests[-1]
    assert request["headers"]["Authorization"] == "Bearer secret-token"


def test_client_query_encoding(fake_backend):
    client = PlatformClient(fake_backend["url"])
    payload = client.get("/api/echo", params={"q": "同步 码", "limit": 5})
    assert "q=%E5%90%8C%E6%AD%A5+%E7%A0%81" in payload["query"]
    assert "limit=5" in payload["query"]


def test_client_post_json_body(fake_backend):
    client = PlatformClient(fake_backend["url"])
    payload = client.post("/api/projects/", {"name": "新项目", "key": "NEW"})
    assert payload["id"] == 9
    body = json.loads(fake_backend["server"].requests[-1]["body"])
    assert body["name"] == "新项目"
    assert body["key"] == "NEW"


def test_client_error_message(fake_backend):
    client = PlatformClient(fake_backend["url"])
    with pytest.raises(PlatformError) as exc:
        client.get("/api/bad")
    assert exc.value.status == 400
    assert "required field missing" in str(exc.value)


def test_client_401_hint(fake_backend):
    client = PlatformClient(fake_backend["url"])
    with pytest.raises(PlatformError) as exc:
        client.get("/api/unauthorized")
    assert "auth login" in str(exc.value)


def test_client_connection_error():
    client = PlatformClient("http://127.0.0.1:1", timeout=0.2)
    with pytest.raises(PlatformError) as exc:
        client.get("/api/health/")
    assert "--base-url" in str(exc.value)


def test_client_download_raw(fake_backend):
    client = PlatformClient(fake_backend["url"])
    assert client.download("/api/blob") == b"\x00\x01\x02"


def test_client_multipart_upload(fake_backend, tmp_path):
    sample = tmp_path / "sample.txt"
    sample.write_text("hello", encoding="utf-8")
    client = PlatformClient(fake_backend["url"])
    payload = client.request(
        "POST",
        "/api/upload",
        data={"title": "demo"},
        files={"file": str(sample)},
    )
    assert payload["multipart"] is True
    assert payload["has_filename"] is True
    assert payload["has_field"] is True


# ---------------------------------------------------------------------------
# core.config
# ---------------------------------------------------------------------------


def test_config_defaults(isolated_config):
    resolved = config_mod.resolve()
    assert resolved["base_url"] == config_mod.DEFAULT_BASE_URL
    assert resolved["token"] == ""
    assert resolved["project_id"] is None
    assert resolved["timeout"] == config_mod.DEFAULT_TIMEOUT


def test_config_flag_overrides_env_and_file(isolated_config, monkeypatch):
    config_mod.save_config({"base_url": "http://file-host:1", "token": "file-token", "project_id": 3})
    monkeypatch.setenv("PLATFORM_BASE_URL", "http://env-host:2")
    monkeypatch.setenv("PLATFORM_TOKEN", "env-token")
    monkeypatch.setenv("PLATFORM_PROJECT", "4")
    resolved = config_mod.resolve(
        cli_base_url="http://cli-host:3", cli_token="cli-token", cli_project=5
    )
    assert resolved["base_url"] == "http://cli-host:3"
    assert resolved["token"] == "cli-token"
    assert resolved["project_id"] == 5


def test_config_env_overrides_file(isolated_config, monkeypatch):
    config_mod.save_config({"base_url": "http://file-host:1"})
    monkeypatch.setenv("PLATFORM_BASE_URL", "http://env-host:2")
    assert config_mod.resolve()["base_url"] == "http://env-host:2"


def test_mask_token():
    assert config_mod.mask_token("") == ""
    assert config_mod.mask_token("short") == "*****"
    masked = config_mod.mask_token("tok-abcdefghijklmnop")
    assert masked.startswith("tok-ab")
    assert masked.endswith("mnop")
    assert "…" in masked


def test_save_config_permissions(isolated_config):
    path = config_mod.save_config({"token": "x"})
    assert path == isolated_config
    assert (path.stat().st_mode & 0o777) == 0o600
    assert config_mod.load_config()["token"] == "x"


def test_update_config_removes_none(isolated_config):
    config_mod.update_config(project_id=2, token="abc")
    assert config_mod.load_config()["project_id"] == 2
    config_mod.update_config(project_id=None)
    assert "project_id" not in config_mod.load_config()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"cli_base_url": "ftp://nope"},
        {"cli_project": "abc"},  # type: ignore[dict-item]
        {"cli_timeout": -1},
    ],
)
def test_config_rejects_invalid_values(isolated_config, kwargs):
    with pytest.raises(config_mod.ConfigError):
        config_mod.resolve(**kwargs)


# ---------------------------------------------------------------------------
# core.output
# ---------------------------------------------------------------------------


def test_display_width_counts_cjk():
    assert display_width("abc") == 3
    assert display_width("测试") == 4
    assert display_width("a测") == 3


def test_truncate_respects_width():
    text = "需求" * 30
    out = truncate(text, 20)
    assert out.endswith("…")
    assert display_width(out) <= 20


def test_table_alignment_with_cjk():
    rendered = table(["编号", "标题"], [["REQ-001", "同步码"], ["REQ-2", "登录"]])
    lines = rendered.splitlines()
    assert len(lines) == 4
    assert "REQ-001" in lines[2]


def test_emit_json_mode():
    runner = CliRunner()

    @click.command()
    @click.pass_context
    def cmd(ctx):
        ctx.obj = {"json": True}
        from cli_anything.platform.core.output import emit

        emit(ctx, {"ok": True})

    result = runner.invoke(cmd)
    assert json.loads(result.output) == {"ok": True}


# ---------------------------------------------------------------------------
# core.parsing
# ---------------------------------------------------------------------------


def test_load_json_value_inline():
    assert load_json_value('{"a": 1}') == {"a": 1}
    assert load_json_value("[1, 2]") == [1, 2]


def test_load_json_value_file(tmp_path):
    path = tmp_path / "payload.json"
    path.write_text('{"name": "x"}', encoding="utf-8")
    assert load_json_value("@" + str(path)) == {"name": "x"}


def test_load_json_value_invalid():
    with pytest.raises(click.ClickException):
        load_json_value("{not json")


def test_load_json_object_rejects_array():
    with pytest.raises(click.ClickException):
        load_json_object("[1, 2]")


# ---------------------------------------------------------------------------
# core.projects
# ---------------------------------------------------------------------------


class _ProjectClient:
    def __init__(self, projects):
        self.projects = projects

    def get(self, _path):
        return {"projects": self.projects}


def _ctx(projects, project_id=None):
    ctx = click.Context(click.Command("x"))
    ctx.obj = {"client": _ProjectClient(projects), "project_id": project_id}
    return ctx


def test_require_project_explicit():
    assert require_project(_ctx([], project_id=7), 9) == 9


def test_require_project_configured():
    assert require_project(_ctx([], project_id=7)) == 7


def test_require_project_single():
    assert require_project(_ctx([{"id": 3, "name": "Only"}])) == 3


def test_require_project_none():
    with pytest.raises(click.ClickException) as exc:
        require_project(_ctx([]))
    assert "project create" in str(exc.value)


def test_require_project_many():
    with pytest.raises(click.ClickException) as exc:
        require_project(_ctx([{"id": 1, "name": "A"}, {"id": 2, "name": "B"}]))
    assert "1=A" in str(exc.value) and "2=B" in str(exc.value)


# ---------------------------------------------------------------------------
# CLI surface
# ---------------------------------------------------------------------------


def test_root_help_lists_groups():
    result = CliRunner().invoke(cli, ["--help"])
    assert result.exit_code == 0
    for name in ("project", "requirement", "testcase", "defect", "quality", "asset", "admin"):
        assert name in result.output


@pytest.mark.parametrize(
    "group",
    ["config", "auth", "project", "requirement", "testcase", "defect", "plan", "pipeline",
     "run", "quality", "asset", "admin", "api"],
)
def test_group_help_exits_zero(group):
    result = CliRunner().invoke(cli, [group, "--help"])
    assert result.exit_code == 0
    assert "Usage" in result.output


def test_json_after_subcommand(fake_backend, isolated_config):
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["--base-url", fake_backend["url"], "project", "list", "--json"],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["projects"][0]["key"] == "DEMO"


def test_config_path_and_show(fake_backend, isolated_config):
    config_mod.save_config(
        {"base_url": fake_backend["url"], "token": "tok-abcdefghijklmnop", "project_id": 2}
    )
    runner = CliRunner()
    path_result = runner.invoke(cli, ["config", "path"])
    assert str(isolated_config) in path_result.output
    show_result = runner.invoke(cli, ["config", "show", "--json"])
    payload = json.loads(show_result.output)
    assert payload["token"].startswith("tok-ab")
    assert payload["token"].endswith("mnop")
    assert payload["project_id"] == 2


def test_auth_login_saves_token(fake_backend, isolated_config):
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["--base-url", fake_backend["url"], "auth", "login", "--username", "tester",
         "--password", "secret"],
    )
    assert result.exit_code == 0, result.output
    assert "登录成功" in result.output
    assert config_mod.load_config()["token"] == "tok-abcdefghijklmnop"


def test_auth_me_json(fake_backend, isolated_config):
    result = CliRunner().invoke(
        cli, ["--base-url", fake_backend["url"], "auth", "me", "--json"]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["username"] == "tester"


def test_api_call_normalizes_path(fake_backend, isolated_config):
    result = CliRunner().invoke(
        cli,
        ["--base-url", fake_backend["url"], "api", "call", "GET", "/health/", "--json"],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["status"] == "ok"
    assert fake_backend["server"].requests[-1]["path"] == "/api/health/"


def test_project_use_persists(fake_backend, isolated_config):
    result = CliRunner().invoke(
        cli, ["--base-url", fake_backend["url"], "project", "use", "2"]
    )
    assert result.exit_code == 0, result.output
    assert config_mod.load_config()["project_id"] == 2


def test_project_use_unknown(fake_backend, isolated_config):
    result = CliRunner().invoke(
        cli, ["--base-url", fake_backend["url"], "project", "use", "99"]
    )
    assert result.exit_code != 0
    assert "找不到项目" in result.output


def test_status_json(fake_backend, isolated_config):
    result = CliRunner().invoke(
        cli, ["--base-url", fake_backend["url"], "status", "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["health"]["status"] == "ok"
    assert payload["project_count"] == 1


def test_version_flag():
    result = CliRunner().invoke(cli, ["--version"])
    assert result.exit_code == 0
    assert "1.0.0" in result.output
