from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from src.agent_loop import (
    AgentLoopResult,
    AgentModelError,
    AgentPermissionError,
    AgentToolError,
    AgentToolExecution,
)
from src.api import app, get_chatbot
from src.chatbot import AgentUnavailableError, Chatbot


@pytest.fixture
def client(authenticated_session):
    return TestClient(
        app,
        cookies={"session": authenticated_session},
        headers={"Origin": "http://testserver"},
    )


@pytest.fixture
def unauthenticated_client(monkeypatch):
    monkeypatch.setenv("AUTH_TRUSTED_ORIGINS", "http://testserver")
    return TestClient(app, headers={"Origin": "http://testserver"})


def test_agent_chat_route_returns_agent_result(client, monkeypatch):
    chatbot = SimpleNamespace(
        agent_chat=AsyncMock(
            return_value=AgentLoopResult(
                content="Tittelen er Example Domain.",
                messages=[],
                tool_executions=[
                    AgentToolExecution(
                        name="ego_read_page",
                        arguments={"url": "https://example.com"},
                        result={"snapshot": "private page state"},
                    )
                ],
                rounds=2,
            )
        )
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        get_chatbot,
        lambda: chatbot,
    )

    response = client.post(
        "/agent/chat",
        json={"message": "Les example.com"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "content": "Tittelen er Example Domain.",
        "rounds": 2,
        "tools": [
            {
                "name": "ego_read_page",
                "arguments": {
                    "url": "https://example.com",
                },
            }
        ],
    }
    chatbot.agent_chat.assert_awaited_once_with("Les example.com")


def test_agent_chat_route_passes_agent_id(client, monkeypatch):
    chatbot = SimpleNamespace(
        agent_chat=AsyncMock(
            return_value=AgentLoopResult(
                content="Timeplan-agenten svarer.",
                messages=[],
                rounds=1,
            )
        )
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        get_chatbot,
        lambda: chatbot,
    )

    response = client.post(
        "/agent/chat",
        json={
            "message": "Hva bør vi jobbe med?",
            "agent_id": "timeplan",
        },
    )

    assert response.status_code == 200
    chatbot.agent_chat.assert_awaited_once_with(
        "Hva bør vi jobbe med?",
        agent_id="timeplan",
    )


def test_agent_chat_accepts_job_agent_json_body(client, monkeypatch):
    chatbot = SimpleNamespace(
        agent_chat=AsyncMock(
            return_value=AgentLoopResult(
                content="Fant annonsen.",
                messages=[],
                rounds=1,
            )
        )
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        get_chatbot,
        lambda: chatbot,
    )
    message = (
        "Finn Fullstackutvikler hos Oslo universitetssykehus "
        "og sjekk om den allerede finnes i jobbdatabasen"
    )

    response = client.post(
        "/agent/chat",
        json={"message": message, "agent_id": "job-agent"},
    )

    assert response.status_code == 200
    chatbot.agent_chat.assert_awaited_once_with(message, agent_id="job-agent")


def test_agent_chat_route_passes_oda_agent_id_when_explicitly_enabled(
    client, monkeypatch,
):
    monkeypatch.setenv("ODA_ENABLED", "true")
    chatbot = SimpleNamespace(
        agent_chat=AsyncMock(
            return_value=AgentLoopResult(content="Oda response", messages=[], rounds=1)
        )
    )
    monkeypatch.setitem(app.dependency_overrides, get_chatbot, lambda: chatbot)

    response = client.post(
        "/agent/chat",
        json={"message": "Finn melk hos Oda", "agent_id": "oda"},
    )

    assert response.status_code == 200
    chatbot.agent_chat.assert_awaited_once_with("Finn melk hos Oda", agent_id="oda")


def test_authenticated_oda_request_is_rejected_before_runtime(client, monkeypatch):
    monkeypatch.setenv("ODA_ENABLED", "false")
    chatbot = object.__new__(Chatbot)
    chatbot._begin_chat_turn = Mock(return_value=[])
    chatbot.oda_request_interpreter = SimpleNamespace(
        interpret=AsyncMock(return_value={
            "original_text": "Finn melk",
            "intent": "product_search",
            "items": [{"text": "melk", "constraints": []}],
        })
    )
    chatbot.oda_runtime_factory = Mock(
        side_effect=AgentUnavailableError("Oda is unavailable.")
    )
    monkeypatch.setitem(app.dependency_overrides, get_chatbot, lambda: chatbot)

    response = client.post(
        "/agent/chat",
        json={"message": "Finn melk", "agent_id": "oda"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Oda is unavailable."
    chatbot._begin_chat_turn.assert_not_called()
    chatbot.oda_request_interpreter.interpret.assert_not_awaited()
    chatbot.oda_runtime_factory.assert_not_called()


def test_ordinary_chat_route_works_when_oda_is_disabled(client, monkeypatch):
    monkeypatch.setenv("ODA_ENABLED", "false")
    chatbot = SimpleNamespace(
        chat=Mock(return_value="Hei"),
        set_web_enabled=Mock(),
        last_document_sources=[],
        last_web_sources=[],
        conversation_id="test-conversation",
    )
    monkeypatch.setitem(app.dependency_overrides, get_chatbot, lambda: chatbot)

    response = client.post("/chat", json={"message": "Hei"})

    assert response.status_code == 200
    assert response.json()["response"] == "Hei"
    chatbot.chat.assert_called_once_with("Hei")


def test_agent_chat_route_rejects_empty_message(client, monkeypatch):
    agent_chat = AsyncMock()
    chatbot = SimpleNamespace(agent_chat=agent_chat)
    monkeypatch.setitem(
        app.dependency_overrides,
        get_chatbot,
        lambda: chatbot,
    )

    response = client.post(
        "/agent/chat",
        json={"message": ""},
    )

    assert response.status_code == 422
    agent_chat.assert_not_awaited()


def test_job_approval_api_requires_explicit_approval(
    tmp_path, monkeypatch
):
    import sqlite3

    from fastapi.testclient import TestClient

    from src import auth
    from src.api import app
    from src.job_approval import JobApprovalQueue

    monkeypatch.setenv("AUTH_TRUSTED_ORIGINS", "http://testserver")
    db_path = tmp_path / "jobs.db"
    queue_path = tmp_path / "approvals.db"

    with sqlite3.connect(db_path) as con:
        con.execute("""
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                JobURL TEXT UNIQUE,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes'
            )
        """)

    queue = JobApprovalQueue(
        db_path=db_path,
        queue_path=queue_path,
    )

    first = queue.propose({
        "position": "Systemforvalter",
        "company_name": "Lindum",
        "location": "Drammen",
        "job_url": "https://example.test/lindum",
    })

    second = queue.propose({
        "position": "Prosjektmedarbeider",
        "company_name": "Oslo kommune",
        "location": "Oslo",
        "job_url": "https://example.test/oslo",
    })

    first_id = first["proposal_id"]
    second_id = second["proposal_id"]

    session_token = "fake-approval-session"
    monkeypatch.setattr(
        auth,
        "_sessions",
        {
            auth._session_key(session_token): (
                "approver",
                auth._now() + 3600,
            ),
        },
    )
    monkeypatch.setenv("JOB_APPROVAL_API_KEY", "test-api-key")

    # Foreslåtte stillinger skal ikke være registrert.
    with sqlite3.connect(db_path) as con:
        assert con.execute(
            "SELECT COUNT(*) FROM jobs"
        ).fetchone()[0] == 0

    # Fremtidig API skal bruke testens isolerte kø.
    app.state.job_approval_queue = queue

    try:
        with TestClient(app, headers={"Origin": "http://testserver"}) as client:
            headers = {
                "X-Job-Approval-Key": "test-api-key",
            }

            # Ingen godkjenning: registrering skal avvises.
            response = client.post(
                f"/job-approvals/{first_id}/approve"
            )

            assert response.status_code in (401, 403)

            # Ingen databaseendring.
            with sqlite3.connect(db_path) as con:
                assert con.execute(
                    "SELECT COUNT(*) FROM jobs"
                ).fetchone()[0] == 0

            client.cookies.set("session", session_token)

            # Et modellpåstått samtykke gir ikke godkjenning.
            response = client.post(
                f"/job-approvals/{first_id}/approve",
                headers=headers,
                json={"approved": True},
            )
            assert response.status_code == 403

            confirmation = client.post(
                f"/job-approvals/{first_id}/confirmation",
                headers=headers,
                json={"confirmed": True},
            )
            assert confirmation.status_code == 200
            confirmation_token = confirmation.json()[
                "confirmation_token"
            ]

            # Bare det eksplisitt bekreftede forslaget registreres.
            response = client.post(
                f"/job-approvals/{first_id}/approve",
                headers=headers,
                json={
                    "confirmation_token": confirmation_token,
                },
            )
            assert response.status_code == 200

            result = response.json()

            assert result["status"] == "approved"
            assert isinstance(result["job_id"], int)

            # Bare Lindum skal registreres.
            with sqlite3.connect(db_path) as con:
                rows = con.execute("""
                    SELECT JobID, Position, Location
                    FROM jobs
                """).fetchall()

            assert rows == [
                (
                    result["job_id"],
                    "Systemforvalter",
                    "Drammen",
                )
            ]

            # Oslo kommune venter fortsatt.
            pending = queue.get_proposal(second_id)

            assert pending["status"] == "pending"

            # Samme godkjenning kan ikke brukes igjen.
            response = client.post(
                f"/job-approvals/{first_id}/approve",
                headers=headers,
                json={
                    "confirmation_token": confirmation_token,
                },
            )

            assert response.status_code in (403, 409)

    finally:
        del app.state.job_approval_queue


def test_job_approval_rejects_unauthenticated_request(
    client,
    tmp_path,
    monkeypatch,
):
    import sqlite3

    from src.job_approval import JobApprovalQueue

    db_path = tmp_path / "jobs.db"
    queue_path = tmp_path / "approvals.db"

    with sqlite3.connect(db_path) as con:
        con.execute("""
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                JobURL TEXT UNIQUE,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes'
            )
        """)

    queue = JobApprovalQueue(
        db_path=db_path,
        queue_path=queue_path,
    )

    proposal = queue.propose({
        "position": "Systemforvalter",
        "company_name": "Lindum",
        "location": "Drammen",
        "job_url": "https://example.test/lindum",
    })

    proposal_id = proposal["proposal_id"]
    monkeypatch.setattr(app.state, "job_approval_queue", queue, raising=False)

    url = f"/job-approvals/{proposal_id}/approve"
    monkeypatch.delenv("JOB_APPROVAL_API_KEY", raising=False)
    assert client.post(url, headers={"X-Job-Approval-Key": "test-key"}).status_code == 401
    monkeypatch.setenv("JOB_APPROVAL_API_KEY", "")
    assert client.post(url, headers={"X-Job-Approval-Key": "test-key"}).status_code == 401
    monkeypatch.setenv("JOB_APPROVAL_API_KEY", "test-key")
    assert client.post(url).status_code == 401
    assert client.post(url, headers={"X-Job-Approval-Key": "wrong-key"}).status_code == 401

    # Stillingen må ikke være registrert.
    with sqlite3.connect(db_path) as con:
        count = con.execute(
            "SELECT COUNT(*) FROM jobs"
        ).fetchone()[0]

    assert count == 0

    # Forslaget må fortsatt vente.
    pending = queue.get_proposal(proposal_id)

    assert pending["status"] == "pending"


def test_job_approval_accepts_authenticated_request(
    client,
    tmp_path,
    monkeypatch,
):
    import sqlite3

    from src import auth
    from src.api import app
    from src.job_approval import JobApprovalQueue

    db_path = tmp_path / "jobs.db"
    queue_path = tmp_path / "approvals.db"

    with sqlite3.connect(db_path) as con:
        con.execute("""
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                JobURL TEXT UNIQUE,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes'
            )
        """)

    queue = JobApprovalQueue(
        db_path=db_path,
        queue_path=queue_path,
    )

    first = queue.propose({
        "position": "Systemforvalter",
        "company_name": "Lindum",
        "location": "Drammen",
        "job_url": "https://example.test/lindum",
    })

    second = queue.propose({
        "position": "Prosjektmedarbeider",
        "company_name": "Oslo kommune",
        "location": "Oslo",
        "job_url": "https://example.test/oslo",
    })

    first_id = first["proposal_id"]
    second_id = second["proposal_id"]

    # Foreslått autentiseringskontrakt.
    monkeypatch.setenv(
        "JOB_APPROVAL_API_KEY",
        "test-secret-key",
    )
    session_token = "fake-approval-session"
    monkeypatch.setattr(
        auth,
        "_sessions",
        {
            auth._session_key(session_token): (
                "approver",
                auth._now() + 3600,
            ),
        },
    )
    client.cookies.set("session", session_token)

    app.state.job_approval_queue = queue

    try:
        headers = {
            "X-Job-Approval-Key": "test-secret-key",
        }
        confirmation = client.post(
            f"/job-approvals/{first_id}/confirmation",
            headers=headers,
            json={"confirmed": True},
        )
        assert confirmation.status_code == 200
        confirmation_token = confirmation.json()[
            "confirmation_token"
        ]

        # Godkjenn ett bestemt forslag etter eksplisitt bekreftelse.
        response = client.post(
            f"/job-approvals/{first_id}/approve",
            headers=headers,
            json={
                "confirmation_token": confirmation_token,
            },
        )

        assert response.status_code == 200

        result = response.json()

        assert result["proposal_id"] == first_id
        assert result["status"] == "approved"

        job_id = result["job_id"]

        assert isinstance(job_id, int)

        # Bare godkjent stilling skal registreres.
        with sqlite3.connect(db_path) as con:
            rows = con.execute("""
                SELECT JobID, Position, Location
                FROM jobs
            """).fetchall()

        assert rows == [
            (
                job_id,
                "Systemforvalter",
                "Drammen",
            )
        ]

        # Det andre forslaget skal fortsatt vente.
        pending = queue.get_proposal(second_id)

        assert pending["status"] == "pending"

        # Samme godkjenning skal ikke kunne brukes igjen.
        repeated = client.post(
            f"/job-approvals/{first_id}/approve",
            headers=headers,
            json={
                "confirmation_token": confirmation_token,
            },
        )

        assert repeated.status_code in (403, 409)

        # Ingen ekstra registrering.
        with sqlite3.connect(db_path) as con:
            count = con.execute(
                "SELECT COUNT(*) FROM jobs"
            ).fetchone()[0]

        assert count == 1

    finally:
        if hasattr(app.state, "job_approval_queue"):
            del app.state.job_approval_queue


def test_agent_chat_route_maps_model_error_to_503(client, monkeypatch):
    agent_chat = AsyncMock(side_effect=AgentModelError("private Ollama error"))
    chatbot = SimpleNamespace(agent_chat=agent_chat)
    monkeypatch.setitem(
        app.dependency_overrides,
        get_chatbot,
        lambda: chatbot,
    )

    response = client.post(
        "/agent/chat",
        json={"message": "Les example.com"},
    )

    assert response.status_code == 503
    assert "private Ollama error" not in response.text


def test_agent_chat_route_maps_tool_error_to_502(client, monkeypatch):
    agent_chat = AsyncMock(side_effect=AgentToolError("private browser error"))
    chatbot = SimpleNamespace(agent_chat=agent_chat)
    monkeypatch.setitem(
        app.dependency_overrides,
        get_chatbot,
        lambda: chatbot,
    )

    response = client.post(
        "/agent/chat",
        json={"message": "Les example.com"},
    )

    assert response.status_code == 502
    assert "private browser error" not in response.text


def test_agent_chat_route_maps_permission_error_to_403(client, monkeypatch):
    agent_chat = AsyncMock(
        side_effect=AgentPermissionError("private permission details")
    )
    chatbot = SimpleNamespace(agent_chat=agent_chat)
    monkeypatch.setitem(
        app.dependency_overrides,
        get_chatbot,
        lambda: chatbot,
    )

    response = client.post(
        "/agent/chat",
        json={"message": "Les example.com"},
    )

    assert response.status_code == 403
    assert "private permission details" not in response.text


def test_agent_chat_route_rejects_unknown_agent_id(client, monkeypatch):
    agent_chat = AsyncMock()

    chatbot = SimpleNamespace(agent_chat=agent_chat)

    monkeypatch.setitem(
        app.dependency_overrides,
        get_chatbot,
        lambda: chatbot,
    )

    response = client.post(
        "/agent/chat",
        json={
            "message": "Hva bør vi jobbe med?",
            "agent_id": "ukjent-agent",
        },
    )

    assert response.status_code == 422
    agent_chat.assert_not_awaited()


def test_job_approval_requires_explicit_confirmation(
    client,
    tmp_path,
    monkeypatch,
):
    import sqlite3

    from src import auth
    from src.api import app
    from src.job_approval import JobApprovalQueue

    db_path = tmp_path / "jobs.db"
    queue_path = tmp_path / "approvals.db"

    with sqlite3.connect(db_path) as con:
        con.execute("""
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                JobURL TEXT UNIQUE,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes'
            )
        """)

    queue = JobApprovalQueue(
        db_path=db_path,
        queue_path=queue_path,
    )

    proposal = queue.propose({
        "position": "Systemforvalter",
        "company_name": "Lindum",
        "location": "Drammen",
        "job_url": "https://example.test/lindum",
    })

    proposal_id = proposal["proposal_id"]

    monkeypatch.setattr(
        app.state,
        "job_approval_queue",
        queue,
        raising=False,
    )

    monkeypatch.setenv(
        "JOB_APPROVAL_API_KEY",
        "test-api-key",
    )
    session_token = "fake-approval-session"
    monkeypatch.setattr(
        auth,
        "_sessions",
        {
            auth._session_key(session_token): (
                "approver",
                auth._now() + 3600,
            ),
        },
    )
    client.cookies.set("session", session_token)

    # Gyldig API-nøkkel, men ingen eksplisitt bekreftelse.
    response = client.post(
        f"/job-approvals/{proposal_id}/approve",
        headers={
            "X-Job-Approval-Key": "test-api-key",
        },
        json={
            "confirmed": False,
        },
    )

    assert response.status_code == 403
    assert client.post(
        f"/job-approvals/{proposal_id}/approve",
        headers={"X-Job-Approval-Key": "test-api-key"},
        json={"confirmed": True},
    ).status_code == 403

    # Ingen stilling skal være registrert.
    with sqlite3.connect(db_path) as con:
        count = con.execute(
            "SELECT COUNT(*) FROM jobs"
        ).fetchone()[0]

    assert count == 0

    # Forslaget skal fortsatt vente.
    pending = queue.get_proposal(proposal_id)

    assert pending["status"] == "pending"
    assert pending["job_id"] is None


def test_job_approval_confirmation_is_single_use(
    client,
    tmp_path,
    monkeypatch,
):
    import sqlite3

    from src import auth
    from src.api import app
    from src.job_approval import JobApprovalQueue

    db_path = tmp_path / "jobs.db"
    queue_path = tmp_path / "approvals.db"

    with sqlite3.connect(db_path) as con:
        con.execute("""
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                JobURL TEXT UNIQUE,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes'
            )
        """)

    queue = JobApprovalQueue(
        db_path=db_path,
        queue_path=queue_path,
    )

    first = queue.propose({
        "position": "Systemforvalter",
        "company_name": "Lindum",
        "location": "Drammen",
        "job_url": "https://example.test/lindum",
    })

    second = queue.propose({
        "position": "Prosjektmedarbeider",
        "company_name": "Oslo kommune",
        "location": "Oslo",
        "job_url": "https://example.test/oslo",
    })

    first_id = first["proposal_id"]
    second_id = second["proposal_id"]

    monkeypatch.setattr(
        app.state,
        "job_approval_queue",
        queue,
        raising=False,
    )

    monkeypatch.setenv(
        "JOB_APPROVAL_API_KEY",
        "test-api-key",
    )
    session_token = "fake-approval-session"
    monkeypatch.setattr(
        auth,
        "_sessions",
        {
            auth._session_key(session_token): (
                "approver",
                auth._now() + 3600,
            ),
        },
    )
    client.cookies.set("session", session_token)

    headers = {
        "X-Job-Approval-Key": "test-api-key",
    }

    # En engangsbekreftelse utstedes for første forslag.
    confirmation = client.post(
        f"/job-approvals/{first_id}/confirmation",
        headers=headers,
        json={"confirmed": True},
    )

    assert confirmation.status_code == 200

    confirmation_token = confirmation.json()[
        "confirmation_token"
    ]

    # Bekreftelsen skal ikke kunne brukes på et annet forslag.
    wrong_proposal = client.post(
        f"/job-approvals/{second_id}/approve",
        headers=headers,
        json={
            "confirmation_token": confirmation_token,
        },
    )

    assert wrong_proposal.status_code == 403

    # Første forslag skal kunne godkjennes.
    approved = client.post(
        f"/job-approvals/{first_id}/approve",
        headers=headers,
        json={
            "confirmation_token": confirmation_token,
        },
    )

    assert approved.status_code == 200

    job_id = approved.json()["job_id"]
    assert isinstance(job_id, int)

    # Samme bekreftelse kan ikke brukes igjen.
    repeated = client.post(
        f"/job-approvals/{first_id}/approve",
        headers=headers,
        json={
            "confirmation_token": confirmation_token,
        },
    )

    assert repeated.status_code in (403, 409)

    # Bare én stilling skal være registrert.
    with sqlite3.connect(db_path) as con:
        rows = con.execute(
            "SELECT JobID, Position FROM jobs"
        ).fetchall()

    assert rows == [
        (job_id, "Systemforvalter")
    ]

    # Det andre forslaget skal fortsatt vente.
    pending = queue.get_proposal(second_id)

    assert pending["status"] == "pending"
    assert pending["job_id"] is None


@pytest.mark.parametrize(
    "session_cookie",
    [None, "invalid-session-token"],
)
def test_job_confirmation_requires_authenticated_session(
    unauthenticated_client,
    tmp_path,
    monkeypatch,
    session_cookie,
):
    import sqlite3

    from src.api import app
    from src.job_approval import JobApprovalQueue

    db_path = tmp_path / "jobs.db"
    queue_path = tmp_path / "approvals.db"

    with sqlite3.connect(db_path) as con:
        con.execute("""
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                JobURL TEXT UNIQUE,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes'
            )
        """)

    queue = JobApprovalQueue(
        db_path=db_path,
        queue_path=queue_path,
    )

    proposal = queue.propose({
        "position": "Systemforvalter",
        "company_name": "Lindum",
        "location": "Drammen",
        "job_url": "https://example.test/lindum",
    })

    proposal_id = proposal["proposal_id"]

    monkeypatch.setattr(
        app.state,
        "job_approval_queue",
        queue,
        raising=False,
    )

    monkeypatch.setenv(
        "JOB_APPROVAL_API_KEY",
        "test-api-key",
    )

    unauthenticated_client.cookies.clear()
    if session_cookie is not None:
        unauthenticated_client.cookies.set("session", session_cookie)

    # Gyldig API-nøkkel, men ingen brukerøkt.
    response = unauthenticated_client.post(
        f"/job-approvals/{proposal_id}/confirmation",
        headers={
            "X-Job-Approval-Key": "test-api-key",
        },
        json={
            "confirmed": True,
        },
    )

    # En API-nøkkel alene skal ikke være tilstrekkelig.
    assert response.status_code == 401

    # Ingen stilling skal registreres.
    with sqlite3.connect(db_path) as con:
        count = con.execute(
            "SELECT COUNT(*) FROM jobs"
        ).fetchone()[0]

    assert count == 0

    # Forslaget skal fortsatt vente.
    pending = queue.get_proposal(proposal_id)

    assert pending["status"] == "pending"
    assert pending["job_id"] is None


def test_job_approval_confirmation_is_session_and_proposal_bound_single_use(
    client,
    tmp_path,
    monkeypatch,
):
    import hashlib
    import sqlite3

    import pytest

    from src import auth, job_approval
    from src.api import app
    from src.job_approval import (
        InvalidJobApprovalConfirmation,
        JobApprovalQueue,
    )

    db_path = tmp_path / "jobs.db"
    queue_path = tmp_path / "approvals.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                JobURL TEXT UNIQUE,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes'
            )
        """)

    queue = JobApprovalQueue(
        db_path=db_path,
        queue_path=queue_path,
    )
    first = queue.propose({
        "position": "Systemforvalter",
        "company_name": "Lindum",
        "location": "Drammen",
        "job_url": "https://example.test/lindum",
    })
    second = queue.propose({
        "position": "Prosjektmedarbeider",
        "company_name": "Oslo kommune",
        "location": "Oslo",
        "job_url": "https://example.test/oslo",
    })
    first_id = first["proposal_id"]
    second_id = second["proposal_id"]

    approver_session = "fake-approver-session"
    other_session = "fake-other-user-session"
    session_expiry = auth._now() + 3600
    monkeypatch.setattr(
        auth,
        "_sessions",
        {
            auth._session_key(approver_session): (
                "approver",
                session_expiry,
            ),
            auth._session_key(other_session): (
                "other-user",
                session_expiry,
            ),
        },
    )
    monkeypatch.setattr(
        app.state,
        "job_approval_queue",
        queue,
        raising=False,
    )
    monkeypatch.setenv(
        "JOB_APPROVAL_API_KEY",
        "test-api-key",
    )

    headers = {
        "X-Job-Approval-Key": "test-api-key",
    }
    client.cookies.set("session", approver_session)

    model_claim = client.post(
        f"/job-approvals/{first_id}/approve",
        headers=headers,
        json={"approved": True},
    )
    assert model_claim.status_code == 403

    invalid_token = client.post(
        f"/job-approvals/{first_id}/approve",
        headers=headers,
        json={"confirmation_token": "invalid-token"},
    )
    assert invalid_token.status_code in (403, 409)

    declined_confirmation = client.post(
        f"/job-approvals/{first_id}/confirmation",
        headers=headers,
        json={"confirmed": False},
    )
    assert declined_confirmation.status_code == 403

    with sqlite3.connect(db_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM jobs"
        ).fetchone()[0] == 0
    with sqlite3.connect(queue_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM confirmations"
        ).fetchone()[0] == 0

    confirmation = client.post(
        f"/job-approvals/{first_id}/confirmation",
        headers=headers,
        json={"confirmed": True},
    )
    assert confirmation.status_code == 200
    confirmation_data = confirmation.json()
    confirmation_token = confirmation_data["confirmation_token"]
    assert confirmation_token
    assert 0 < confirmation_data["expires_in"] <= (
        job_approval.CONFIRMATION_TOKEN_TTL_SECONDS
    )
    with sqlite3.connect(queue_path) as connection:
        stored_token_hash = connection.execute(
            "SELECT token_hash FROM confirmations"
        ).fetchone()[0]
    assert stored_token_hash == hashlib.sha256(
        confirmation_token.encode("utf-8")
    ).hexdigest()

    with sqlite3.connect(db_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM jobs"
        ).fetchone()[0] == 0

    with pytest.raises(InvalidJobApprovalConfirmation):
        queue.approve_with_confirmation(
            proposal_id=first_id,
            confirmation_token=confirmation_token,
            session_hash=auth._session_key(approver_session),
            action="different_action",
        )

    wrong_proposal = client.post(
        f"/job-approvals/{second_id}/approve",
        headers=headers,
        json={"confirmation_token": confirmation_token},
    )
    assert wrong_proposal.status_code in (403, 409)

    client.cookies.set("session", other_session)
    wrong_session = client.post(
        f"/job-approvals/{first_id}/approve",
        headers=headers,
        json={"confirmation_token": confirmation_token},
    )
    assert wrong_session.status_code in (403, 409)

    client.cookies.set("session", approver_session)
    approved = client.post(
        f"/job-approvals/{first_id}/approve",
        headers=headers,
        json={"confirmation_token": confirmation_token},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"

    replay = client.post(
        f"/job-approvals/{first_id}/approve",
        headers=headers,
        json={"confirmation_token": confirmation_token},
    )
    assert replay.status_code in (403, 409)

    with sqlite3.connect(db_path) as connection:
        rows = connection.execute(
            "SELECT Position, CompanyName FROM jobs"
        ).fetchall()
    assert rows == [("Systemforvalter", "Lindum")]

    monkeypatch.setattr(
        job_approval,
        "CONFIRMATION_TOKEN_TTL_SECONDS",
        -1,
    )
    expired_confirmation = client.post(
        f"/job-approvals/{second_id}/confirmation",
        headers=headers,
        json={"confirmed": True},
    )
    assert expired_confirmation.status_code == 200

    expired_approval = client.post(
        f"/job-approvals/{second_id}/approve",
        headers=headers,
        json={
            "confirmation_token": expired_confirmation.json()[
                "confirmation_token"
            ],
        },
    )
    assert expired_approval.status_code == 403

    with sqlite3.connect(db_path) as connection:
        rows = connection.execute(
            "SELECT Position, CompanyName FROM jobs"
        ).fetchall()
    assert rows == [("Systemforvalter", "Lindum")]
    assert queue.get_proposal(second_id)["status"] == "pending"


def test_job_approval_confirmation_is_single_use_under_concurrent_requests(
    client,
    tmp_path,
    monkeypatch,
):
    import sqlite3

    from src import auth
    from src.api import app
    from src.job_approval import JobApprovalQueue

    db_path = tmp_path / "jobs.db"
    queue_path = tmp_path / "approvals.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                JobURL TEXT UNIQUE,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes'
            )
        """)

    queue = JobApprovalQueue(db_path=db_path, queue_path=queue_path)
    proposal = queue.propose({
        "position": "Systemforvalter",
        "company_name": "Lindum",
        "location": "Drammen",
        "job_url": "https://example.test/lindum-concurrent",
    })
    proposal_id = proposal["proposal_id"]

    session = "fake-concurrent-approver-session"
    monkeypatch.setattr(
        auth,
        "_sessions",
        {
            auth._session_key(session): (
                "approver",
                auth._now() + 3600,
            ),
        },
    )
    monkeypatch.setattr(
        app.state,
        "job_approval_queue",
        queue,
        raising=False,
    )
    monkeypatch.setenv("JOB_APPROVAL_API_KEY", "test-api-key")

    headers = {
        "X-Job-Approval-Key": "test-api-key",
        "Cookie": f"session={session}",
    }
    confirmation = client.post(
        f"/job-approvals/{proposal_id}/confirmation",
        headers=headers,
        json={"confirmed": True},
    )
    assert confirmation.status_code == 200
    confirmation_token = confirmation.json()["confirmation_token"]

    approval_executions = 0
    execution_lock = Lock()
    original_approve = JobApprovalQueue._approve_in_transaction

    def count_approval_execution(connection, confirmed_proposal_id):
        nonlocal approval_executions
        with execution_lock:
            approval_executions += 1
        return original_approve(connection, confirmed_proposal_id)

    monkeypatch.setattr(
        queue,
        "_approve_in_transaction",
        count_approval_execution,
    )

    start_together = Barrier(2)

    def submit_approval(_):
        request_client = TestClient(app, headers={"Origin": "http://testserver"})
        start_together.wait()
        response = request_client.post(
            f"/job-approvals/{proposal_id}/approve",
            headers=headers,
            json={"confirmation_token": confirmation_token},
        )
        return response.status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        statuses = list(executor.map(submit_approval, range(2)))

    assert statuses.count(200) == 1
    rejected_statuses = [status for status in statuses if status != 200]
    assert len(rejected_statuses) == 1
    assert rejected_statuses[0] == 403
    assert approval_executions == 1

    with sqlite3.connect(db_path) as connection:
        rows = connection.execute(
            "SELECT Position, CompanyName, JobURL FROM jobs"
        ).fetchall()
    assert rows == [
        (
            "Systemforvalter",
            "Lindum",
            "https://example.test/lindum-concurrent",
        )
    ]
    assert queue.get_proposal(proposal_id)["status"] == "approved"


def test_job_approval_rejects_revoked_and_replaced_login_sessions(
    unauthenticated_client,
    tmp_path,
    monkeypatch,
):
    import hashlib
    import sqlite3

    from src import auth
    from src.api import app
    from src.job_approval import JobApprovalQueue

    salt = bytes.fromhex("0123456789abcdef0123456789abcdef")
    digest = hashlib.scrypt(
        b"test-password",
        salt=salt,
        n=16384,
        r=8,
        p=1,
        dklen=32,
    )
    monkeypatch.setenv("AUTH_USERNAME", "test-user")
    monkeypatch.setenv(
        "AUTH_PASSWORD_HASH",
        f"scrypt:16384:8:1:{salt.hex()}:{digest.hex()}",
    )
    monkeypatch.setattr(auth, "_sessions", {})
    monkeypatch.setattr(auth, "_login_failures", [])
    monkeypatch.setattr(auth, "_login_blocked_until", 0.0)
    monkeypatch.setenv("JOB_AGENT_DB_PATH", str(tmp_path / "jobs.db"))
    monkeypatch.setenv("JOB_APPROVAL_API_KEY", "test-api-key")

    db_path = tmp_path / "jobs.db"
    queue_path = tmp_path / "approvals.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                JobURL TEXT UNIQUE,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes'
            )
        """)

    queue = JobApprovalQueue(db_path=db_path, queue_path=queue_path)
    proposal = queue.propose({
        "position": "Systemforvalter",
        "company_name": "Lindum",
        "location": "Drammen",
        "job_url": "https://example.test/lindum-session-lifecycle",
    })
    proposal_id = proposal["proposal_id"]
    monkeypatch.setattr(
        app.state,
        "job_approval_queue",
        queue,
        raising=False,
    )
    headers = {"X-Job-Approval-Key": "test-api-key"}

    unauthenticated_client.cookies.clear()
    login = unauthenticated_client.post(
        "/auth/login",
        json={"username": "test-user", "password": "test-password"},
    )
    assert login.status_code == 200
    first_session = unauthenticated_client.cookies.get("session")
    assert first_session

    confirmation = unauthenticated_client.post(
        f"/job-approvals/{proposal_id}/confirmation",
        headers=headers,
        json={"confirmed": True},
    )
    assert confirmation.status_code == 200
    confirmation_token = confirmation.json()["confirmation_token"]

    with sqlite3.connect(db_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM jobs"
        ).fetchone()[0] == 0

    assert unauthenticated_client.post("/auth/logout").status_code == 204
    revoked_session_attempt = unauthenticated_client.post(
        f"/job-approvals/{proposal_id}/approve",
        headers=headers,
        json={"confirmation_token": confirmation_token},
    )
    assert revoked_session_attempt.status_code == 401

    second_login = unauthenticated_client.post(
        "/auth/login",
        json={"username": "test-user", "password": "test-password"},
    )
    assert second_login.status_code == 200
    second_session = unauthenticated_client.cookies.get("session")
    assert second_session
    assert second_session != first_session

    replaced_session_attempt = unauthenticated_client.post(
        f"/job-approvals/{proposal_id}/approve",
        headers=headers,
        json={"confirmation_token": confirmation_token},
    )
    assert replaced_session_attempt.status_code == 403

    with sqlite3.connect(db_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM jobs"
        ).fetchone()[0] == 0
    assert queue.get_proposal(proposal_id)["status"] == "pending"
