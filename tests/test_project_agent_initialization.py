import pytest

import src.chatbot as chatbot_module
from src.chatbot import Chatbot
from src.tools.registry import ToolRegistry


ROOTS = {
    "timeplan": "TIMEPLAN_PROJECT_ROOT",
    "lokal-booking-drammen": "LOKAL_BOOKING_DRAMMEN_PROJECT_ROOT",
}


@pytest.fixture
def isolated_startup(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for env_name in (*ROOTS.values(), "JOB_AGENT_DB_PATH"):
        monkeypatch.delenv(env_name, raising=False)

    for dependency in (
        "Memory",
        "EmbeddingService",
        "DocumentRAG",
        "WebSearchService",
        "SearchQueryBuilder",
        "WebResultRanker",
        "TemporalConsistencyPass",
    ):
        monkeypatch.setattr(chatbot_module, dependency, lambda: object())

    def forbidden(*args, **kwargs):
        pytest.fail("Startup must not execute tools or initialize JobAgent or Oda")

    monkeypatch.setattr(ToolRegistry, "execute", forbidden)
    monkeypatch.setattr(chatbot_module.ollama, "chat", forbidden)
    monkeypatch.setattr(chatbot_module, "create_job_agent_tool_registry", forbidden)
    monkeypatch.setattr(chatbot_module, "create_live_oda_tool_runtime", forbidden)
    return tmp_path


@pytest.mark.parametrize(
    "configured",
    [
        (),
        ("timeplan",),
        ("lokal-booking-drammen",),
        ("timeplan", "lokal-booking-drammen"),
    ],
)
def test_optional_project_agents_initialize_only_when_configured(
    isolated_startup, monkeypatch, configured,
):
    root = isolated_startup
    for agent_id in configured:
        project_dir = root / agent_id
        project_dir.mkdir()
        monkeypatch.setenv(ROOTS[agent_id], str(project_dir))

    before = set(root.iterdir())
    chatbot = Chatbot()

    assert set(chatbot.project_agent_loops) == set(configured)
    assert chatbot.job_agent_loop is None
    assert set(root.iterdir()) == before
    assert not list(root.rglob("*.db"))
    assert not any(name.startswith("project_") for name in chatbot.agent_loop._registry.names())
    for agent_id, loop in chatbot.project_agent_loops.items():
        assert loop._allow_controlled_execution is (agent_id == "timeplan")
        assert "project_run_tests" in loop._registry.names()


@pytest.mark.parametrize("agent_id", ROOTS)
@pytest.mark.parametrize("path_type", ["missing", "file"])
def test_invalid_configured_root_is_rejected_without_creation(
    isolated_startup, monkeypatch, agent_id, path_type,
):
    root = isolated_startup
    invalid = root / "not-a-directory"
    if path_type == "file":
        invalid.write_text("not a directory", encoding="utf-8")
    monkeypatch.setenv(ROOTS[agent_id], str(invalid))
    before = set(root.iterdir())

    with pytest.raises(ValueError, match=ROOTS[agent_id]):
        Chatbot()

    assert set(root.iterdir()) == before
    assert not invalid.is_dir()
    assert not list(root.rglob("*.db"))


@pytest.mark.parametrize("agent_id", ROOTS)
@pytest.mark.parametrize("value", ["", "  \t "])
def test_blank_configured_root_is_rejected(
    isolated_startup, monkeypatch, agent_id, value,
):
    monkeypatch.setenv(ROOTS[agent_id], value)

    with pytest.raises(ValueError, match=ROOTS[agent_id]):
        Chatbot()

    assert not list(isolated_startup.iterdir())
