import smtplib
import sqlite3
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import src.api as api
import src.chatbot as chatbot_module
import src.job_agent as job_agent
import src.job_agent_startup_runner as runner
from src.agent_loop import AgentLoopResult
from src.services.ego_browser import EgoBrowserConfigurationError
from src.tools.registry import ToolRegistry


REAL_RUNTIME_FACTORY = job_agent.create_job_agent_runtime
REAL_BROWSER_SERVICE = job_agent.EgoBrowserService


@pytest.fixture
def isolated_api(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for name in (
        "JOB_AGENT_DB_PATH",
        "JOB_AGENT_ENABLED",
        "JOBAGENT_READONLY_NETWORK_ENABLED",
        "EGO_BRIDGE_URL",
        "EGO_BRIDGE_API_KEY",
        "TIMEPLAN_PROJECT_ROOT",
        "LOKAL_BOOKING_DRAMMEN_PROJECT_ROOT",
    ):
        monkeypatch.delenv(name, raising=False)

    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected database, JobAgent, browser, workflow, or email activity")

    for name in (
        "Memory",
        "EmbeddingService",
        "DocumentRAG",
        "WebSearchService",
        "SearchQueryBuilder",
        "WebResultRanker",
        "TemporalConsistencyPass",
    ):
        monkeypatch.setattr(chatbot_module, name, lambda: object())

    monkeypatch.setattr(sqlite3, "connect", forbidden)
    monkeypatch.setattr(api, "create_job_agent_runtime", forbidden)
    monkeypatch.setattr(chatbot_module, "create_job_agent_tool_registry", forbidden)
    monkeypatch.setattr(job_agent, "EgoBrowserService", forbidden)
    monkeypatch.setattr(job_agent, "ReadOnlyJobPageReader", forbidden)
    monkeypatch.setattr(job_agent, "WebSearchService", forbidden)
    monkeypatch.setattr(runner, "run_daily_job_workflow", forbidden)
    monkeypatch.setattr(smtplib, "SMTP", forbidden)
    monkeypatch.setattr(smtplib, "SMTP_SSL", forbidden)
    return tmp_path


@pytest.mark.parametrize("disabled", [False, True])
def test_unconfigured_or_disabled_job_agent_allows_ordinary_api_chat(
    isolated_api, monkeypatch, disabled, authenticated_session,
):
    if disabled:
        monkeypatch.setenv("JOB_AGENT_ENABLED", "false")
        monkeypatch.setenv("JOB_AGENT_DB_PATH", str(isolated_api / "jobs.db"))
    answer = AgentLoopResult(content="Hei", messages=[], rounds=1)
    chat = AsyncMock(return_value=answer)
    monkeypatch.setattr(chatbot_module.Chatbot, "agent_chat", chat)

    response = TestClient(
        api.app, cookies={"session": authenticated_session},
        headers={"Origin": "http://testserver"},
    ).post(
        "/agent/chat", json={"message": "Hei"}
    )

    assert response.status_code == 200
    assert response.json()["content"] == "Hei"
    chat.assert_awaited_once()
    assert not list(isolated_api.iterdir())


@pytest.mark.parametrize("configured", [None, "jobs.db", ""])
def test_disabled_or_unconfigured_job_agent_has_no_runtime_or_tools(
    isolated_api, monkeypatch, configured, authenticated_session,
):
    if configured is not None:
        monkeypatch.setenv("JOB_AGENT_ENABLED", "false")
        monkeypatch.setenv(
            "JOB_AGENT_DB_PATH",
            str(isolated_api / configured) if configured else configured,
        )

    chatbot = api.get_chatbot()

    assert chatbot.job_agent_runtime is None
    assert chatbot.job_agent_loop is None
    assert not any(name.startswith("job_") for name in chatbot.agent_loop._registry.names())
    response = TestClient(api.app, cookies={"session": authenticated_session}).get(
        "/job-agent/readiness"
    )
    assert response.status_code == 503
    assert not list(isolated_api.iterdir())


@pytest.mark.parametrize("value", [None, "", "invalid", "false"])
def test_configured_database_does_not_enable_job_agent(
    isolated_api, monkeypatch, authenticated_session, value,
):
    monkeypatch.setenv("JOB_AGENT_DB_PATH", str(isolated_api / "jobs.db"))
    if value is not None:
        monkeypatch.setenv("JOB_AGENT_ENABLED", value)

    chatbot = api.get_chatbot()

    assert chatbot.job_agent_runtime is None
    assert chatbot.job_agent_loop is None
    assert not any(name.startswith("job_") for name in chatbot.agent_loop._registry.names())
    response = TestClient(api.app, cookies={"session": authenticated_session}).get(
        "/job-agent/readiness"
    )
    assert response.status_code == 503
    assert not list(isolated_api.iterdir())


@pytest.mark.parametrize("constructor", ["api", "chatbot"])
def test_disabled_job_agent_rejects_injected_runtime(
    isolated_api, monkeypatch, constructor,
):
    monkeypatch.setenv("JOB_AGENT_ENABLED", "false")
    monkeypatch.setenv("JOB_AGENT_DB_PATH", str(isolated_api / "jobs.db"))
    create = api.get_chatbot if constructor == "api" else chatbot_module.Chatbot

    with pytest.raises(ValueError, match="JOB_AGENT_ENABLED"):
        create(job_agent_runtime=object())

    assert not list(isolated_api.iterdir())


@pytest.mark.parametrize("enabled", ["true", " TRUE "])
def test_configured_job_agent_uses_its_configured_database(
    isolated_api, monkeypatch, enabled,
):
    db_path = isolated_api / "jobs.db"
    monkeypatch.setenv("JOB_AGENT_DB_PATH", str(db_path))
    if enabled is not None:
        monkeypatch.setenv("JOB_AGENT_ENABLED", enabled)
    runtime = object()
    registry = ToolRegistry()
    observed = []
    monkeypatch.setattr(api, "create_job_agent_runtime", lambda: runtime)

    def create_registry(*, db_path):
        observed.append(db_path)
        return registry

    monkeypatch.setattr(chatbot_module, "create_job_agent_tool_registry", create_registry)
    chatbot = api.get_chatbot()

    assert chatbot.job_agent_runtime is runtime
    assert chatbot.job_agent_loop._registry is registry
    assert observed == [db_path]
    assert not db_path.exists()


def test_configured_job_agent_surfaces_missing_required_settings(
    isolated_api, monkeypatch,
):
    monkeypatch.setenv("JOB_AGENT_ENABLED", "true")
    monkeypatch.setenv("JOB_AGENT_DB_PATH", str(isolated_api / "jobs.db"))
    monkeypatch.setattr(api, "create_job_agent_runtime", REAL_RUNTIME_FACTORY)
    monkeypatch.setattr(job_agent, "WebSearchService", lambda: object())
    monkeypatch.setattr(job_agent, "EgoBrowserService", REAL_BROWSER_SERVICE)

    with pytest.raises(EgoBrowserConfigurationError, match="EGO_BRIDGE_URL"):
        api.get_chatbot()

    assert not list(isolated_api.iterdir())


@pytest.mark.parametrize("constructor", ["api", "chatbot"])
@pytest.mark.parametrize("value", ["", "  \t "])
def test_blank_configured_database_is_rejected(
    isolated_api, monkeypatch, value, constructor,
):
    monkeypatch.setenv("JOB_AGENT_ENABLED", "true")
    monkeypatch.setenv("JOB_AGENT_DB_PATH", value)
    create = api.get_chatbot if constructor == "api" else chatbot_module.Chatbot

    with pytest.raises(ValueError, match="JOB_AGENT_DB_PATH"):
        create()

    assert not list(isolated_api.iterdir())


def test_invalid_enable_flag_disables_job_agent(isolated_api, monkeypatch, caplog):
    monkeypatch.setenv("JOB_AGENT_ENABLED", "invalid")

    chatbot = api.get_chatbot()
    assert chatbot.job_agent_runtime is None
    assert chatbot.job_agent_loop is None
    assert "Invalid JOB_AGENT_ENABLED" in caplog.text
