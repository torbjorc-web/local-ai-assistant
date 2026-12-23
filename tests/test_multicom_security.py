import fnmatch
import hashlib
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

import src.api as api
import src.auth as auth
from src.agent_loop import AgentLoopResult
from src.chatbot import Chatbot


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def client(monkeypatch):
    salt = b"test-salt-123456"
    digest = hashlib.scrypt(b"test-password", salt=salt, n=16384, r=8, p=1, dklen=32)
    monkeypatch.setenv("AUTH_USERNAME", "test-user")
    monkeypatch.setenv("AUTH_TRUSTED_ORIGINS", "http://testserver")
    monkeypatch.setenv(
        "AUTH_PASSWORD_HASH",
        f"scrypt:16384:8:1:{salt.hex()}:{digest.hex()}",
    )
    monkeypatch.setattr(auth, "_sessions", {})
    monkeypatch.setattr(auth, "_login_failures", [])
    monkeypatch.setattr(auth, "_login_blocked_until", 0.0)
    with TestClient(api.app, headers={"Origin": "http://testserver"}) as test_client:
        yield test_client


def login(client):
    return client.post(
        "/auth/login",
        json={"username": "test-user", "password": "test-password"},
    )


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/agent/chat"),
        ("POST", "/chat"),
        ("POST", "/chat/stream"),
        ("POST", "/ego/read"),
        ("GET", "/conversations"),
        ("GET", "/memories"),
        ("GET", "/documents"),
        ("GET", "/job-agent/readiness"),
        ("GET", "/openapi.json"),
        ("GET", "/web-assets/private.txt"),
    ],
)
def test_sensitive_routes_reject_missing_and_invalid_sessions_before_initialization(
    client, monkeypatch, method, path
):
    forbidden_chatbot = Mock(return_value=SimpleNamespace())
    monkeypatch.setitem(api.app.dependency_overrides, api.get_chatbot, forbidden_chatbot)
    assert client.request(method, path, json={}).status_code == 401
    client.cookies.set("session", "invalid-session")
    assert client.request(method, path, json={}).status_code == 401
    forbidden_chatbot.assert_not_called()


def test_login_rejects_bad_credentials_and_accepts_valid_session(client, monkeypatch):
    agent_chat = AsyncMock(return_value=AgentLoopResult(content="ok", messages=[], rounds=1))
    monkeypatch.setitem(
        api.app.dependency_overrides,
        api.get_chatbot,
        lambda: SimpleNamespace(agent_chat=agent_chat),
    )
    bad = client.post(
        "/auth/login", json={"username": "test-user", "password": "incorrect"}
    )
    assert bad.status_code == 401
    assert client.post("/agent/chat", json={"message": "hello"}).status_code == 401
    assert login(client).status_code == 200
    assert client.post("/agent/chat", json={"message": "hello"}).status_code == 200
    agent_chat.assert_awaited_once_with("hello")
    assert client.post("/auth/logout").status_code == 204
    assert client.post("/agent/chat", json={"message": "hello"}).status_code == 401


def test_missing_auth_configuration_fails_closed(client, monkeypatch):
    monkeypatch.delenv("AUTH_PASSWORD_HASH")
    assert login(client).status_code == 503
    assert client.post("/agent/chat", json={"message": "hello"}).status_code == 401


def test_expired_session_is_rejected_before_chatbot_initialization(client, monkeypatch):
    forbidden_chatbot = Mock(return_value=SimpleNamespace())
    monkeypatch.setitem(api.app.dependency_overrides, api.get_chatbot, forbidden_chatbot)
    assert login(client).status_code == 200
    expiry = auth._now() + 3601
    monkeypatch.setattr(auth, "_now", lambda: expiry)
    assert client.post("/agent/chat", json={"message": "hello"}).status_code == 401
    forbidden_chatbot.assert_not_called()


@pytest.mark.parametrize("agent_id", ["job-agent", "timeplan", "lokal-booking-drammen", "unknown"])
@pytest.mark.anyio
async def test_unavailable_and_unknown_agents_are_rejected_before_chat_or_tools(agent_id):
    chatbot = object.__new__(Chatbot)
    chatbot.agent_loop = SimpleNamespace(
        run=AsyncMock(return_value=AgentLoopResult(content="wrong", messages=[], rounds=1))
    )
    chatbot.job_agent_loop = None
    chatbot.project_agent_loops = {}
    chatbot._begin_chat_turn = Mock(return_value=[])
    chatbot._save_assistant_message = Mock()

    with pytest.raises(ValueError, match="(?i)(unavailable|unknown)"):
        await chatbot.agent_chat("hello", agent_id=agent_id)

    chatbot._begin_chat_turn.assert_not_called()
    chatbot.agent_loop.run.assert_not_awaited()
    chatbot._save_assistant_message.assert_not_called()


@pytest.mark.anyio
async def test_disabled_job_agent_cannot_use_previously_initialized_loop(monkeypatch):
    monkeypatch.setenv("JOB_AGENT_ENABLED", "false")
    chatbot = object.__new__(Chatbot)
    chatbot.job_agent_loop = SimpleNamespace(run=AsyncMock())
    chatbot._begin_chat_turn = Mock()

    with pytest.raises(ValueError, match="unavailable"):
        await chatbot.agent_chat("hello", agent_id="job-agent")
    chatbot._begin_chat_turn.assert_not_called()
    chatbot.job_agent_loop.run.assert_not_awaited()


def test_login_page_and_required_assets_are_public(client):
    assert client.get("/").status_code == 200
    assert client.get("/health").status_code == 200
    assert client.get("/web-assets/app.js").status_code == 200
    assert client.get("/web-assets/styles.css").status_code == 200


@pytest.mark.parametrize("agent_id", ["job-agent", "timeplan", "lokal-booking-drammen"])
def test_api_reports_unavailable_agent_without_running_base_loop(client, monkeypatch, agent_id):
    chatbot = object.__new__(Chatbot)
    chatbot.agent_loop = SimpleNamespace(
        run=AsyncMock(return_value=AgentLoopResult(content="wrong", messages=[], rounds=1))
    )
    chatbot.job_agent_loop = None
    chatbot.project_agent_loops = {}
    chatbot._begin_chat_turn = Mock(return_value=[])
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = Mock()
    monkeypatch.setitem(api.app.dependency_overrides, api.get_chatbot, lambda: chatbot)
    assert login(client).status_code == 200

    response = client.post("/agent/chat", json={"message": "hello", "agent_id": agent_id})

    assert response.status_code == 503
    assert "unavailable" in response.json()["detail"].lower()
    chatbot._begin_chat_turn.assert_not_called()
    chatbot.agent_loop.run.assert_not_awaited()


@pytest.mark.parametrize("action", ["confirmation", "approve"])
@pytest.mark.parametrize("cached", [False, True])
def test_disabled_approvals_preserve_auth_and_do_not_access_cached_or_new_queue(
    client, monkeypatch, action, cached
):
    monkeypatch.setenv("JOB_AGENT_ENABLED", "false")
    monkeypatch.setenv("JOB_APPROVAL_API_KEY", "test-api-key")
    queue = SimpleNamespace(
        approve_with_confirmation=Mock(return_value={}),
        issue_confirmation_token=Mock(return_value="test"),
    )
    monkeypatch.setattr(api.app.state, "job_approval_queue", queue if cached else None, raising=False)
    monkeypatch.setattr(api, "get_job_database_path", Mock(side_effect=AssertionError))
    monkeypatch.setattr(api, "create_job_approval_queue", Mock(side_effect=AssertionError))
    assert login(client).status_code == 200
    body = {"confirmed": True} if action == "confirmation" else {"confirmation_token": "test"}
    path = f"/job-approvals/test-proposal/{action}"

    assert client.post(path, json=body).status_code == 401
    assert client.post(path, json=body, headers={"X-Job-Approval-Key": "wrong"}).status_code == 401
    response = client.post(path, json=body, headers={"X-Job-Approval-Key": "test-api-key"})
    assert response.status_code == 503
    queue.approve_with_confirmation.assert_not_called()
    queue.issue_confirmation_token.assert_not_called()
    api.get_job_database_path.assert_not_called()
    api.create_job_approval_queue.assert_not_called()


def test_enabled_approvals_still_require_key_and_explicit_confirmation(client, monkeypatch):
    monkeypatch.setenv("JOB_AGENT_ENABLED", "true")
    monkeypatch.setenv("JOB_APPROVAL_API_KEY", "test-api-key")
    queue = SimpleNamespace(
        approve_with_confirmation=Mock(return_value={"status": "approved"}),
        issue_confirmation_token=Mock(return_value="test-confirmation"),
    )
    monkeypatch.setattr(api.app.state, "job_approval_queue", queue, raising=False)
    assert login(client).status_code == 200
    headers = {"X-Job-Approval-Key": "test-api-key"}
    confirmation_url = "/job-approvals/test-proposal/confirmation"
    approval_url = "/job-approvals/test-proposal/approve"

    assert client.post(confirmation_url, json={"confirmed": True}).status_code == 401
    assert client.post(
        confirmation_url, json={"confirmed": False}, headers=headers
    ).status_code == 403
    assert client.post(approval_url, json={}, headers=headers).status_code == 403
    queue.issue_confirmation_token.assert_not_called()
    queue.approve_with_confirmation.assert_not_called()

    response = client.post(confirmation_url, json={"confirmed": True}, headers=headers)
    assert response.status_code == 200
    token = response.json()["confirmation_token"]
    response = client.post(approval_url, json={"confirmation_token": token}, headers=headers)
    assert response.status_code == 200
    assert queue.issue_confirmation_token.call_args.kwargs["session_hash"] == (
        queue.approve_with_confirmation.call_args.kwargs["session_hash"]
    )
    assert queue.approve_with_confirmation.call_args.kwargs["confirmation_token"] == token


def excluded_by_dockerignore(path):
    parts = Path(path).parts
    candidates = ["/".join(parts[:index]) for index in range(1, len(parts) + 1)]
    excluded = False
    for line in (ROOT / ".dockerignore").read_text().splitlines():
        pattern = line.strip()
        if not pattern or pattern.startswith("#"):
            continue
        negated = pattern.startswith("!")
        pattern = pattern.lstrip("!").strip("/")
        patterns = [pattern]
        if pattern.startswith("**/"):
            patterns.append(pattern[3:])
        if any(fnmatch.fnmatchcase(candidate, item) for item in patterns for candidate in candidates):
            excluded = not negated
    return excluded


@pytest.mark.parametrize(
    "path",
    [
        "src/__multicom_audit__/private_key",
        "src/__multicom_audit__/key.KEY",
        "src/__multicom_audit__/jobs.Db",
        "src/__multicom_audit__/.ENV",
        "src/__multicom_audit__/work.TMP",
        "src/__multicom_audit__/nested/private_key",
    ],
)
def test_previously_exposed_sensitive_context_paths(path):
    assert excluded_by_dockerignore(path)


@pytest.mark.parametrize("directory", ["src", "src/nested/deeper", "web/nested", "scripts/nested/deeper"])
@pytest.mark.parametrize(
    "name",
    [
        "example.db3", "example.Db3", "example.db3-wal", "example.DB3-shm",
        "example.db3.journal", "example.crt", "example.CrT",
        "example.cer", "example.cEr", "example.der", "example.DeR",
        "RESUME.TXT", "ReSuMe.TxT", "DIPLOM.TXT", "DiPlOm.txt",
        "private_key", "PrIvAtE-KeY", "clientPrivateKey", "iD_eD25519",
    ],
)
def test_additional_sensitive_context_paths(directory, name):
    assert excluded_by_dockerignore(f"{directory}/{name}")


@pytest.mark.parametrize("directory", ["src", "src/nested/deeper", "web/nested", "scripts/nested/deeper"])
@pytest.mark.parametrize(
    "extension",
    [
        "db", "db3", "db3-wal", "db3-shm", "db-wal", "sqlite", "sqlite3",
        "sqlite-wal", "sqlite3-wal",
        "pem", "key", "p12", "pfx", "p8", "ppk", "crt", "cer", "der",
        "tmp", "temp", "bak", "orig", "log", "swp",
        "doc", "docx", "pdf", "odt", "rtf", "jpg", "jpeg", "png", "tif", "tiff",
    ],
)
def test_sensitive_extensions_are_excluded_for_all_ascii_case_variants(directory, extension):
    choices = [(char.lower(), char.upper()) if char.isalpha() else (char,) for char in extension]
    for letters in product(*choices):
        path = f"{directory}/synthetic.{''.join(letters)}"
        assert excluded_by_dockerignore(path), path


@pytest.mark.parametrize("directory", ["src", "src/nested/deeper", "web/nested", "scripts/nested/deeper"])
@pytest.mark.parametrize(
    "name",
    [
        "PRIVATE_KEY", "prefix_private_key", "private-key", "PRIVATEKEY", "clientPrivateKey",
        "ID_RSA", "ID_ED25519",
        ".ENV", ".eNv.production", ".NeTrC", ".NPMRC", ".PyPiRc",
        "PASSWORDS.txt", "passwd.txt", "CREDENTIALS.json", "ACCESS_TOKEN", "API_SECRET",
        ".SSH/id_rsa", ".AWS/config", ".docker/config.json", ".HTPASSWD",
    ],
)
def test_common_credential_names_are_excluded_at_any_depth(directory, name):
    assert excluded_by_dockerignore(f"{directory}/{name}")


@pytest.mark.parametrize(
    "path",
    [
        ".env", "src/nested/.env.production", "backup.db", "src/private/jobs.sqlite3",
        "private/resume.docx", "private/resume.pdf", "private/resume.txt", "Diplomer/diploma.png",
        ".ssh/id_ed25519", "src/secrets/api.key", ".venv/bin/python", ".git/config",
        "src/tmp/notes.txt", "src/file.py.swp", ".npmrc", "private/access_token.json",
        "private/unclassified.txt",
    ],
)
def test_sensitive_files_are_excluded_from_docker_build_context(path):
    assert excluded_by_dockerignore(path)


@pytest.mark.parametrize(
    "path",
    ["Dockerfile", "requirements.txt", "src/api.py", "src/services/job_database.py",
     "web/app.js", "scripts/start_daily_job_agent.ps1"],
)
def test_required_application_files_remain_in_build_context(path):
    assert not excluded_by_dockerignore(path)


def test_node_modules_are_excluded_without_excluding_required_web_or_security_rules():
    excluded_paths = [
        "node_modules/example/package.json",
        "web/node_modules/example/package.json",
        "web/assets/node_modules/example/package.json",
        "src/nested/node_modules/example/package.json",
        "scripts/tools/node_modules/example/package.json",
        "src/secrets/api.key",
        "src/credentials/access_token.txt",
        "data/synthetic.db",
        "private/resume.pdf",
        "private/diploma.docx",
    ]
    included_paths = [
        "web/app.js",
        "web/index.html",
        "web/styles.css",
        "src/api.py",
    ]

    for path in excluded_paths:
        assert excluded_by_dockerignore(path), path
    for path in included_paths:
        assert not excluded_by_dockerignore(path), path


@pytest.mark.parametrize(
    ("directory", "extensions"),
    [
        ("src", {".py"}),
        ("web", {".html", ".css", ".js"}),
        ("scripts", {".py", ".ps1"}),
    ],
)
def test_existing_application_files_remain_in_build_context(directory, extensions):
    files = [
        path for path in (ROOT / directory).rglob("*")
        if path.is_file() and path.suffix in extensions
    ]
    assert files
    for path in files:
        relative = path.relative_to(ROOT).as_posix()
        assert not excluded_by_dockerignore(relative), relative
