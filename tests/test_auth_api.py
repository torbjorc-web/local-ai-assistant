import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from src.api import app
from src import auth


def auth_client(*, base_url="http://testserver"):
    return TestClient(app, base_url=base_url, headers={"Origin": base_url})


@pytest.fixture
def auth_setup(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTH_TRUSTED_ORIGINS", "http://testserver,https://testserver")
    monkeypatch.setattr(auth, "_login_failures", [], raising=False)
    monkeypatch.setattr(auth, "_login_blocked_until", 0.0, raising=False)
    salt = bytes.fromhex("0123456789abcdef0123456789abcdef")
    digest = hashlib.scrypt(
        b"test-password", salt=salt, n=16384, r=8, p=1, dklen=32
    )
    monkeypatch.setenv("AUTH_USERNAME", "test-user")
    monkeypatch.setenv(
        "AUTH_PASSWORD_HASH",
        f"scrypt:16384:8:1:{salt.hex()}:{digest.hex()}",
    )
    db_path = tmp_path / "jobs.db"
    monkeypatch.setenv("JOB_AGENT_DB_PATH", str(db_path))
    return db_path


@pytest.fixture
def auth_database(auth_setup):
    db_path = auth_setup
    with sqlite3.connect(db_path) as connection:
        connection.execute("CREATE TABLE jobs (JobID INTEGER PRIMARY KEY)")
        connection.execute("INSERT INTO jobs (JobID) VALUES (42)")
    return db_path


def test_login_creates_server_session(auth_setup, caplog):
    with auth_client(base_url="https://testserver") as client:
        response = client.post(
            "/auth/login",
            json={"username": "test-user", "password": "test-password"},
        )
        assert response.status_code == 200
        cookie = response.headers["set-cookie"]
        assert "httponly" in cookie.lower()
        assert "samesite=strict" in cookie.lower()
        assert "secure" in cookie.lower()
        session_id = client.cookies.get("session")
        assert session_id
        assert client.get("/auth/session").json() == {"username": "test-user"}
        assert "test-password" not in caplog.text
        assert session_id not in caplog.text


def test_login_rejects_invalid_credentials(auth_setup):
    with auth_client() as client:
        for username, password in [
            ("test-user", "wrong-password"),
            ("unknown-user", "test-password"),
        ]:
            response = client.post(
                "/auth/login",
                json={"username": username, "password": password},
            )
            assert response.status_code == 401
            assert "session" not in client.cookies
        assert client.get("/auth/session").status_code == 401


def test_logout_revokes_existing_session(auth_setup):
    with auth_client() as client:
        response = client.post(
            "/auth/login",
            json={"username": "test-user", "password": "test-password"},
        )
        assert response.status_code == 200
        session_id = client.cookies.get("session")
        assert session_id
        assert client.post("/auth/logout").status_code == 204
        assert client.get("/auth/session").status_code == 401

    with auth_client() as replay_client:
        replay_client.cookies.set("session", session_id)
        assert replay_client.get("/auth/session").status_code == 401


def test_expired_session_is_rejected(auth_setup, monkeypatch):
    with auth_client() as client:
        response = client.post(
            "/auth/login",
            json={"username": "test-user", "password": "test-password"},
        )
        assert response.status_code == 200
        from src import auth

        now = auth._now()
        monkeypatch.setattr(auth, "_now", lambda: now + 3601)
        assert client.get("/auth/session").status_code == 401


def test_authentication_does_not_change_jobs_database(auth_database, monkeypatch):
    original_connect = sqlite3.connect

    def isolated_connect(database, *args, **kwargs):
        assert str(database) == str(auth_database)
        return original_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", isolated_connect)
    with auth_client() as client:
        assert client.post(
            "/auth/login",
            json={"username": "test-user", "password": "wrong-password"},
        ).status_code == 401
        assert client.post(
            "/auth/login",
            json={"username": "test-user", "password": "test-password"},
        ).status_code == 200
        assert client.get("/auth/session").status_code == 200
        assert client.post("/auth/logout").status_code == 204

    with sqlite3.connect(auth_database) as connection:
        assert connection.execute("SELECT JobID FROM jobs").fetchall() == [(42,)]


@pytest.fixture
def login_clock(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(auth, "_now", lambda: clock[0])
    return clock


def test_login_rate_limit_blocks_and_expires(auth_database, login_clock, monkeypatch):
    original_connect = sqlite3.connect

    def isolated_connect(database, *args, **kwargs):
        assert str(database) == str(auth_database)
        return original_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", isolated_connect)
    with auth_client() as client:
        errors = []
        for username in ["test-user", "unknown-user", "test-user", "test-user", "test-user"]:
            response = client.post(
                "/auth/login",
                json={"username": username, "password": "wrong-password"},
            )
            assert response.status_code == 401
            errors.append(response.json())
        assert all(error == errors[0] for error in errors)
        assert "session" not in client.cookies

        for password in ["wrong-password", "test-password"]:
            response = client.post(
                "/auth/login",
                headers={"X-Forwarded-For": "203.0.113.99"},
                json={"username": "test-user", "password": password},
            )
            assert response.status_code == 429
            assert response.headers["retry-after"] == "900"
            assert "set-cookie" not in response.headers
        assert client.get("/auth/session").status_code == 401

        login_clock[0] += 899
        response = client.post(
            "/auth/login",
            json={"username": "test-user", "password": "test-password"},
        )
        assert response.status_code == 429
        assert response.headers["retry-after"] == "1"

        login_clock[0] += 1
        response = client.post(
            "/auth/login",
            json={"username": "test-user", "password": "test-password"},
        )
        assert response.status_code == 200
        assert client.get("/auth/session").status_code == 200

    with sqlite3.connect(auth_database) as connection:
        assert connection.execute("SELECT JobID FROM jobs").fetchall() == [(42,)]


def test_login_rate_limit_success_resets_failures(auth_setup, login_clock):
    with auth_client() as client:
        for _ in range(4):
            assert client.post(
                "/auth/login",
                json={"username": "test-user", "password": "wrong-password"},
            ).status_code == 401
        assert client.post(
            "/auth/login",
            json={"username": "test-user", "password": "test-password"},
        ).status_code == 200
        for _ in range(5):
            assert client.post(
                "/auth/login",
                json={"username": "test-user", "password": "wrong-password"},
            ).status_code == 401
        assert client.post(
            "/auth/login",
            json={"username": "test-user", "password": "test-password"},
        ).status_code == 429


def test_login_rate_limit_discards_old_failures(auth_setup, login_clock):
    with auth_client() as client:
        for _ in range(4):
            assert client.post(
                "/auth/login",
                json={"username": "test-user", "password": "wrong-password"},
            ).status_code == 401
        login_clock[0] += 900
        for _ in range(5):
            assert client.post(
                "/auth/login",
                json={"username": "test-user", "password": "wrong-password"},
            ).status_code == 401
        assert client.post(
            "/auth/login",
            json={"username": "test-user", "password": "test-password"},
        ).status_code == 429


def test_login_rate_limit_serializes_concurrent_attempts(auth_setup, login_clock):
    def attempt(_):
        with auth_client() as client:
            return client.post(
                "/auth/login",
                json={"username": "test-user", "password": "wrong-password"},
            ).status_code

    with ThreadPoolExecutor(max_workers=10) as executor:
        statuses = list(executor.map(attempt, range(10)))

    assert statuses.count(401) == 5
    assert statuses.count(429) == 5
