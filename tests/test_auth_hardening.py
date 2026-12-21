import hashlib
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

import src.api as api
import src.auth as auth
from src.agent_loop import AgentLoopResult


ORIGIN = "http://testserver"
USERNAME = "synthetic-user"
PASSWORD = "synthetic-password"
SALT = b"test-salt-123456"
DIGEST = hashlib.scrypt(PASSWORD.encode(), salt=SALT, n=16384, r=8, p=1, dklen=32)
PASSWORD_HASH = f"scrypt:16384:8:1:{SALT.hex()}:{DIGEST.hex()}"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AUTH_TRUSTED_ORIGINS", ORIGIN)
    monkeypatch.setenv("AUTH_USERNAME", USERNAME)
    monkeypatch.setenv("AUTH_PASSWORD_HASH", PASSWORD_HASH)
    monkeypatch.delenv("AUTH_USERNAME_FILE", raising=False)
    monkeypatch.delenv("AUTH_PASSWORD_HASH_FILE", raising=False)
    monkeypatch.setattr(auth, "_sessions", {})
    monkeypatch.setattr(auth, "_login_failures", [])
    monkeypatch.setattr(auth, "_login_blocked_until", 0.0)
    monkeypatch.setattr(
        sqlite3, "connect", lambda *args, **kwargs: pytest.fail("Database access forbidden")
    )
    with TestClient(api.app, headers={"Origin": ORIGIN}) as test_client:
        yield test_client


def login(client):
    return client.post("/auth/login", json={"username": USERNAME, "password": PASSWORD})


@pytest.mark.parametrize(
    "body",
    [
        {"password": PASSWORD},
        {"username": USERNAME, "password": PASSWORD * 100},
        {"username": USERNAME * 50, "password": PASSWORD},
        {"username": USERNAME, "password": {"nested": PASSWORD}},
        {"username": USERNAME, "password": ""},
    ],
)
def test_invalid_login_redacts_credential_values_from_response_and_logs(client, caplog, body):
    response = client.post("/auth/login", json=body)
    assert response.status_code == 422
    assert USERNAME not in response.text
    assert PASSWORD not in response.text
    assert USERNAME not in caplog.text
    assert PASSWORD not in caplog.text


def test_non_login_validation_error_remains_detailed(client, monkeypatch, authenticated_session):
    client.cookies.set("session", authenticated_session)
    monkeypatch.setitem(api.app.dependency_overrides, api.get_chatbot, lambda: object())
    response = client.post("/agent/chat", json={"message": ""})
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)


def configure_file_credentials(monkeypatch, tmp_path):
    username = tmp_path / "synthetic-username"
    password_hash = tmp_path / "synthetic-hash"
    username.write_text(USERNAME + "\n", encoding="utf-8")
    password_hash.write_text(PASSWORD_HASH + "\n", encoding="utf-8")
    monkeypatch.delenv("AUTH_USERNAME")
    monkeypatch.delenv("AUTH_PASSWORD_HASH")
    monkeypatch.setenv("AUTH_USERNAME_FILE", str(username))
    monkeypatch.setenv("AUTH_PASSWORD_HASH_FILE", str(password_hash))
    return username, password_hash


def test_file_credentials_allow_valid_login(client, monkeypatch, tmp_path, caplog):
    configure_file_credentials(monkeypatch, tmp_path)
    response = login(client)
    assert response.status_code == 200
    assert PASSWORD not in response.text
    assert PASSWORD_HASH not in response.text
    assert PASSWORD not in caplog.text
    assert PASSWORD_HASH not in caplog.text


def test_file_and_environment_can_be_used_for_different_settings(client, monkeypatch, tmp_path):
    configure_file_credentials(monkeypatch, tmp_path)
    monkeypatch.delenv("AUTH_USERNAME_FILE")
    monkeypatch.setenv("AUTH_USERNAME", USERNAME)
    assert login(client).status_code == 200


def test_plain_environment_credentials_do_not_require_secret_group(client, monkeypatch):
    monkeypatch.setenv("AUTH_SECRETS_GID", "invalid")
    assert login(client).status_code == 200


@pytest.mark.parametrize("variable", ["AUTH_USERNAME", "AUTH_PASSWORD_HASH"])
def test_file_and_environment_conflict_is_rejected(client, monkeypatch, tmp_path, caplog, variable):
    configure_file_credentials(monkeypatch, tmp_path)
    monkeypatch.setenv(variable, USERNAME if variable == "AUTH_USERNAME" else PASSWORD_HASH)
    response = login(client)
    assert response.status_code == 503
    assert PASSWORD_HASH not in response.text
    assert PASSWORD_HASH not in caplog.text


def test_missing_file_never_falls_back_to_environment(client, monkeypatch, tmp_path):
    username, _ = configure_file_credentials(monkeypatch, tmp_path)
    username.unlink()
    monkeypatch.setenv("AUTH_USERNAME", USERNAME)
    assert login(client).status_code == 503


@pytest.mark.parametrize("variable", ["AUTH_USERNAME_FILE", "AUTH_PASSWORD_HASH_FILE"])
@pytest.mark.parametrize("kind", ["missing", "empty_path", "directory", "empty_file", "invalid_utf8"])
def test_invalid_secret_file_fails_closed(client, monkeypatch, tmp_path, variable, kind):
    username, password_hash = configure_file_credentials(monkeypatch, tmp_path)
    path = username if variable == "AUTH_USERNAME_FILE" else password_hash
    if kind == "missing":
        path.unlink()
    elif kind == "empty_path":
        monkeypatch.setenv(variable, "")
    elif kind == "directory":
        monkeypatch.setenv(variable, str(tmp_path))
    elif kind == "empty_file":
        path.write_text(" \t\n", encoding="utf-8")
    elif kind == "invalid_utf8":
        path.write_bytes(b"\xff")
    response = login(client)
    assert response.status_code == 503
    assert PASSWORD not in response.text
    assert PASSWORD_HASH not in response.text


def test_malformed_hash_file_is_rejected(client, monkeypatch, tmp_path):
    _, password_hash = configure_file_credentials(monkeypatch, tmp_path)
    password_hash.write_text("not-a-valid-hash\n", encoding="utf-8")
    assert login(client).status_code == 503


@pytest.mark.parametrize("kind", ["oversized", "multiline", "control"])
@pytest.mark.parametrize("variable", ["AUTH_USERNAME_FILE", "AUTH_PASSWORD_HASH_FILE"])
def test_malformed_secret_files_are_rejected(client, monkeypatch, tmp_path, variable, kind):
    username, password_hash = configure_file_credentials(monkeypatch, tmp_path)
    path = username if variable == "AUTH_USERNAME_FILE" else password_hash
    valid = USERNAME if variable == "AUTH_USERNAME_FILE" else PASSWORD_HASH
    contents = {
        "oversized": "x" * 4096 + "\nextra",
        "multiline": valid + "\nextra",
        "control": valid + "\x00",
    }
    path.write_text(contents[kind], encoding="utf-8")
    assert login(client).status_code == 503


def test_unreadable_secret_file_is_rejected(client, monkeypatch, tmp_path):
    username, _ = configure_file_credentials(monkeypatch, tmp_path)
    original_open = Path.open

    def deny_secret(path, *args, **kwargs):
        if path == username:
            raise PermissionError("synthetic read denied")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", deny_secret)
    assert login(client).status_code == 503


@pytest.mark.parametrize("group", ["", "0", "65534", "-1", "invalid", "32123"])
def test_secret_group_must_be_valid_and_present(client, monkeypatch, tmp_path, group):
    configure_file_credentials(monkeypatch, tmp_path)
    monkeypatch.setenv("AUTH_SECRETS_GID", group)
    monkeypatch.setattr(os, "getegid", lambda: 65534)
    monkeypatch.setattr(os, "getgroups", lambda: [])
    assert login(client).status_code == 503


def test_secret_group_can_access_synthetic_files(client, monkeypatch, tmp_path):
    configure_file_credentials(monkeypatch, tmp_path)
    monkeypatch.setenv("AUTH_SECRETS_GID", "32123")
    monkeypatch.setattr(os, "getegid", lambda: 65534)
    monkeypatch.setattr(os, "getgroups", lambda: [32123])
    assert login(client).status_code == 200


@pytest.mark.parametrize("origin", [None, "null", "https://evil.example", "http://testserver.evil.example"])
@pytest.mark.parametrize("route", ["/auth/login", "/auth/logout"])
def test_untrusted_or_missing_origin_is_rejected_for_auth_routes(client, origin, route):
    if origin is None:
        client.headers.pop("Origin", None)
    headers = {"Origin": origin} if origin is not None else {}
    response = client.post(
        route, json={"username": USERNAME, "password": PASSWORD}, headers=headers
    )
    assert response.status_code == 403
    assert "session" not in response.cookies


def test_multiple_origin_headers_are_rejected(client):
    client.headers.pop("Origin", None)
    response = client.post(
        "/auth/login",
        json={"username": USERNAME, "password": PASSWORD},
        headers=[("Origin", ORIGIN), ("Origin", "https://evil.example")],
    )
    assert response.status_code == 403


def test_untrusted_origin_does_not_execute_authenticated_chat(client, monkeypatch):
    agent_chat = AsyncMock(return_value=AgentLoopResult(content="ok", messages=[], rounds=1))
    monkeypatch.setitem(
        api.app.dependency_overrides, api.get_chatbot, lambda: SimpleNamespace(agent_chat=agent_chat)
    )
    assert login(client).status_code == 200
    response = client.post(
        "/agent/chat", json={"message": "hello"}, headers={"Origin": "https://evil.example"}
    )
    assert response.status_code == 403
    agent_chat.assert_not_awaited()
    assert client.post("/agent/chat", json={"message": "hello"}).status_code == 200
    agent_chat.assert_awaited_once()


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/chat"),
        ("POST", "/conversations/cleanup"),
        ("POST", "/memories"),
        ("DELETE", "/memories/1"),
        ("POST", "/documents/upload"),
        ("DELETE", "/documents/1"),
    ],
)
def test_untrusted_origin_is_rejected_before_chatbot_initialization(
    client, monkeypatch, method, path
):
    constructor = Mock(return_value=object())
    monkeypatch.setitem(api.app.dependency_overrides, api.get_chatbot, constructor)
    assert login(client).status_code == 200
    response = client.request(method, path, headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    constructor.assert_not_called()


@pytest.mark.parametrize(
    "configured", [None, "", "*", "null", "http://testserver/path", "http://testserver,"]
)
def test_invalid_or_missing_trusted_origin_configuration_fails_closed(client, monkeypatch, configured):
    if configured is None:
        monkeypatch.delenv("AUTH_TRUSTED_ORIGINS")
    else:
        monkeypatch.setenv("AUTH_TRUSTED_ORIGINS", configured)
    assert login(client).status_code == 503


def test_valid_auth_without_origin_does_not_make_state_changes(client, monkeypatch):
    agent_chat = AsyncMock(return_value=AgentLoopResult(content="ok", messages=[], rounds=1))
    monkeypatch.setitem(
        api.app.dependency_overrides, api.get_chatbot, lambda: SimpleNamespace(agent_chat=agent_chat)
    )
    assert login(client).status_code == 200
    assert client.post(
        "/agent/chat", json={"message": "hello"}, headers={"Origin": ""}
    ).status_code == 403
    agent_chat.assert_not_awaited()
