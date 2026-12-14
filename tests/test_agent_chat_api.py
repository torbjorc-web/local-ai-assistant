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
