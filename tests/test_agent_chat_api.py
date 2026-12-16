from types import SimpleNamespace
from unittest.mock import AsyncMock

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


@pytest.fixture
def client():
    return TestClient(app)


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


def test_agent_chat_route_passes_oda_agent_id(client, monkeypatch):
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

    # Foreslåtte stillinger skal ikke være registrert.
    with sqlite3.connect(db_path) as con:
        assert con.execute(
            "SELECT COUNT(*) FROM jobs"
        ).fetchone()[0] == 0

    # Fremtidig API skal bruke testens isolerte kø.
    app.state.job_approval_queue = queue

    try:
        with TestClient(app) as client:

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

            # Eksplisitt godkjenning av ett forslag.
            response = client.post(
                f"/job-approvals/{first_id}/approve",
                json={"approved": True},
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
                json={"approved": True},
            )

            assert response.status_code == 409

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

    app.state.job_approval_queue = queue

    try:
        # Godkjenn ett bestemt forslag.
        response = client.post(
            f"/job-approvals/{first_id}/approve",
            headers={
                "X-Job-Approval-Key": "test-secret-key",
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
            headers={
                "X-Job-Approval-Key": "test-secret-key",
            },
        )

        assert repeated.status_code == 409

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

    headers = {
        "X-Job-Approval-Key": "test-api-key",
    }

    # En engangsbekreftelse er utstedt for første forslag.
    # Dette er en foreslått fremtidig API-kontrakt.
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


def test_job_confirmation_requires_authenticated_session(
    client,
    tmp_path,
    monkeypatch,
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

    # Gyldig API-nøkkel, men ingen brukerøkt.
    response = client.post(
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
