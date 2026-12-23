from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

import src.chatbot as chatbot_module
from src import config
from src.agent_loop import AgentLoopResult, AgentToolExecution
from src.chatbot import (
    PROJECT_AGENT_INSTRUCTIONS,
    AgentUnavailableError,
    Chatbot,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def enable_oda_for_existing_agent_tests(monkeypatch):
    monkeypatch.setenv("ODA_ENABLED", "true")


def _fake_oda_interpreter(*items, intent="product_search"):
    class FakeInterpreter:
        async def interpret(self, original_text):
            return {
                "original_text": original_text,
                "intent": intent,
                "items": [{"text": item, "constraints": []} for item in items],
            }

    return FakeInterpreter()


def test_chatbot_preserves_injected_job_agent_runtime(
    monkeypatch,
    tmp_path,
):
    from src.chatbot import Chatbot

    monkeypatch.delenv("JOB_AGENT_DB_PATH", raising=False)
    monkeypatch.setattr(chatbot_module, "Memory", lambda: object())
    monkeypatch.setattr(chatbot_module, "DocumentRAG", lambda: object())
    (tmp_path / "timeplan").mkdir()
    (tmp_path / "lokal-booking-drammen").mkdir()
    monkeypatch.setenv(
        "TIMEPLAN_PROJECT_ROOT",
        str(tmp_path / "timeplan"),
    )
    monkeypatch.setenv(
        "LOKAL_BOOKING_DRAMMEN_PROJECT_ROOT",
        str(tmp_path / "lokal-booking-drammen"),
    )

    runtime = object()

    chatbot = Chatbot(
        job_agent_runtime=runtime,
    )

    assert chatbot.job_agent_runtime is runtime


def test_chatbot_defers_oda_runtime_and_builds_dedicated_loop(monkeypatch, tmp_path):
    created_loops = []

    class FakeAgentLoop:
        def __init__(self, **kwargs):
            created_loops.append(kwargs)

    def fake_runtime_factory():
        pytest.fail("Chatbot initialization must not start Oda")

    def no_job_database():
        raise ValueError("No job database configured")

    monkeypatch.setattr(chatbot_module, "AgentLoop", FakeAgentLoop)
    monkeypatch.setattr(chatbot_module, "create_live_oda_tool_runtime", fake_runtime_factory)
    monkeypatch.setattr(chatbot_module, "get_job_database_path", no_job_database)
    monkeypatch.setattr(chatbot_module, "get_project_agent_root", lambda agent_id: tmp_path)
    monkeypatch.setattr(
        chatbot_module, "create_default_tool_registry", lambda *, project_root=None: object()
    )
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

    chatbot = Chatbot()
    assert chatbot.oda_runtime_factory is fake_runtime_factory
    assert len(created_loops) == 3

    registry = object()
    chatbot.oda_loop_factory(registry)
    assert created_loops[-1] == {
        "model": config.AGENT_MODEL,
        "registry": registry,
        "chat_model": chatbot_module.ollama,
    }


def test_timeplan_instruction_requires_both_test_commands():
    instruction = PROJECT_AGENT_INSTRUCTIONS[
        "timeplan"
    ]

    assert "frontend_tests" in instruction
    assert "backend_tests" in instruction
    assert "all_tests" in instruction


def test_job_agent_instruction_uses_explicit_job_id_for_existing_job_lookup():
    instruction = PROJECT_AGENT_INSTRUCTIONS[
        "job-agent"
    ]

    assert "JobID" in instruction
    assert "job_find_existing" in instruction
    assert "query" in instruction
    assert "direkte" in instruction


@pytest.mark.anyio
async def test_agent_chat_uses_configured_agent_model(
    monkeypatch,
    tmp_path,
):
    observed = {}

    class FakeAgentLoop:
        def __init__(self, **kwargs):
            observed.update(kwargs)

    monkeypatch.setattr(
        chatbot_module,
        "AgentLoop",
        FakeAgentLoop,
    )
    for dependency in (
        "Memory",
        "EmbeddingService",
        "DocumentRAG",
        "WebSearchService",
        "SearchQueryBuilder",
        "WebResultRanker",
        "TemporalConsistencyPass",
    ):
        monkeypatch.setattr(
            chatbot_module,
            dependency,
            lambda: object(),
        )
    monkeypatch.setattr(
        chatbot_module,
        "create_default_tool_registry",
        lambda *, project_root=None: object(),
    )
    (tmp_path / "timeplan").mkdir()
    (tmp_path / "lokal-booking-drammen").mkdir()
    monkeypatch.setenv(
        "TIMEPLAN_PROJECT_ROOT",
        str(tmp_path / "timeplan"),
    )
    monkeypatch.setenv(
        "LOKAL_BOOKING_DRAMMEN_PROJECT_ROOT",
        str(tmp_path / "lokal-booking-drammen"),
    )

    Chatbot()

    assert observed["model"] == config.AGENT_MODEL


def test_chatbot_passes_project_root_to_tool_registry(
    monkeypatch,
    tmp_path,
):
    project_roots = []

    class FakeAgentLoop:
        def __init__(self, **_kwargs):
            pass

    def fake_create_default_tool_registry(
        *,
        project_root=None,
    ):
        project_roots.append(project_root)
        return object()

    monkeypatch.setattr(
        chatbot_module,
        "AgentLoop",
        FakeAgentLoop,
    )

    for dependency in (
        "Memory",
        "EmbeddingService",
        "DocumentRAG",
        "WebSearchService",
        "SearchQueryBuilder",
        "WebResultRanker",
        "TemporalConsistencyPass",
    ):
        monkeypatch.setattr(
            chatbot_module,
            dependency,
            lambda: object(),
        )

    monkeypatch.setattr(
        chatbot_module,
        "create_default_tool_registry",
        fake_create_default_tool_registry,
    )
    (tmp_path / "timeplan").mkdir()
    (tmp_path / "lokal-booking-drammen").mkdir()
    monkeypatch.setenv(
        "TIMEPLAN_PROJECT_ROOT",
        str(tmp_path / "timeplan"),
    )
    monkeypatch.setenv(
        "LOKAL_BOOKING_DRAMMEN_PROJECT_ROOT",
        str(tmp_path / "lokal-booking-drammen"),
    )

    Chatbot(project_root=tmp_path)

    assert project_roots == [
        tmp_path,
        tmp_path / "timeplan",
        tmp_path / "lokal-booking-drammen",
    ]


def test_chatbot_creates_project_agent_loops_with_separate_roots(
    monkeypatch,
    tmp_path,
):
    created_roots = []
    created_loops = []

    timeplan_root = tmp_path / "timeplan"
    booking_root = tmp_path / "lokal-booking-drammen"

    timeplan_root.mkdir()
    booking_root.mkdir()

    class FakeAgentLoop:
        def __init__(self, **kwargs):
            created_loops.append(kwargs)

    def fake_create_default_tool_registry(
        *,
        project_root=None,
    ):
        created_roots.append(project_root)
        return object()

    def fake_get_project_agent_root(agent_id):
        if agent_id == "timeplan":
            return timeplan_root

        if agent_id == "lokal-booking-drammen":
            return booking_root

        raise ValueError(
            f"Unknown project agent: {agent_id}"
        )

    monkeypatch.setattr(
        chatbot_module,
        "AgentLoop",
        FakeAgentLoop,
    )

    for dependency in (
        "Memory",
        "EmbeddingService",
        "DocumentRAG",
        "WebSearchService",
        "SearchQueryBuilder",
        "WebResultRanker",
        "TemporalConsistencyPass",
    ):
        monkeypatch.setattr(
            chatbot_module,
            dependency,
            lambda: object(),
        )

    monkeypatch.setattr(
        chatbot_module,
        "create_default_tool_registry",
        fake_create_default_tool_registry,
    )

    monkeypatch.setattr(
        chatbot_module,
        "get_project_agent_root",
        fake_get_project_agent_root,
    )

    chatbot = Chatbot()

    assert set(chatbot.project_agent_loops) == {
        "timeplan",
        "lokal-booking-drammen",
    }

    assert timeplan_root in created_roots
    assert booking_root in created_roots


def test_timeplan_agent_loop_allows_controlled_execution(
    monkeypatch,
    tmp_path,
):
    created_loops = []

    monkeypatch.delenv(
        "JOB_AGENT_DB_PATH",
        raising=False,
    )

    timeplan_root = tmp_path / "timeplan"
    booking_root = tmp_path / "lokal-booking-drammen"

    timeplan_root.mkdir()
    booking_root.mkdir()

    class FakeAgentLoop:
        def __init__(self, **kwargs):
            created_loops.append(kwargs)

    def fake_get_project_agent_root(agent_id):
        if agent_id == "timeplan":
            return timeplan_root

        if agent_id == "lokal-booking-drammen":
            return booking_root

        raise ValueError(
            f"Unknown project agent: {agent_id}"
        )

    monkeypatch.setattr(
        chatbot_module,
        "AgentLoop",
        FakeAgentLoop,
    )

    for dependency in (
        "Memory",
        "EmbeddingService",
        "DocumentRAG",
        "WebSearchService",
        "SearchQueryBuilder",
        "WebResultRanker",
        "TemporalConsistencyPass",
    ):
        monkeypatch.setattr(
            chatbot_module,
            dependency,
            lambda: object(),
        )

    monkeypatch.setattr(
        chatbot_module,
        "get_project_agent_root",
        fake_get_project_agent_root,
    )

    monkeypatch.setattr(
        chatbot_module,
        "create_default_tool_registry",
        lambda *, project_root=None: object(),
    )

    Chatbot()

    controlled_flags = [
        loop.get(
            "allow_controlled_execution",
            False,
        )
        for loop in created_loops
    ]

    assert controlled_flags == [
        False,
        True,
        False,
    ]


@pytest.mark.anyio
async def test_timeplan_agent_adds_project_system_instruction():
    captured_messages = []

    chatbot = object.__new__(Chatbot)
    chatbot.messages = [
        {"role": "system", "content": "Base system prompt"}
    ]

    chatbot._begin_chat_turn = lambda _user_input, agent_id=None: [
        {"role": "system", "content": "Base system prompt"},
        {"role": "user", "content": "Hva bør vi jobbe med?"},
    ]

    async def fake_run(messages):
        captured_messages.extend(messages)
        return AgentLoopResult(
            content="Timeplan-agenten svarer.",
            messages=messages,
            rounds=1,
        )

    chatbot.agent_loop = SimpleNamespace(run=fake_run)
    chatbot.project_agent_loops = {"timeplan": chatbot.agent_loop}
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda _content: None

    await chatbot.agent_chat(
        "Hva bør vi jobbe med?",
        agent_id="timeplan",
    )

    system_messages = [
        message["content"]
        for message in captured_messages
        if message["role"] == "system"
    ]

    assert any(
        "Timeplan" in content
        for content in system_messages
    )


@pytest.mark.anyio
async def test_agent_chat_saves_final_assistant_answer(monkeypatch):
    saved_messages = []

    class FakeMemory:
        def save_message(self, conversation_id, role, content):
            saved_messages.append((conversation_id, role, content))

    chatbot = object.__new__(Chatbot)
    chatbot.memory = FakeMemory()
    chatbot.conversation_id = "conversation-1"
    chatbot.messages = [{"role": "system", "content": "System prompt"}]
    chatbot._begin_chat_turn = lambda _user_input, agent_id=None: [
        {"role": "user", "content": "Read example.com"}
    ]

    async def fake_run(_messages):
        return AgentLoopResult(
            content="Example Domain",
            messages=[],
        )

    chatbot.agent_loop = SimpleNamespace(run=fake_run)

    await chatbot.agent_chat("Read example.com")

    assert saved_messages == [
        ("conversation-1", "assistant", "Example Domain")
    ]
    assert chatbot.messages[-1] == {
        "role": "assistant",
        "content": "Example Domain",
    }


@pytest.mark.anyio
async def test_agent_chat_does_not_persist_internal_tool_messages(monkeypatch):
    saved_messages = []
    snapshot = "page data " * 2_000
    internal_messages = [
        {"role": "system", "content": "System prompt"},
        {"role": "user", "content": "Read example.com"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "function": {
                        "name": "ego_read_page",
                        "arguments": {"url": "https://example.com"},
                    }
                }
            ],
        },
        {
            "role": "tool",
            "tool_name": "ego_read_page",
            "content": snapshot,
        },
        {"role": "assistant", "content": "Example Domain"},
    ]

    class FakeMemory:
        def create_conversation(self):
            return "conversation-1"

        def save_message(self, conversation_id, role, content):
            saved_messages.append((conversation_id, role, content))

    chatbot = object.__new__(Chatbot)
    chatbot.memory = FakeMemory()
    chatbot.conversation_id = None
    chatbot.messages = [{"role": "system", "content": "System prompt"}]
    chatbot._get_messages_with_context = (
        lambda _user_input, *, agent_id=None: (
            chatbot.messages.copy()
        )
    )

    async def fake_run(_messages):
        return AgentLoopResult(
            content="Example Domain",
            messages=internal_messages,
            tool_executions=[
                AgentToolExecution(
                    name="ego_read_page",
                    arguments={"url": "https://example.com"},
                    result={"snapshot": snapshot},
                )
            ],
            rounds=2,
        )

    chatbot.agent_loop = SimpleNamespace(run=fake_run)

    await chatbot.agent_chat("Read example.com")

    assert saved_messages == [
        ("conversation-1", "user", "Read example.com"),
        ("conversation-1", "assistant", "Example Domain"),
    ]
    assert [message["role"] for message in chatbot.messages] == [
        "system",
        "user",
        "assistant",
    ]
    assert snapshot not in str(saved_messages)
    assert snapshot not in str(chatbot.messages)


@pytest.mark.anyio
async def test_lokal_booking_agent_adds_project_system_instruction():
    captured_messages = []

    chatbot = object.__new__(Chatbot)
    chatbot.messages = [
        {"role": "system", "content": "Base system prompt"}
    ]

    chatbot._begin_chat_turn = lambda _user_input, agent_id=None: [
        {"role": "system", "content": "Base system prompt"},
        {
            "role": "user",
            "content": "Hva bør vi jobbe med?",
        },
    ]

    async def fake_run(messages):
        captured_messages.extend(messages)
        return AgentLoopResult(
            content="Lokal-Booking-Drammen-agenten svarer.",
            messages=messages,
            rounds=1,
        )

    chatbot.agent_loop = SimpleNamespace(run=fake_run)
    chatbot.project_agent_loops = {"lokal-booking-drammen": chatbot.agent_loop}
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda _content: None

    await chatbot.agent_chat(
        "Hva bør vi jobbe med?",
        agent_id="lokal-booking-drammen",
    )

    system_messages = [
        message["content"]
        for message in captured_messages
        if message["role"] == "system"
    ]

    assert any(
        "Lokal-Booking-Drammen" in content
        for content in system_messages
    )


def test_get_relevant_memories_passes_agent_id():
    observed = {}

    class FakeEmbeddingService:
        def create_embedding(self, _text):
            return [1.0, 0.0]

    class FakeMemory:
        def search_memories(self, **kwargs):
            observed.update(kwargs)
            return []

    chatbot = object.__new__(Chatbot)
    chatbot.embedding_service = FakeEmbeddingService()
    chatbot.memory = FakeMemory()

    chatbot._get_relevant_memories(
        "Hva vet du om Timeplan?",
        agent_id="timeplan",
    )

    assert observed["agent_id"] == "timeplan"


def test_get_messages_with_context_passes_agent_id_to_memory_lookup():
    observed = {}

    chatbot = object.__new__(Chatbot)
    chatbot.messages = [
        {"role": "system", "content": "Base system prompt"}
    ]

    def fake_get_relevant_memories(
        _user_input,
        *,
        agent_id=None,
    ):
        observed["agent_id"] = agent_id
        return []

    chatbot._get_relevant_memories = (
        fake_get_relevant_memories
    )
    chatbot._get_relevant_documents = (
        lambda _user_input: []
    )

    chatbot._get_messages_with_context(
        "Hva vet du om Timeplan?",
        agent_id="timeplan",
    )

    assert observed["agent_id"] == "timeplan"


def test_begin_chat_turn_passes_agent_id_to_context():
    observed = {}

    class FakeMemory:
        def save_message(
            self,
            conversation_id,
            role,
            content,
        ):
            pass

    chatbot = object.__new__(Chatbot)
    chatbot.memory = FakeMemory()
    chatbot.conversation_id = "conversation-1"
    chatbot.messages = [
        {"role": "system", "content": "Base system prompt"}
    ]
    chatbot._ensure_conversation = lambda: None

    def fake_get_messages_with_context(
        _user_input,
        *,
        agent_id=None,
    ):
        observed["agent_id"] = agent_id
        return chatbot.messages.copy()

    chatbot._get_messages_with_context = (
        fake_get_messages_with_context
    )

    chatbot._begin_chat_turn(
        "Hva vet du om Timeplan?",
        agent_id="timeplan",
    )

    assert observed["agent_id"] == "timeplan"


@pytest.mark.anyio
async def test_agent_chat_passes_agent_id_to_begin_chat_turn():
    observed = {}

    chatbot = object.__new__(Chatbot)

    def fake_begin_chat_turn(
        _user_input,
        *,
        agent_id=None,
    ):
        observed["agent_id"] = agent_id
        return [
            {"role": "user", "content": "Hva vet du om Timeplan?"}
        ]

    chatbot._begin_chat_turn = fake_begin_chat_turn

    async def fake_run(messages):
        return AgentLoopResult(
            content="Timeplan-agenten svarer.",
            messages=messages,
            rounds=1,
        )

    chatbot.agent_loop = SimpleNamespace(run=fake_run)
    chatbot.project_agent_loops = {"timeplan": chatbot.agent_loop}
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda _content: None

    await chatbot.agent_chat(
        "Hva vet du om Timeplan?",
        agent_id="timeplan",
    )

    assert observed["agent_id"] == "timeplan"


@pytest.mark.anyio
async def test_timeplan_agent_uses_timeplan_agent_loop():
    observed = {
        "default": 0,
        "timeplan": 0,
    }

    chatbot = object.__new__(Chatbot)

    chatbot._begin_chat_turn = (
        lambda _user_input, agent_id=None: [
            {
                "role": "user",
                "content": "Les prosjektet.",
            }
        ]
    )

    async def default_run(messages):
        observed["default"] += 1
        return AgentLoopResult(
            content="Default",
            messages=messages,
            rounds=1,
        )

    async def timeplan_run(messages):
        observed["timeplan"] += 1
        return AgentLoopResult(
            content="Timeplan",
            messages=messages,
            rounds=1,
        )

    chatbot.agent_loop = SimpleNamespace(
        run=default_run
    )
    chatbot.project_agent_loops = {
        "timeplan": SimpleNamespace(
            run=timeplan_run
        )
    }

    chatbot._apply_temporal_consistency = (
        lambda content: content
    )
    chatbot._save_assistant_message = (
        lambda _content: None
    )

    result = await chatbot.agent_chat(
        "Les prosjektet.",
        agent_id="timeplan",
    )

    assert result.content == "Timeplan"
    assert observed["timeplan"] == 1
    assert observed["default"] == 0


def test_job_agent_has_dedicated_agent_instruction():
    from src.chatbot import PROJECT_AGENT_INSTRUCTIONS

    assert "job-agent" in PROJECT_AGENT_INSTRUCTIONS

    instruction = PROJECT_AGENT_INSTRUCTIONS["job-agent"]

    assert "jobb" in instruction.lower()
    assert "cv" in instruction.lower()
    assert "jobs.db" in instruction.lower()


def test_oda_agent_has_dedicated_agent_instruction():
    from src.chatbot import PROJECT_AGENT_INSTRUCTIONS

    assert "oda" in PROJECT_AGENT_INSTRUCTIONS

    instruction = PROJECT_AGENT_INSTRUCTIONS["oda"]

    assert "Oda" in instruction


def test_oda_instruction_requires_all_requested_products():
    instruction = PROJECT_AGENT_INSTRUCTIONS["oda"]

    assert "make sure the final response covers every requested product" in instruction
    assert "provide one recommendation for each requested product" in instruction
    assert "Do not omit a product group" in instruction


def test_job_agent_instruction_uses_action_queue_for_urgent_jobs():
    from src.chatbot import PROJECT_AGENT_INSTRUCTIONS

    instruction = PROJECT_AGENT_INSTRUCTIONS["job-agent"]

    assert "job_get_action_queue" in instruction
    assert "haster" in instruction.lower()
    assert "prioriter" in instruction.lower()


def test_job_agent_instruction_prefers_primary_job_sources():
    from src.chatbot import PROJECT_AGENT_INSTRUCTIONS

    instruction = PROJECT_AGENT_INSTRUCTIONS["job-agent"]

    assert "FINN" in instruction
    assert "Arbeidsplassen" in instruction
    assert "Webcruiter" in instruction
    assert "third-party" in instruction


def test_job_agent_instruction_resolves_applied_job_before_write():
    from src.chatbot import PROJECT_AGENT_INSTRUCTIONS

    instruction = PROJECT_AGENT_INSTRUCTIONS["job-agent"]

    assert "job_find_existing" in instruction
    assert "job_mark_as_applied" in instruction
    assert "bruk position og company som separate argumenter" in instruction
    assert "Bruk query for bredere oppslag når bare ett søkebegrep er kjent" in instruction
    assert "flere treff" in instruction.lower()
    assert "write approval" in instruction.lower()


def test_job_agent_applied_job_dialog_requires_lookup_before_write():
    from src.chatbot import PROJECT_AGENT_INSTRUCTIONS

    instruction = PROJECT_AGENT_INSTRUCTIONS["job-agent"]

    assert "job_find_existing" in instruction
    assert "job_mark_as_applied" in instruction

    lookup_index = instruction.index(
        "job_find_existing"
    )
    write_index = instruction.index(
        "job_mark_as_applied"
    )

    assert lookup_index < write_index
    assert "ikke gjett JobID" in instruction
    assert "flere treff" in instruction.lower()
    assert "write approval" in instruction.lower()


def test_job_agent_instruction_handles_user_saying_job_was_applied():
    from src.chatbot import PROJECT_AGENT_INSTRUCTIONS

    instruction = PROJECT_AGENT_INSTRUCTIONS["job-agent"]

    assert "jeg har søkt" in instruction.lower()
    assert "job_find_existing" in instruction
    assert "job_mark_as_applied" in instruction


def test_job_agent_instruction_describes_applied_status_correctly():
    from src.chatbot import PROJECT_AGENT_INSTRUCTIONS

    instruction = PROJECT_AGENT_INSTRUCTIONS["job-agent"]

    assert "status til Søkt" in instruction


def test_job_agent_instruction_continues_discovery_after_missing_database_job():
    from src.chatbot import PROJECT_AGENT_INSTRUCTIONS

    instruction = PROJECT_AGENT_INSTRUCTIONS["job-agent"]

    assert "ingen treff" in instruction.lower()
    assert "job_find_advertisement" in instruction
    assert "fortsett" in instruction.lower()

    lookup_index = instruction.index(
        "job_find_existing"
    )
    discovery_index = instruction.index(
        "job_find_advertisement",
        lookup_index,
    )

    assert lookup_index < discovery_index


def test_job_agent_instruction_allows_only_approved_database_writes():
    from src.chatbot import PROJECT_AGENT_INSTRUCTIONS

    instruction = PROJECT_AGENT_INSTRUCTIONS["job-agent"]

    assert "job_add_candidate" in instruction
    assert "job_mark_as_applied" in instruction
    assert "write approval" in instruction.lower()

    assert "ikke endre CV" in instruction
    assert "ikke endre CV eller sende jobbsøknader" in instruction


def test_job_agent_does_not_use_project_root(
    monkeypatch,
):
    import src.chatbot as chatbot_module
    from src.chatbot import Chatbot

    requested_project_agents = []

    class FakeAgentLoop:
        def __init__(self, **kwargs):
            pass

    def fake_get_project_agent_root(agent_id):
        requested_project_agents.append(agent_id)

        if agent_id == "timeplan":
            return "C:/projects/timeplan"

        if agent_id == "lokal-booking-drammen":
            return "C:/projects/lokal-booking-drammen"

        raise AssertionError(
            f"Unexpected project agent: {agent_id}"
        )

    monkeypatch.setattr(
        chatbot_module,
        "AgentLoop",
        FakeAgentLoop,
    )

    monkeypatch.setattr(
        chatbot_module,
        "get_project_agent_root",
        fake_get_project_agent_root,
    )

    monkeypatch.setattr(
        chatbot_module,
        "get_job_database_path",
        lambda: "C:/data/jobs.db",
    )

    for dependency in (
        "Memory",
        "EmbeddingService",
        "DocumentRAG",
        "WebSearchService",
        "SearchQueryBuilder",
        "WebResultRanker",
        "TemporalConsistencyPass",
    ):
        monkeypatch.setattr(
            chatbot_module,
            dependency,
            lambda: object(),
        )

    monkeypatch.setattr(
        chatbot_module,
        "create_default_tool_registry",
        lambda **kwargs: object(),
    )

    chatbot = Chatbot()

    assert requested_project_agents == [
        "timeplan",
        "lokal-booking-drammen",
    ]

    assert "job-agent" not in chatbot.project_agent_loops


@pytest.mark.anyio
async def test_agent_chat_routes_oda_inside_runtime_lifecycle():
    from src.agent_loop import AgentLoopResult
    from src.chatbot import Chatbot

    events = []
    observed = {}

    class FakeRegistry:
        pass

    class FakeOdaRuntime:
        def __init__(self):
            self.registry = None

        async def __aenter__(self):
            events.append("runtime.enter")
            self.registry = FakeRegistry()
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            events.append("runtime.exit")
            self.registry = None

    class FakeOdaLoop:
        async def run(self, messages, *, allowed_tools=None):
            events.append("oda.run")
            observed["messages"] = messages
            return AgentLoopResult(
                content="melk: Test Lettmelk — 20.00",
                messages=messages,
                tool_executions=[AgentToolExecution(
                    name="product_search",
                    arguments={"queries": ["melk"]},
                    result={"result": [{
                        "query": "melk",
                        "products": [{"name": "Test Lettmelk", "price": "20.00"}],
                    }]},
                )],
                rounds=1,
            )

    class ForbiddenLoop:
        async def run(self, messages):
            raise AssertionError("Oda request must not use another agent loop")

    runtime = FakeOdaRuntime()
    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = _fake_oda_interpreter("melk")
    chatbot.agent_loop = ForbiddenLoop()
    chatbot.job_agent_loop = ForbiddenLoop()
    chatbot.project_agent_loops = {
        "timeplan": ForbiddenLoop(),
        "lokal-booking-drammen": ForbiddenLoop(),
    }
    chatbot.oda_runtime_factory = lambda **kwargs: runtime

    def create_oda_loop(registry):
        assert registry is runtime.registry
        return FakeOdaLoop()

    chatbot.oda_loop_factory = create_oda_loop
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat("Finn melk hos Oda", agent_id="oda")

    assert result.content == "melk: Test Lettmelk — 20.00"
    assert events == ["runtime.enter", "oda.run", "runtime.exit"]
    assert observed["messages"][1] == {
        "role": "system",
        "content": PROJECT_AGENT_INSTRUCTIONS["oda"],
    }


@pytest.mark.anyio
async def test_disabled_oda_is_rejected_before_interpreter_or_runtime(monkeypatch):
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
    chatbot.oda_runtime_factory = Mock()

    with pytest.raises(AgentUnavailableError, match="Oda is unavailable"):
        await chatbot.agent_chat("Finn melk", agent_id="oda")

    chatbot._begin_chat_turn.assert_not_called()
    chatbot.oda_request_interpreter.interpret.assert_not_awaited()
    chatbot.oda_runtime_factory.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("agent_id", [None, "timeplan"])
async def test_disabling_oda_does_not_disable_other_agent_loops(
    monkeypatch, agent_id,
):
    monkeypatch.setenv("ODA_ENABLED", "false")
    result = AgentLoopResult(content="Vanlig agentsvar", messages=[], rounds=1)
    agent_loop = SimpleNamespace(run=AsyncMock(return_value=result))
    chatbot = object.__new__(Chatbot)
    chatbot.agent_loop = agent_loop
    chatbot.project_agent_loops = {"timeplan": agent_loop}
    chatbot._begin_chat_turn = Mock(
        return_value=[{"role": "user", "content": "Hei"}]
    )
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = Mock()

    response = await chatbot.agent_chat("Hei", agent_id=agent_id)

    assert response.content == result.content
    agent_loop.run.assert_awaited_once()


@pytest.mark.anyio
async def test_oda_agent_blocks_write_and_closes_runtime():
    from src.agent_loop import AgentLoop, AgentPermissionError
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS
    from src.oda_tools import create_oda_tool_registry

    events = []
    calls = []

    class FakeOdaClient:
        async def call_tool(self, name, arguments):
            calls.append((name, arguments))
            return {}

    definitions = [{
        "name": name,
        "description": "Synthetic tool.",
        "input_schema": {"type": "object", "properties": {}},
    } for name in sorted(ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS)]

    class FakeRuntime:
        async def __aenter__(self):
            events.append("runtime.enter")
            self.registry = create_oda_tool_registry(
                client=FakeOdaClient(),
                tool_definitions=definitions,
            )
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            events.append("runtime.exit")

    class FakeModel:
        def chat(self, *, model, messages, tools):
            return {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "function": {"name": "manipulate_cart", "arguments": {}},
                    }],
                },
            }

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = _fake_oda_interpreter(intent="other")
    chatbot.oda_runtime_factory = FakeRuntime
    chatbot.oda_loop_factory = lambda registry: AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]

    with pytest.raises(AgentPermissionError):
        await chatbot.agent_chat("Legg melk i handlekurven", agent_id="oda")

    assert calls == []
    assert events == ["runtime.enter", "runtime.exit"]


@pytest.mark.anyio
async def test_oda_agent_can_use_read_only_product_search():
    import json
    from copy import deepcopy

    from src.agent_loop import AgentLoop
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS
    from src.oda_tools import create_oda_tool_registry

    events = []
    client_calls = []
    model_messages = []

    class FakeOdaClient:
        async def call_tool(self, name, arguments):
            events.append("client.call_tool")
            client_calls.append((name, arguments))
            return {"products": [{
                "name": "Test milk", "category": "Melk", "price": "20.00",
            }]}

    tool_definitions = []
    for tool_name in sorted(ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS):
        if tool_name == "product_search":
            schema = {
                "type": "object",
                "additionalProperties": False,
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            }
        else:
            schema = {"type": "object", "additionalProperties": False, "properties": {}}
        tool_definitions.append({
            "name": tool_name,
            "description": f"Fake definition for {tool_name}.",
            "input_schema": schema,
        })

    registry = create_oda_tool_registry(
        client=FakeOdaClient(),
        tool_definitions=tool_definitions,
    )

    class FakeOdaRuntime:
        def __init__(self, *, requested_products=None):
            pass

        async def __aenter__(self):
            events.append("runtime.enter")
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            events.append("runtime.exit")

    class FakeModel:
        def chat(self, *, model, messages, tools):
            events.append("model.chat")
            model_messages.append(deepcopy(messages))
            if len(model_messages) == 1:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "function": {
                                "name": "product_search",
                                "arguments": {"query": "milk"},
                            },
                        }],
                    },
                }
            return {"message": {
                "role": "assistant", "content": "melk: Test milk — 20.00",
            }}

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = _fake_oda_interpreter("melk")
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat("Finn melk hos Oda", agent_id="oda")

    assert result.content == "melk: Test milk — 20.00"
    assert client_calls == [("product_search", {"query": "milk"})]
    tool_message = model_messages[1][-1]
    assert tool_message["role"] == "tool"
    assert tool_message["tool_name"] == "product_search"
    assert json.loads(tool_message["content"]) == {"products": [{
        "name": "Test milk", "category": "Melk", "price": "20.00",
    }]}
    assert events == [
        "runtime.enter",
        "model.chat",
        "client.call_tool",
        "model.chat",
        "runtime.exit",
    ]


async def _run_oda_product_search(
    model_queries, user_message="Finn melk hos Oda", *, first_result=None,
):
    from src.agent_loop import AgentLoop
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS
    from src.oda_tools import create_oda_tool_registry

    calls = []

    class FakeOdaClient:
        async def call_tool(self, name, arguments):
            calls.append((name, arguments))
            if len(calls) == 1 and first_result is not None:
                return first_result
            return {"items": []}

    definitions = []
    for name in sorted(ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS):
        if name == "product_search":
            schema = {
                "type": "object",
                "properties": {
                    "queries": {"type": "array", "items": {"type": "string"}},
                    "page": {"type": "integer"},
                    "size": {"type": "integer"},
                },
                "required": ["queries"],
                "additionalProperties": False,
            }
        else:
            schema = {"type": "object", "properties": {}, "additionalProperties": False}
        definitions.append({
            "name": name,
            "description": f"Fake definition for {name}.",
            "input_schema": schema,
        })

    class FakeOdaRuntime:
        def __init__(self, *, requested_products=None):
            self.registry = create_oda_tool_registry(
                client=FakeOdaClient(),
                tool_definitions=definitions,
                requested_products=requested_products,
            )

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    class FakeModel:
        def chat(self, *, model, messages, tools):
            if not any(message["role"] == "tool" for message in messages):
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "function": {
                                "name": "product_search",
                                "arguments": {
                                    "queries": model_queries,
                                    "page": 1,
                                    "size": 10,
                                },
                            },
                        }],
                    }
                }
            return {"message": {"role": "assistant", "content": "Fant melk hos Oda."}}

    chatbot = object.__new__(Chatbot)
    if " og " in user_message:
        items = ("melk", "egg")
    elif "havremelk" in user_message:
        items = ("havremelk",)
    else:
        items = ("melk",)
    chatbot.oda_request_interpreter = _fake_oda_interpreter(*items)
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    await chatbot.agent_chat(user_message, agent_id="oda")

    return calls


@pytest.mark.anyio
async def test_oda_product_search_excludes_oda_from_product_queries():
    calls = await _run_oda_product_search(["melk", "Oda"])

    assert calls == [
        ("product_search", {"queries": ["melk"], "page": 1, "size": 10})
    ]


@pytest.mark.anyio
async def test_oda_product_search_preserves_original_norwegian_product_query():
    calls = await _run_oda_product_search(["milk"])

    assert [arguments["queries"] for name, arguments in calls] == [["melk"]]


@pytest.mark.anyio
async def test_oda_product_search_preserves_other_single_product_names():
    calls = await _run_oda_product_search(["oat milk"], "Finn havremelk på Oda")

    assert [arguments["queries"] for name, arguments in calls] == [["havremelk"]]


@pytest.mark.anyio
@pytest.mark.parametrize("retry", [False, True], ids=["first", "retry"])
@pytest.mark.parametrize(
    ("text", "item_text", "constraints", "query", "product"),
    [
        (
            "Finn pizza hos Oda. Ikke legg noe i handlekurven.",
            "pizza",
            ["Ikke legg noe i handlekurven"],
            "pizza",
            "Test Pizza",
        ),
        (
            "Finn pizza hos Oda. Ikke legg noe i handlekurven.",
            "pizza",
            ["Ikke legg noe i handlekurven."],
            "pizza",
            "Test Pizza",
        ),
        (
            "Finn pizza. Ikke legg noe i handlekurven.",
            "pizza. Ikke legg noe i handlekurven",
            [],
            "pizza",
            "Test Pizza",
        ),
        (
            "Finn yoghurt uten tilsatt sukker.",
            "yoghurt",
            ["uten tilsatt sukker"],
            "yoghurt uten tilsatt sukker",
            "Test Yoghurt uten tilsatt sukker",
        ),
        (
            "Finn yoghurt uten tilsatt sukker. Ikke legg noe i handlekurven.",
            "yoghurt",
            ["uten tilsatt sukker", "Ikke legg noe i handlekurven"],
            "yoghurt uten tilsatt sukker",
            "Test Yoghurt uten tilsatt sukker",
        ),
        (
            "Finn pizza. Legg den i handlekurven.",
            "pizza",
            ["Legg den i handlekurven"],
            None,
            None,
        ),
        (
            "Finn pizza. Ikke legg noe i handlekurven, men bestill den.",
            "pizza",
            ["Ikke legg noe i handlekurven, men bestill den"],
            None,
            None,
        ),
        (
            "Finn yoghurt uten tilsatt sukker og ikke legg noe i handlekurven.",
            "yoghurt",
            ["uten tilsatt sukker og ikke legg noe i handlekurven"],
            None,
            None,
        ),
        (
            "Finn pizza. Ikke gjør endringer.",
            "pizza",
            ["Ikke gjør endringer"],
            None,
            None,
        ),
        (
            "Finn pizza. Vis faktiske produkter med navn og pris.",
            "pizza. Vis faktiske produkter med navn og pris",
            [],
            None,
            None,
        ),
        (
            "Legg den i handlekurven.",
            "Legg den i handlekurven",
            [],
            None,
            None,
        ),
        (
            "Finn pizza.",
            "pizza",
            ["Ikke legg noe i handlekurven"],
            None,
            None,
        ),
    ],
)
async def test_oda_separates_global_instructions_from_product_constraints(
    text, item_text, constraints, query, product, retry,
):
    from src.agent_loop import AgentLoop
    from src.tools.registry import ToolDefinition, ToolRegistry

    calls = []

    async def product_search(queries):
        calls.append(("product_search", queries))
        return {"result": [{
            "query": queries[0],
            "products": [{"id": "test-item", "name": product, "price": "25.00"}],
        }]}

    async def manipulate_cart():
        calls.append(("manipulate_cart", {}))
        return {}

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="product_search",
        description="Synthetic product search",
        parameters={
            "type": "object",
            "properties": {"queries": {"type": "array", "items": {"type": "string"}}},
            "required": ["queries"],
        },
        handler=product_search,
    ))
    registry.register(ToolDefinition(
        name="manipulate_cart",
        description="Synthetic write tool",
        parameters={"type": "object", "properties": {}},
        handler=manipulate_cart,
        read_only=False,
    ))

    class FakeOdaRuntime:
        def __init__(self, *, requested_products=None):
            assert query is not None
            assert requested_products == [query]

        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    class FakeInterpreter:
        def __init__(self):
            self.inputs = []

        async def interpret(self, original_text):
            self.inputs.append(original_text)
            if retry and len(self.inputs) == 1:
                return {"original_text": original_text, "intent": "uncertain", "items": []}
            return {
                "original_text": original_text,
                "intent": "product_search",
                "items": [{"text": item_text, "constraints": constraints}],
            }

    class FakeModel:
        def chat(self, *, model, messages, tools):
            assert [tool["function"]["name"] for tool in tools] == ["product_search"]
            return {"message": {"role": "assistant", "content": "Jeg søker."}}

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = FakeInterpreter()
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model", registry=oda_registry, chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(text, agent_id="oda")

    assert chatbot.oda_request_interpreter.inputs == [text] * (2 if retry else 1)
    assert result.messages[0]["content"] == text
    if query is None:
        assert calls == []
        assert "presisere" in result.content.casefold()
        return
    assert calls == [("product_search", [query])]
    assert [execution.name for execution in result.tool_executions] == ["product_search"]
    assert result.content == f"{query}: {product} — 25.00 (ID: test-item)"


@pytest.mark.anyio
@pytest.mark.parametrize("retry_result", ["confirmed", "uncertain", "invalid", "malformed"])
@pytest.mark.parametrize(
    ("text", "query"),
    [
        ("Finn pizza hos Oda", "pizza"),
        ("pizza", "pizza"),
        ("Ristorante pizza", "Ristorante pizza"),
        ("havregryn", "havregryn"),
        ("Grov kvernkaffe", "Grov kvernkaffe"),
        ("pizza eller pasta", None),
        ("pizza?", None),
        ("oppskrift pizza", None),
        ("vis ordre", None),
        ("tøm handlekurven", None),
        ("legg til pizza", None),
        ("melk og egg", None),
        ("kaffe, te", None),
        ("hjelp", None),
    ],
)
async def test_oda_uncertain_single_product_requests(text, query, retry_result):
    from src.agent_loop import AgentLoop
    from src.tools.registry import ToolDefinition, ToolRegistry

    calls = []

    async def product_search(queries):
        calls.append(("product_search", queries))
        return {"result": [{
            "query": queries[0],
            "products": [{
                "id": "test-item",
                "name": f"Test {queries[0]}",
                "category": queries[0].split()[-1],
                "price": "25.00",
            }],
        }]}

    async def other_tool():
        calls.append(("other", {}))
        return {}

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="product_search",
        description="Synthetic product search",
        parameters={
            "type": "object",
            "properties": {"queries": {"type": "array", "items": {"type": "string"}}},
            "required": ["queries"],
        },
        handler=product_search,
    ))
    for name in ("unique_for_you", "recipe_search", "manipulate_cart"):
        registry.register(ToolDefinition(
            name=name,
            description="Synthetic tool",
            parameters={"type": "object", "properties": {}},
            handler=other_tool,
            read_only=name != "manipulate_cart",
        ))

    class FakeOdaRuntime:
        def __init__(self, *, requested_products=None):
            assert query is not None and retry_result == "confirmed"
            assert requested_products == [query]

        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    class FakeModel:
        def chat(self, *, model, messages, tools):
            assert [tool["function"]["name"] for tool in tools] == ["product_search"]
            return {"message": {"role": "assistant", "content": "Jeg søker."}}

    class FakeInterpreter:
        def __init__(self):
            self.inputs = []

        async def interpret(self, original_text):
            self.inputs.append(original_text)
            if len(self.inputs) == 1 or retry_result == "uncertain" or query is None:
                return {"original_text": original_text, "intent": "uncertain", "items": []}
            if retry_result == "malformed":
                return chatbot_module._OdaRequest.model_validate_json("{").model_dump()
            if retry_result == "invalid":
                return {
                    "original_text": "wrong original",
                    "intent": "product_search",
                    "items": [{"text": query, "constraints": []}],
                }
            return {
                "original_text": original_text,
                "intent": "product_search",
                "items": [{"text": query, "constraints": []}],
            }

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = FakeInterpreter()
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model", registry=oda_registry, chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(text, agent_id="oda")

    assert chatbot.oda_request_interpreter.inputs == [text, text]
    if query is None or retry_result != "confirmed":
        assert calls == []
        assert "presisere" in result.content.casefold()
        return
    assert calls == [("product_search", [query])]
    assert [execution.name for execution in result.tool_executions] == ["product_search"]
    assert result.content == f"{query}: Test {query} — 25.00 (ID: test-item)"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("text", "item"),
    [
        ("Vis ordre", "ordre"),
        ("Tøm handlekurven", "handlekurven"),
        ("Legg til pizza", "pizza"),
        ("Finn oppskrift med ris", "ris"),
    ],
)
async def test_oda_uncertain_retry_does_not_turn_other_requests_into_product_search(text, item):
    class FakeInterpreter:
        def __init__(self):
            self.inputs = []

        async def interpret(self, original_text):
            self.inputs.append(original_text)
            if len(self.inputs) == 1:
                return {"original_text": original_text, "intent": "uncertain", "items": []}
            return {
                "original_text": original_text,
                "intent": "product_search",
                "items": [{"text": item, "constraints": []}],
            }

    def forbidden_runtime(**_kwargs):
        pytest.fail("A non-product request must not open the product-search runtime")

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = FakeInterpreter()
    chatbot.oda_runtime_factory = forbidden_runtime
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(text, agent_id="oda")

    assert chatbot.oda_request_interpreter.inputs == [text, text]
    assert "presisere" in result.content.casefold()
    assert result.tool_executions == []


@pytest.mark.anyio
@pytest.mark.parametrize("initial_uncertain", [True, False])
@pytest.mark.parametrize(
    ("text", "intent", "item", "expected_tool"),
    [
        ("Finn oppskrift med ris", "recipe_search", "ris", "recipe_search"),
        ("Vis ordre", "other", None, "get_orders"),
    ],
)
async def test_oda_request_interpretation_preserves_non_product_intents(
    text, intent, item, expected_tool, initial_uncertain,
):
    from src.agent_loop import AgentLoop
    from src.tools.registry import ToolDefinition, ToolRegistry

    calls = []

    async def read_only_tool():
        calls.append(expected_tool)
        return {"items": []}

    async def forbidden_tool():
        pytest.fail("A product search or write tool must not be used")

    registry = ToolRegistry()
    for name in ("recipe_search", "get_orders", "product_search", "manipulate_cart"):
        registry.register(ToolDefinition(
            name=name,
            description="Synthetic tool",
            parameters={"type": "object", "properties": {}},
            handler=read_only_tool if name == expected_tool else forbidden_tool,
            read_only=name != "manipulate_cart",
        ))

    class FakeOdaRuntime:
        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    class FakeInterpreter:
        def __init__(self):
            self.inputs = []

        async def interpret(self, original_text):
            self.inputs.append(original_text)
            if initial_uncertain and len(self.inputs) == 1:
                return {"original_text": original_text, "intent": "uncertain", "items": []}
            return {
                "original_text": original_text,
                "intent": intent,
                "items": [{"text": item, "constraints": []}] if item else [],
            }

    class FakeModel:
        def chat(self, *, model, messages, tools):
            names = [tool["function"]["name"] for tool in tools]
            assert expected_tool in names
            assert "manipulate_cart" not in names
            assert "product_search" not in names
            if not any(message["role"] == "tool" for message in messages):
                return {"message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"function": {"name": expected_tool, "arguments": {}}}],
                }}
            return {"message": {"role": "assistant", "content": "Fant resultater."}}

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = FakeInterpreter()
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model", registry=oda_registry, chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(text, agent_id="oda")

    assert chatbot.oda_request_interpreter.inputs == [text] * (2 if initial_uncertain else 1)
    assert calls == [expected_tool]
    assert [execution.name for execution in result.tool_executions] == [expected_tool]


@pytest.mark.anyio
async def test_oda_single_product_search_runs_when_model_skips_tool():
    from src.agent_loop import AgentLoop
    from src.tools.registry import ToolDefinition, ToolRegistry

    calls = []

    async def product_search(queries):
        calls.append(("product_search", queries))
        return {"result": [{
            "query": "pizza",
            "products": [{"id": "test-pizza", "name": "Test Pizza", "price": "59.00"}],
        }]}

    async def unique_for_you():
        calls.append(("unique_for_you", {}))
        return {"products": []}

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="product_search",
        description="Synthetic product search",
        parameters={
            "type": "object",
            "properties": {"queries": {"type": "array", "items": {"type": "string"}}},
            "required": ["queries"],
        },
        handler=product_search,
    ))
    registry.register(ToolDefinition(
        name="unique_for_you",
        description="Synthetic recommendations",
        parameters={"type": "object", "properties": {}},
        handler=unique_for_you,
    ))

    class FakeOdaRuntime:
        def __init__(self, *, requested_products=None):
            assert requested_products == ["pizza"]

        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    class FakeModel:
        def chat(self, *, model, messages, tools):
            assert [tool["function"]["name"] for tool in tools] == ["product_search"]
            return {"message": {"role": "assistant", "content": "Jeg finner en pizza."}}

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = _fake_oda_interpreter("pizza")
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model", registry=oda_registry, chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat("Finn pizza", agent_id="oda")

    assert calls == [("product_search", ["pizza"])]
    assert [execution.name for execution in result.tool_executions] == ["product_search"]
    assert result.content == "pizza: Test Pizza — 59.00 (ID: test-pizza)"


@pytest.mark.anyio
async def test_oda_product_search_does_not_replace_multi_product_queries():
    calls = await _run_oda_product_search(
        ["milk", "eggs"], "Finn melk og egg hos Oda"
    )

    # The original queries remain unchanged; unmatched groups are searched separately.
    assert [arguments["queries"] for name, arguments in calls] == [
        ["milk", "eggs"],
        ["melk"],
        ["egg"],
    ]
    calls = await _run_oda_product_search(
        ["melk", "egg"], "Finn melk og egg hos Oda"
    )
    assert [arguments["queries"] for name, arguments in calls] == [["melk", "egg"]]


@pytest.mark.anyio
async def test_oda_product_search_does_not_repeat_returned_product_groups():
    first_result = {
        "result": [
            {"query": "melk", "products": [{"name": "Test Lettmelk", "price": "20.00"}]},
            {"query": "egg", "products": [{"name": "Test Egg", "price": "45.00"}]},
        ],
    }

    calls = await _run_oda_product_search(
        ["milk", "eggs"],
        "Finn melk og egg hos Oda",
        first_result=first_result,
    )

    assert [arguments["queries"] for name, arguments in calls] == [["milk", "eggs"]]


@pytest.mark.anyio
@pytest.mark.parametrize("bare_list", [False, True], ids=["request", "bare-list"])
@pytest.mark.parametrize(
    ("milk_products", "organic", "already_searched", "search_milk"),
    [
        ([{"id": "milk", "name": "Test Lettmelk", "price": "20.00"}], False, False, False),
        ([], False, False, True),
        ([{"id": "milk", "name": "Test Lettmelk"}], False, False, True),
        ([{"id": "milk", "name": "Test Lettmelk", "price": ""}], False, False, True),
        ([{"id": "milk", "price": "20.00"}], False, False, True),
        ([{"id": "egg", "name": "Test Egg", "price": "45.00"}], False, False, True),
        ([{"id": True, "name": "Test Lettmelk", "price": "20.00"}], False, False, True),
        ([{"id": "milk", "name": "Test Lettmelk", "price": "20.00"}], True, False, True),
        ([{"id": "milk", "name": "Test Økologisk Lettmelk", "price": "20.00"}], True, False, False),
        ([], False, True, False),
    ],
    ids=[
        "complete", "empty", "no-price", "empty-price", "no-name",
        "wrong-product", "invalid-id", "constraint", "constraint-met", "searched",
    ],
)
async def test_oda_followup_searches_only_uncovered_product_groups(
    milk_products, organic, already_searched, search_milk, bare_list,
):
    from src.agent_loop import AgentLoop
    from src.tools.registry import ToolDefinition, ToolRegistry

    milk_query = "melk økologisk" if organic else "melk"
    products = {
        milk_query: {
            "id": "milk",
            "name": "Test Økologisk Lettmelk" if organic else "Test Lettmelk",
            "price": "20.00",
        },
        "egg": {"id": "egg", "name": "Test Egg", "price": "45.00"},
        "brød": {"id": "bread", "name": "Test Grovbrød", "price": "35.00"},
    }
    initial_queries = (
        [milk_query, "egg", "brød"]
        if already_searched else ["milk", "eggs", "bread"]
    )
    initial_groups = [
        {"query": milk_query, "products": milk_products},
        {"query": "egg", "products": [products["egg"]]},
        {"query": "brød", "products": [products["brød"]]},
    ]
    calls = []

    async def product_search(queries):
        calls.append(list(queries))
        if len(calls) == 1:
            return {"result": initial_groups}
        return {"result": [
            {"query": query, "products": [products[query]]}
            for query in queries
        ]}

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="product_search",
        description="Synthetic product search",
        parameters={
            "type": "object",
            "properties": {"queries": {"type": "array", "items": {"type": "string"}}},
            "required": ["queries"],
        },
        handler=product_search,
    ))

    class FakeOdaRuntime:
        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    class FakeInterpreter:
        async def interpret(self, original_text):
            return {
                "original_text": original_text,
                "intent": "product_search",
                "items": [
                    {"text": "melk", "constraints": ["økologisk"] if organic else []},
                    {"text": "egg", "constraints": []},
                    {"text": "brød", "constraints": []},
                ],
            }

    class FakeModel:
        def chat(self, *, model, messages, tools):
            if not any(message["role"] == "tool" for message in messages):
                return {"message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"function": {
                        "name": "product_search",
                        "arguments": {"queries": initial_queries},
                    }}],
                }}
            return {"message": {"role": "assistant", "content": "Fant produkter."}}

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = FakeInterpreter()
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model", registry=oda_registry, chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None
    text = f"{milk_query}, egg og brød"
    if not bare_list:
        text = f"Finn {text} hos Oda"

    result = await chatbot.agent_chat(text, agent_id="oda")

    assert calls == [initial_queries] + ([[milk_query]] if search_milk else [])
    for query in ("egg", "brød"):
        product = products[query]
        assert (
            f"{query}: {product['name']} — {product['price']} (ID: {product['id']})"
            in result.content
        )
    if already_searched:
        assert "Ingen verifiserte melkeprodukter funnet" in result.content
    else:
        product = products[milk_query]
        assert (
            f"{milk_query}: {product['name']} — {product['price']} (ID: {product['id']})"
            in result.content
        )


@pytest.mark.anyio
async def test_oda_multi_product_reuses_identical_model_searches():
    from src.agent_loop import AgentLoop
    from src.chatbot import Chatbot
    from src.tools.registry import ToolDefinition, ToolRegistry

    calls = []

    async def product_search(queries):
        calls.append(list(queries))
        return {
            "result": [
                {"query": "kaffe", "products": [{"name": "Test Kaffe", "price": "40.00"}]},
                {"query": "te", "products": [{"name": "Test Te", "price": "20.00"}]},
            ],
        }

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="product_search",
        description="Synthetic product search",
        parameters={
            "type": "object",
            "properties": {"queries": {"type": "array", "items": {"type": "string"}}},
            "required": ["queries"],
        },
        handler=product_search,
    ))

    class FakeOdaRuntime:
        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    class FakeModel:
        def chat(self, *, model, messages, tools):
            if not any(message["role"] == "tool" for message in messages):
                call = {
                    "function": {
                        "name": "product_search",
                        "arguments": {"queries": ["kaffe", "te"]},
                    },
                }
                return {"message": {
                    "role": "assistant", "content": "", "tool_calls": [call, call],
                }}
            return {"message": {
                "role": "assistant",
                "content": "kaffe: Test Kaffe — 40.00\nte: Test Te — 20.00",
            }}

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = _fake_oda_interpreter("kaffe", "te")
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat("Finn kaffe og te hos Oda", agent_id="oda")

    assert calls == [["kaffe", "te"]]
    assert [execution.arguments["queries"] for execution in result.tool_executions] == [
        ["kaffe", "te"],
        ["kaffe", "te"],
    ]
    assert result.content == "kaffe: Test Kaffe — 40.00\nte: Test Te — 20.00"

    await chatbot.agent_chat("Finn kaffe og te hos Oda", agent_id="oda")
    assert calls == [["kaffe", "te"], ["kaffe", "te"]]


@pytest.mark.anyio
async def test_oda_product_search_reuses_only_identical_arguments():
    from src.chatbot import _OdaSearchRegistry
    from src.tools.registry import ToolDefinition, ToolRegistry

    calls = []

    async def product_search(queries, page):
        calls.append((list(queries), page))
        return {"products": []}

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="product_search",
        description="Synthetic product search",
        parameters={
            "type": "object",
            "properties": {
                "queries": {"type": "array", "items": {"type": "string"}},
                "page": {"type": "integer"},
            },
            "required": ["queries", "page"],
        },
        handler=product_search,
    ))
    registry = _OdaSearchRegistry(registry)

    await registry.execute("product_search", {"queries": ["kaffe"], "page": 1})
    await registry.execute("product_search", {"queries": ["kaffe"], "page": 1})
    await registry.execute("product_search", {"queries": ["kaffe"], "page": 2})

    assert calls == [(["kaffe"], 1), (["kaffe"], 2)]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "model_response",
    [
        (
            "Test Grovbrød — 1.00, Test Lettmelk — 2.00, "
            "Test Egg 12 stk — 3.00 og Oppdiktet Brød — 99.00"
        ),
        (
            "Test Grovbrød — 35.00, Test Lettmelk — 20.00, "
            "Test Egg 12 stk — 45.00 og Oppdiktet Brød — 99.00"
        ),
        (
            "brød: Test Grovbrød — 135.00\n"
            "melk: Test Lettmelk — 20.00\n"
            "egg: Test Egg 12 stk — 45.00"
        ),
    ],
)
async def test_oda_multi_product_answer_only_contains_verified_pairs(model_response):
    result, _, _, search_calls, _ = await _run_oda_grouped_product_search(
        model_response,
    )

    assert search_calls == [
        {"queries": ["brød", "melk", "egg"], "page": 1, "size": 3}
    ]
    assert result.content.splitlines() == [
        "brød: Test Grovbrød — 35.00",
        "melk: Test Lettmelk — 20.00",
        "egg: Test Egg 12 stk — 45.00",
    ]


@pytest.mark.anyio
async def test_oda_multi_product_preserves_verified_structured_response():
    response = (
        "Brød: Test Grovbrød — 35.00\n"
        "Melk: Test Lettmelk — 20.00\n"
        "Egg: Test Egg 12 stk — 45.00"
    )
    result, _, _, search_calls, _ = await _run_oda_grouped_product_search(response)

    assert result.content == response
    assert len(search_calls) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("model_choice", [True, False], ids=["modellvalg", "fallback"])
@pytest.mark.parametrize("relevant_available", [True, False], ids=["relevant-treff", "ingen-relevante"])
@pytest.mark.parametrize("multi", [True, False], ids=["flere-varer", "enkeltvare"])
@pytest.mark.parametrize(
    ("item_text", "constraints", "irrelevant", "relevant"),
    [
        (
            "sukker",
            [],
            {"id": "peach", "name": "Fersken i sukkerlake", "category": "Frukt", "price": "21.00"},
            {"id": "sugar", "name": "Hvitt sukker", "category": "Sukker", "price": "22.00"},
        ),
        (
            "kumelk",
            [],
            {"id": "cheese", "name": "Kremost med melk", "category": "Kremost", "price": "31.00"},
            {"id": "milk", "name": "Lettmelk", "category": "Melk", "price": "32.00"},
        ),
        (
            "frossen pizza",
            [],
            {"id": "dough", "name": "Fersk pizzadeig", "category": "Pizzadeig", "price": "41.00"},
            {"id": "pizza", "name": "Frossen pizza", "category": "Frossen pizza", "price": "42.00"},
        ),
        (
            "vanlig brød",
            [],
            {"id": "pita", "name": "Pitabrød", "category": "Brød", "price": "51.00"},
            {"id": "bread", "name": "Grovbrød", "category": "Brød", "price": "52.00"},
        ),
        (
            "sukker",
            ["økologisk"],
            {"id": "ordinary", "name": "Hvitt sukker", "category": "Sukker", "price": "21.00"},
            {"id": "organic", "name": "Økologisk sukker", "category": "Sukker", "price": "22.00"},
        ),
        (
            "havremelk",
            [],
            {"id": "soy", "name": "Soyadrikk med havre", "category": "Plantebaserte drikker", "price": "61.00"},
            {"id": "oat", "name": "Havredrikk", "category": "Plantebaserte drikker", "price": "62.00"},
        ),
        (
            "te",
            ["uten tilsatt sukker"],
            {"id": "sweet", "name": "Te med tilsatt sukker, uten koffein", "category": "Te", "price": "71.00"},
            {"id": "unsweetened", "name": "Te uten tilsatt sukker", "category": "Te", "price": "72.00"},
        ),
        (
            "kumelk",
            [],
            {"id": "oats", "name": "Havregryn", "category": "Frokostblanding", "price": "81.00"},
            {"id": "milk", "name": "Lettmelk", "category": "Melk", "price": "82.00"},
        ),
        (
            "havregryn",
            [],
            {"id": "oatdrink", "name": "Havredrikk", "category": "Plantebaserte drikker", "price": "91.00"},
            {"id": "oats", "name": "Havregryn", "category": "Havregryn", "price": "92.00"},
        ),
    ],
    ids=["sukker", "kumelk", "pizza", "brod", "krav", "havremelk", "uten-sukker", "melk-mot-gryn", "havregryn"],
)
async def test_oda_product_search_selects_relevant_products(
    item_text, constraints, irrelevant, relevant, model_choice, relevant_available, multi,
):
    from src.agent_loop import AgentLoop
    from src.chatbot import _is_verified_oda_response, _validate_oda_request
    from src.tools.registry import ToolDefinition, ToolRegistry

    query = " ".join([item_text] + constraints)
    queries = [query] + (["egg"] if multi else [])
    products = [irrelevant] + ([relevant] if relevant_available else [])
    groups = [{"query": query, "products": products}]
    if multi:
        groups.append({
            "query": "egg",
            "products": [{"id": "egg", "name": "Egg", "category": "Egg", "price": "10.00"}],
        })
    search_calls = []

    async def product_search(queries):
        search_calls.append(queries)
        return {"result": groups}

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="product_search",
        description="Synthetic product search",
        parameters={
            "type": "object",
            "properties": {"queries": {"type": "array", "items": {"type": "string"}}},
            "required": ["queries"],
        },
        handler=product_search,
    ))

    class FakeOdaRuntime:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    class FakeModel:
        def chat(self, *, model, messages, tools):
            if not any(message["role"] == "tool" for message in messages):
                return {"message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"function": {
                        "name": "product_search",
                        "arguments": {"queries": queries},
                    }}],
                }}
            content = (
                f"{query}: {irrelevant['name']} — {irrelevant['price']}\n"
                + ("egg: Egg — 10.00" if multi else "")
                if model_choice else "Fant produkter."
            )
            return {"message": {"role": "assistant", "content": content}}

    class FakeInterpreter:
        async def interpret(self, original_text):
            items = [{"text": item_text, "constraints": constraints}]
            if multi:
                items.append({"text": "egg", "constraints": []})
            return {"original_text": original_text, "intent": "product_search", "items": items}

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = FakeInterpreter()
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model", registry=oda_registry, chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    user_input = f"Finn {query}" + (" og egg" if multi else "") + " hos Oda"
    result = await chatbot.agent_chat(user_input, agent_id="oda")

    assert search_calls == [queries]
    assert result.tool_executions[0].result["result"][0]["products"] == products
    assert irrelevant["name"] not in result.content
    assert f"(ID: {irrelevant['id']})" not in result.content
    if multi:
        assert "egg: Egg — 10.00 (ID: egg)" in result.content
    if relevant_available:
        assert (
            f"{query}: {relevant['name']} — {relevant['price']} "
            f"(ID: {relevant['id']})"
        ) in result.content
        request = _validate_oda_request(
            await chatbot.oda_request_interpreter.interpret(user_input), user_input,
        )
        assert _is_verified_oda_response(
            result.content, queries, result.tool_executions, request.items,
        )
        forged = result.content.replace(
            f"(ID: {relevant['id']})", f"(ID: {irrelevant['id']})",
        )
        assert not _is_verified_oda_response(
            forged, queries, result.tool_executions, request.items,
        )
    else:
        assert "Manglende varegrupper" in result.content
        assert query in result.content


@pytest.mark.anyio
async def test_oda_multi_product_response_gets_one_followup_for_missing_group():
    import json

    result, _, oda_result, search_calls, model_calls = (
        await _run_oda_grouped_product_search(
            "Jeg anbefaler Test Grovbrød til brød og Test Egg 12 stk til egg.",
            repair_response=(
                "Jeg anbefaler Test Grovbrød til brød, "
                "Test Lettmelk til melk og Test Egg 12 stk til egg."
            ),
        )
    )

    assert search_calls == [
        {"queries": ["brød", "melk", "egg"], "page": 1, "size": 3}
    ]
    assert len(model_calls) == 3
    assert any(
        message["role"] == "tool"
        and json.loads(message["content"]) == oda_result
        for message in model_calls[2]
    )
    assert any(
        message["role"] == "system"
        and "omitted requested product groups: melk." in message["content"]
        for message in model_calls[2]
    )
    assert "Test Grovbrød" in result.content
    assert "Test Lettmelk" in result.content
    assert "Test Egg 12 stk" in result.content


def test_missing_product_groups_checks_available_names_case_insensitively():
    from src.chatbot import _missing_product_groups

    executions = [
        AgentToolExecution(
            name="product_search",
            arguments={},
            result={
                "result": [
                    {"query": "brød", "products": [{"name": "Test Grovbrød"}]},
                    {"query": "melk", "products": [{"name": ""}, {"name": "Test Lettmelk"}]},
                    {"query": "egg", "products": []},
                ]
            },
        )
    ]

    assert _missing_product_groups(
        "Brød: Jeg velger TEST GROVBRØD.\nEgg: Ingen resultater.",
        executions,
    ) == ["melk"]


async def _run_oda_grouped_product_search(model_response, repair_response=None):
    import json
    from copy import deepcopy

    from src.agent_loop import AgentLoop
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS
    from src.oda_tools import create_oda_tool_registry

    tool_messages = []
    search_calls = []
    model_calls = []
    oda_result = {
        "result": [
            {
                "query": "brød",
                "has_more": False,
                "products": [{"name": "Test Grovbrød", "price": "35.00"}],
            },
            {
                "query": "melk",
                "has_more": False,
                "products": [{"name": "Test Lettmelk", "price": "20.00"}],
            },
            {
                "query": "egg",
                "has_more": False,
                "products": [{"name": "Test Egg 12 stk", "price": "45.00"}],
            },
        ]
    }

    class FakeOdaClient:
        async def call_tool(self, name, arguments):
            assert name == "product_search"
            assert arguments["queries"] == ["brød", "melk", "egg"]
            search_calls.append(arguments)
            return oda_result

    tool_definitions = []
    for tool_name in sorted(ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS):
        if tool_name == "product_search":
            schema = {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "queries": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                        "maxItems": 10,
                    },
                    "page": {"type": "integer"},
                    "size": {"type": "integer"},
                },
                "required": ["queries"],
            }
        else:
            schema = {"type": "object", "additionalProperties": False, "properties": {}}
        tool_definitions.append({
            "name": tool_name,
            "description": f"Fake definition for {tool_name}.",
            "input_schema": schema,
        })

    registry = create_oda_tool_registry(
        client=FakeOdaClient(),
        tool_definitions=tool_definitions,
    )

    class FakeOdaRuntime:
        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            pass

    class FakeModel:
        def __init__(self):
            self.calls = 0

        def chat(self, *, model, messages, tools):
            self.calls += 1
            model_calls.append(deepcopy(messages))
            if self.calls == 1:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "function": {
                                "name": "product_search",
                                "arguments": {
                                    "queries": ["brød", "melk", "egg"],
                                    "page": 1,
                                    "size": 3,
                                },
                            }
                        }],
                    }
                }

            tool_message = next(
                message for message in reversed(messages)
                if message["role"] == "tool"
            )
            tool_messages.append(json.loads(tool_message["content"]))
            content = model_response
            if self.calls > 2 and repair_response is not None:
                content = repair_response
            return {"message": {"role": "assistant", "content": content}}

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = _fake_oda_interpreter("brød", "melk", "egg")
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(
        (
            "Jeg trenger brød, melk og egg. "
            "Finn passende alternativer på Oda med pris, "
            "og foreslå ett alternativ for hver vare."
        ),
        agent_id="oda",
    )

    return result, tool_messages, oda_result, search_calls, model_calls


@pytest.mark.anyio
async def test_oda_agent_covers_product_groups_and_reports_missing_results():
    import json
    from copy import deepcopy

    from src.agent_loop import AgentLoop
    from src.chatbot import Chatbot
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS
    from src.oda_tools import create_oda_tool_registry

    user_message = (
        "Finn brød, melk og egg hos Oda. "
        "Vis produktnavn og pris for hver varegruppe."
    )
    product_results = [
        {
            "query": "brød",
            "products": [{"name": "Test Grovbrød", "price": "35.00"}],
        },
        {
            "query": "melk",
            "products": [{"name": "Test Lettmelk", "price": "20.00"}],
        },
        {"query": "egg", "products": []},
    ]
    search_queries = []
    model_calls = []

    class FakeOdaClient:
        async def call_tool(self, name, arguments):
            assert name == "product_search"
            queries = arguments["queries"]
            search_queries.extend(queries)
            return {
                "result": [
                    group
                    for group in product_results
                    if group["query"] in queries
                ]
            }

    definitions = []
    for name in sorted(ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS):
        if name == "product_search":
            schema = {
                "type": "object",
                "properties": {
                    "queries": {
                        "type": "array",
                        "items": {"type": "string"},
                    }
                },
                "required": ["queries"],
                "additionalProperties": False,
            }
        else:
            schema = {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            }
        definitions.append({
            "name": name,
            "description": f"Fake definition for {name}.",
            "input_schema": schema,
        })

    registry = create_oda_tool_registry(
        client=FakeOdaClient(),
        tool_definitions=definitions,
    )

    class FakeOdaRuntime:
        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    class FakeModel:
        def __init__(self):
            self.calls = 0

        def chat(self, *, model, messages, tools):
            self.calls += 1
            model_calls.append(deepcopy(messages))
            if self.calls == 1:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "function": {
                                "name": "product_search",
                                "arguments": {"queries": ["brød"]},
                            }
                        }],
                    }
                }

            if self.calls < 4:
                return {
                    "message": {
                        "role": "assistant",
                        "content": (
                            "Brød: Test Lettmelk — 20.00\n"
                            "Melk: Ingen resultater\n"
                            "Egg: Ingen resultater"
                        ),
                    }
                }

            return {
                "message": {
                    "role": "assistant",
                    "content": (
                        "Brød: Test Grovbrød — 35.00\n"
                        "Melk: Test Lettmelk — 20.00\n"
                        "Egg: Ingen resultater."
                    ),
                }
            }

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = _fake_oda_interpreter("brød", "melk", "egg")
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(user_message, agent_id="oda")

    assert search_queries == ["brød", "melk", "egg"]
    assert len(model_calls) == 4
    model_search_groups = {
        group["query"]
        for message in model_calls[2]
        if message.get("role") == "tool"
        and message.get("tool_name") == "product_search"
        for group in json.loads(message["content"]).get("result", [])
    }
    assert model_search_groups == {"brød", "melk", "egg"}
    assert any(
        message.get("role") == "system"
        and "requested group has no results" in message["content"]
        for message in model_calls[0]
    )
    assert "Brød: Test Grovbrød — 35.00" in result.content
    assert "Melk: Test Lettmelk — 20.00" in result.content
    assert "Egg: Ingen resultater." in result.content
    assert "Brød: Test Lettmelk" not in result.content
    assert "Melk: Test Grovbrød" not in result.content
    assert any(
        message.get("role") == "system"
        and "For groups with no results, state that explicitly."
        in message["content"]
        for message in model_calls[3]
    )


@pytest.mark.anyio
async def test_oda_agent_preserves_all_product_search_result_groups():
    _, tool_messages, oda_result, _, _ = await _run_oda_grouped_product_search(
        "Oda response"
    )

    assert tool_messages
    assert all(
        tool_message == oda_result
        for tool_message in tool_messages
    )
    groups = tool_messages[0]["result"]
    assert [group["query"] for group in groups] == [
        "brød",
        "melk",
        "egg",
    ]


@pytest.mark.anyio
async def test_oda_agent_handles_multiple_product_searches():
    import json

    from src.agent_loop import AgentLoop
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS
    from src.oda_tools import create_oda_tool_registry

    user_message = (
        "Jeg trenger melk, egg og brød. "
        "Finn passende alternativer på Oda med pris, "
        "og foreslå ett alternativ for hver vare."
    )
    products = {
        "melk": [{"name": "Test Lettmelk", "price": 20.0}],
        "egg": [{"name": "Test Egg 12 stk", "price": 45.0}],
        "brød": [{"name": "Test Grovbrød", "price": 35.0}],
    }
    product_search_queries = []

    class FakeOdaClient:
        async def call_tool(self, name, arguments):
            assert name == "product_search"
            product_search_queries.extend(arguments["queries"])
            return {"products": [
                product
                for query in arguments["queries"]
                for product in products[query]
            ]}

    tool_definitions = []
    for tool_name in sorted(ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS):
        if tool_name == "product_search":
            schema = {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "queries": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                        "maxItems": 10,
                    },
                },
                "required": ["queries"],
            }
        else:
            schema = {"type": "object", "additionalProperties": False, "properties": {}}
        tool_definitions.append({
            "name": tool_name,
            "description": f"Fake definition for {tool_name}.",
            "input_schema": schema,
        })

    registry = create_oda_tool_registry(
        client=FakeOdaClient(),
        tool_definitions=tool_definitions,
    )

    class FakeOdaRuntime:
        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            pass

    class FakeModel:
        def chat(self, *, model, messages, tools):
            tool_messages = [
                message for message in messages
                if message["role"] == "tool"
            ]
            if len(tool_messages) < len(products):
                query = list(products)[len(tool_messages)]
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "function": {
                                "name": "product_search",
                                "arguments": {"queries": [query]},
                            },
                        }],
                    },
                }

            names = [
                json.loads(message["content"])["products"][0]["name"]
                for message in tool_messages
            ]
            return {"message": {"role": "assistant", "content": ", ".join(names)}}

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = _fake_oda_interpreter("melk", "egg", "brød")
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(user_message, agent_id="oda")

    assert product_search_queries == ["melk", "egg", "brød"]
    assert "Test Lettmelk" in result.content
    assert "Test Egg 12 stk" in result.content
    assert "Test Grovbrød" in result.content


@pytest.mark.anyio
async def test_oda_agent_blocks_cart_write_without_approval():
    from src.agent_loop import AgentLoop, AgentPermissionError
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS
    from src.oda_tools import create_oda_tool_registry

    client_calls = []
    events = []

    class FakeOdaClient:
        async def call_tool(self, name, arguments):
            client_calls.append((name, arguments))
            raise AssertionError("Oda client must not be called without write approval")

    manipulate_cart_schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "operations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "quantity": {"type": "integer"},
                        "productId": {
                            "anyOf": [{"type": "integer"}, {"type": "null"}],
                        },
                    },
                    "required": ["quantity"],
                },
            },
            "intent": {"type": "string", "maxLength": 300},
        },
        "required": ["operations"],
    }

    tool_definitions = [{
        "name": tool_name,
        "description": f"Fake definition for {tool_name}.",
        "input_schema": (
            manipulate_cart_schema
            if tool_name == "manipulate_cart"
            else {"type": "object", "additionalProperties": False, "properties": {}}
        ),
    } for tool_name in sorted(ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS)]

    registry = create_oda_tool_registry(
        client=FakeOdaClient(),
        tool_definitions=tool_definitions,
    )

    class FakeOdaRuntime:
        async def __aenter__(self):
            events.append("runtime.enter")
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            events.append("runtime.exit")

    class FakeModel:
        def chat(self, *, model, messages, tools):
            return {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "function": {
                            "name": "manipulate_cart",
                            "arguments": {
                                "operations": [{"quantity": 1, "productId": 123}],
                                "intent": "wants to add a test product",
                            },
                        },
                    }],
                },
            }

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = _fake_oda_interpreter(intent="other")
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    with pytest.raises(AgentPermissionError):
        await chatbot.agent_chat("Legg testproduktet i Oda-handlekurven", agent_id="oda")

    assert client_calls == []
    assert events == ["runtime.enter", "runtime.exit"]


@pytest.mark.anyio
async def test_agent_chat_routes_job_agent_without_project_loop():
    from src.agent_loop import AgentLoopResult
    from src.chatbot import (
        Chatbot,
        PROJECT_AGENT_INSTRUCTIONS,
    )

    observed = {}

    class FakeAgentLoop:
        async def run(self, messages):
            observed["messages"] = messages

            return AgentLoopResult(
                content="JobAgent response",
                messages=messages,
                tool_executions=[],
                rounds=1,
            )

    chatbot = object.__new__(Chatbot)

    chatbot.agent_loop = FakeAgentLoop()
    chatbot.job_agent_loop = FakeAgentLoop()
    chatbot.project_agent_loops = {}

    chatbot._begin_chat_turn = (
        lambda user_input, *, agent_id=None: [
            {
                "role": "user",
                "content": user_input,
            }
        ]
    )

    chatbot._apply_temporal_consistency = (
        lambda content: content
    )

    chatbot._save_assistant_message = (
        lambda content: None
    )

    result = await chatbot.agent_chat(
        "Finn relevante jobber",
        agent_id="job-agent",
    )

    assert result.content == "JobAgent response"

    assert observed["messages"][1] == {
        "role": "system",
        "content": PROJECT_AGENT_INSTRUCTIONS[
            "job-agent"
        ],
    }

    assert "job-agent" not in chatbot.project_agent_loops


@pytest.mark.anyio
async def test_job_agent_receives_personal_job_database_instruction():
    observed = {}

    class FakeLoop:
        async def run(
            self,
            messages,
            *,
            allowed_tools=None,
        ):
            observed["messages"] = messages
            return AgentLoopResult(
                content="Stillingen finnes ikke i jobbdatabasen.",
                messages=messages,
                tool_executions=[],
                rounds=1,
            )

    chatbot = object.__new__(Chatbot)
    chatbot.agent_loop = FakeLoop()
    chatbot.job_agent_loop = chatbot.agent_loop
    chatbot.project_agent_loops = {}
    chatbot._begin_chat_turn = (
        lambda user_input, *, agent_id=None: [
            {"role": "user", "content": user_input}
        ]
    )
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    await chatbot.agent_chat(
        (
            "Finn Fullstackutvikler hos Oslo universitetssykehus "
            "og sjekk om den allerede finnes i jobbdatabasen"
        ),
        agent_id="job-agent",
    )

    instruction = observed["messages"][1]["content"]
    assert (
        "Jobbdatabasen er brukerens personlige database. Ikke påstå at "
        "jobber blir synlige for andre kandidater eller fulgt opp av et team "
        "når de legges til der."
    ) in instruction


@pytest.mark.anyio
async def test_job_agent_chat_uses_candidate_profile_for_cv_job_search(
    monkeypatch,
    tmp_path,
):
    import json

    import src.tools.job_agent_tool as job_tool_module
    from src.agent_loop import AgentLoop
    from src.tools import create_job_agent_tool_registry

    user_request = "Kan du finne nye stillinger for meg basert på CV?"
    fake_cv_text = "Fake CV text mentioning Python and SQL."
    fake_profile = {
        "skills": {
            "Python": {
                "status": "documented",
                "evidence": ["Fake CV evidence for Python."],
            },
        },
    }
    configured_cv_path = tmp_path / "fake-candidate.docx"
    cv_reads = []
    profile_inputs = []

    def fake_read_cv_text(cv_path):
        cv_reads.append(cv_path)
        return fake_cv_text

    def fake_build_candidate_profile(cv_text, skills):
        profile_inputs.append(
            {
                "cv_text": cv_text,
                "skills": skills,
            }
        )
        return fake_profile

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        str(configured_cv_path),
    )
    monkeypatch.setattr(
        job_tool_module,
        "read_cv_text",
        fake_read_cv_text,
    )
    monkeypatch.setattr(
        job_tool_module,
        "build_candidate_profile",
        fake_build_candidate_profile,
    )

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "fake-jobs.db",
        search_service=object(),
    )

    class FakeModel:
        def __init__(self):
            self.offered_tools = []
            self.messages_after_profile = None
            self.calls = 0

        def chat(self, *, model, messages, tools):
            self.calls += 1
            self.offered_tools.append(
                [
                    tool["function"]["name"]
                    for tool in tools
                ]
            )

            if self.calls == 1:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "job_get_candidate_profile",
                                    "arguments": {
                                        "skills": [
                                            "Python",
                                            "SQL",
                                        ],
                                    },
                                },
                            },
                        ],
                    },
                }

            self.messages_after_profile = [
                dict(message)
                for message in messages
            ]
            return {
                "message": {
                    "role": "assistant",
                    "content": "Jeg bruker CV-profilen til å finne relevante stillinger.",
                },
            }

    model = FakeModel()
    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )
    chatbot = object.__new__(Chatbot)
    chatbot.agent_loop = loop
    chatbot.job_agent_loop = loop
    chatbot.project_agent_loops = {}
    chatbot._begin_chat_turn = (
        lambda user_input, *, agent_id=None: [
            {
                "role": "user",
                "content": user_input,
            },
        ]
    )
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(
        user_request,
        agent_id="job-agent",
    )

    assert "job_get_candidate_profile" in model.offered_tools[0]
    assert [
        execution.name
        for execution in result.tool_executions
    ] == ["job_get_candidate_profile"]
    assert cv_reads == [configured_cv_path]
    assert profile_inputs == [
        {
            "cv_text": fake_cv_text,
            "skills": [
                "Python",
                "SQL",
            ],
        },
    ]
    assert any(
        message["role"] == "tool"
        and message["tool_name"] == "job_get_candidate_profile"
        and json.loads(message["content"]) == fake_profile
        for message in model.messages_after_profile
    )


@pytest.mark.anyio
async def test_job_agent_uses_candidate_profile_to_formulate_job_search(
    monkeypatch,
    tmp_path,
):
    import json

    import src.tools.job_agent_tool as job_tool_module
    from src.agent_loop import AgentLoop
    from src.tools import create_job_agent_tool_registry
    from src.web_search import WebSearchResult

    fake_profile = {
        "skills": {
            "C#": {
                "status": "documented",
            },
            "ASP.NET": {
                "status": "documented",
            },
            "SQL": {
                "status": "documented",
            },
        },
    }

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        str(tmp_path / "fake-candidate.docx"),
    )
    monkeypatch.setattr(
        job_tool_module,
        "read_cv_text",
        lambda cv_path: "Fake CV text.",
    )
    monkeypatch.setattr(
        job_tool_module,
        "build_candidate_profile",
        lambda cv_text, skills: fake_profile,
    )

    class FakeSearchService:
        def __init__(self):
            self.queries = []

        def search(self, query, time_range=None):
            self.queries.append(query)
            return [
                WebSearchResult(
                    title="C# developer - arbeidsplassen.no",
                    url=(
                        "https://arbeidsplassen.nav.no/stillinger/"
                        "stilling/42beab7f-afb3-49f9-9b9d-e02cac2bb232"
                    ),
                    content="Fake job result.",
                ),
            ]

    search_service = FakeSearchService()
    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "fake-jobs.db",
        search_service=search_service,
    )

    class FakeModel:
        def __init__(self):
            self.calls = 0
            self.profile_before_job_search = None
            self.search_arguments = None

        def chat(self, *, model, messages, tools):
            self.calls += 1

            if self.calls == 1:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "job_get_candidate_profile",
                                    "arguments": {},
                                },
                            },
                        ],
                    },
                }

            if self.calls == 2:
                profile_message = next(
                    message
                    for message in messages
                    if (
                        message["role"] == "tool"
                        and message["tool_name"]
                        == "job_get_candidate_profile"
                    )
                )
                self.profile_before_job_search = json.loads(
                    profile_message["content"]
                )
                distinctive_skill = next(
                    skill
                    for skill, evidence in (
                        self.profile_before_job_search["skills"].items()
                    )
                    if evidence["status"] == "documented"
                )
                self.search_arguments = {
                    "query": f"{distinctive_skill} stillinger",
                }
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "web_search",
                                    "arguments": self.search_arguments,
                                },
                            },
                        ],
                    },
                }

            return {
                "message": {
                    "role": "assistant",
                    "content": "Fant en relevant stilling.",
                },
            }

    model = FakeModel()
    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )
    chatbot = object.__new__(Chatbot)
    chatbot.agent_loop = loop
    chatbot.job_agent_loop = loop
    chatbot.project_agent_loops = {}
    chatbot._begin_chat_turn = (
        lambda user_input, *, agent_id=None: [
            {
                "role": "user",
                "content": user_input,
            },
        ]
    )
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(
        "Kan du finne nye stillinger for meg basert på CV?",
        agent_id="job-agent",
    )

    assert model.profile_before_job_search == fake_profile
    assert [
        execution.name
        for execution in result.tool_executions
    ] == [
        "job_get_candidate_profile",
        "web_search",
    ]
    assert model.search_arguments == {
        "query": "C# stillinger",
    }
    assert search_service.queries == [
        "C# stillinger",
    ]
    assert any(
        skill in model.search_arguments["query"]
        for skill, evidence in fake_profile["skills"].items()
        if evidence["status"] == "documented"
    )
    assert all(
        execution.name != "job_find_advertisement"
        for execution in result.tool_executions
    )


@pytest.mark.anyio
async def test_job_agent_uses_profile_before_open_ended_web_search():
    import json

    from src.agent_loop import AgentLoop
    from src.tools.registry import ToolDefinition, ToolRegistry

    fake_profile = {
        "skills": {
            "C#": {
                "status": "documented",
            },
            "ASP.NET": {
                "status": "documented",
            },
            "SQL": {
                "status": "documented",
            },
        },
    }
    tool_calls = []

    def get_candidate_profile():
        tool_calls.append(("job_get_candidate_profile", {}))
        return fake_profile

    def web_search(query):
        tool_calls.append(("web_search", {"query": query}))
        return {
            "query": query,
            "results": [],
        }

    def find_advertisement(position, company):
        tool_calls.append(
            (
                "job_find_advertisement",
                {
                    "position": position,
                    "company": company,
                },
            )
        )
        return {}

    registry = ToolRegistry()
    registry.register(
        ToolDefinition(
            name="job_get_candidate_profile",
            description="Return a fake candidate skill profile.",
            parameters={
                "type": "object",
                "additionalProperties": False,
                "properties": {},
            },
            handler=get_candidate_profile,
            read_only=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="web_search",
            description="Return fake web search results.",
            parameters={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "query": {
                        "type": "string",
                    },
                },
                "required": ["query"],
            },
            handler=web_search,
            read_only=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="job_find_advertisement",
            description="Return a fake specific-advertisement result.",
            parameters={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "position": {
                        "type": "string",
                    },
                    "company": {
                        "type": "string",
                    },
                },
                "required": ["position", "company"],
            },
            handler=find_advertisement,
            read_only=True,
        )
    )

    class FakeModel:
        def __init__(self):
            self.calls = 0
            self.search_arguments = None
            self.profile_reached_before_search = False

        def chat(self, *, model, messages, tools):
            self.calls += 1
            instruction = next(
                message["content"]
                for message in messages
                if message["role"] == "system"
            )

            if self.calls == 1:
                if "job_get_candidate_profile" in instruction:
                    name = "job_get_candidate_profile"
                    arguments = {}
                else:
                    name = "web_search"
                    arguments = {
                        "query": "nye stillinger basert på CV-en min",
                    }
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": name,
                                    "arguments": arguments,
                                },
                            },
                        ],
                    },
                }

            if self.calls == 2 and tool_calls[-1][0] == (
                "job_get_candidate_profile"
            ):
                profile_message = next(
                    message
                    for message in messages
                    if (
                        message["role"] == "tool"
                        and message["tool_name"]
                        == "job_get_candidate_profile"
                    )
                )
                profile = json.loads(profile_message["content"])
                self.profile_reached_before_search = profile == fake_profile
                skill = next(iter(profile["skills"]))
                self.search_arguments = {
                    "query": f"{skill} stillinger",
                }
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "web_search",
                                    "arguments": self.search_arguments,
                                },
                            },
                        ],
                    },
                }

            return {
                "message": {
                    "role": "assistant",
                    "content": "Her er relevante stillinger.",
                },
            }

    model = FakeModel()
    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )
    chatbot = object.__new__(Chatbot)
    chatbot.agent_loop = loop
    chatbot.job_agent_loop = loop
    chatbot.project_agent_loops = {}
    chatbot._begin_chat_turn = (
        lambda user_input, *, agent_id=None: [
            {
                "role": "user",
                "content": user_input,
            },
        ]
    )
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(
        "Finn nye stillinger basert på CV-en min",
        agent_id="job-agent",
    )

    actual_tool_sequence = [
        execution.name
        for execution in result.tool_executions
    ]
    expected_tool_sequence = [
        "job_get_candidate_profile",
        "web_search",
    ]
    assert actual_tool_sequence == expected_tool_sequence, (
        f"Expected profile-first search; actual calls were "
        f"{actual_tool_sequence} with arguments {tool_calls}."
    )
    assert model.profile_reached_before_search is True
    assert any(
        skill in model.search_arguments["query"]
        for skill in fake_profile["skills"]
    )
    assert "job_find_advertisement" not in actual_tool_sequence


@pytest.mark.anyio
async def test_job_agent_result_content_reflects_verified_discovery():
    preferred_url = (
        "https://arbeidsplassen.nav.no/stillinger/stilling/"
        "42beab7f-afb3-49f9-9b9d-e02cac2bb232"
    )

    class FakeLoop:
        async def run(self, messages, *, allowed_tools=None):
            return AgentLoopResult(
                content=(
                    'Det finnes ingen treff på "Fullstackutvikler" '
                    "hos Oslo universitetssykehus i jobbdatabasen. "
                    "Vil du at jeg søker etter den oppdaterte "
                    "jobbannonsen på nettet?"
                ),
                messages=messages,
                tool_executions=[
                    AgentToolExecution(
                        name="job_find_existing",
                        arguments={
                            "position": "Fullstackutvikler",
                            "company": "Oslo universitetssykehus",
                        },
                        result={"jobs": []},
                    )
                ],
                rounds=2,
            )

        async def execute_tool(self, name, arguments):
            if name == "job_find_advertisement":
                return {
                    "query": "Fullstackutvikler Oslo universitetssykehus",
                    "preferred": {
                        "title": "Fullstackutvikler",
                        "url": preferred_url,
                        "content": "Preferred OUS ad",
                    },
                    "alternatives": [],
                }
            if name == "job_verify_advertisement":
                return {
                    "verified": True,
                    "job_ad": {
                        "title": "Fullstackutvikler",
                        "url": preferred_url,
                    },
                }
            raise AssertionError(f"Unexpected tool call: {name}")

    chatbot = object.__new__(Chatbot)
    chatbot.agent_loop = FakeLoop()
    chatbot.job_agent_loop = chatbot.agent_loop
    chatbot.project_agent_loops = {}
    chatbot._begin_chat_turn = (
        lambda user_input, *, agent_id=None: [
            {"role": "user", "content": user_input}
        ]
    )
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(
        (
            "Finn Fullstackutvikler hos Oslo universitetssykehus "
            "og sjekk om den allerede finnes i jobbdatabasen"
        ),
        agent_id="job-agent",
    )

    assert preferred_url in result.content
    assert "Vil du at jeg søker" not in result.content


@pytest.mark.anyio
async def test_job_agent_uses_verified_preferred_ad_without_active_field():
    preferred_url = (
        "https://arbeidsplassen.nav.no/stillinger/stilling/"
        "42beab7f-afb3-49f9-9b9d-e02cac2bb232"
    )
    execute_calls = []

    class FakeLoop:
        async def run(self, messages, *, allowed_tools=None):
            return AgentLoopResult(
                content="Ingen treff i jobbdatabasen.",
                messages=messages,
                tool_executions=[
                    AgentToolExecution(
                        name="job_find_existing",
                        arguments={
                            "position": "Fullstackutvikler",
                            "company": "Oslo universitetssykehus",
                        },
                        result={"jobs": []},
                    )
                ],
                rounds=1,
            )

        async def execute_tool(self, name, arguments):
            execute_calls.append(
                {"name": name, "arguments": arguments}
            )
            if name == "job_find_advertisement":
                return {
                    "preferred": {
                        "title": "Fullstackutvikler",
                        "url": preferred_url,
                        "content": "Preferred OUS ad",
                    },
                    "alternatives": [],
                }
            if name == "job_verify_advertisement":
                return {
                    "verified": True,
                    "url": preferred_url,
                    "job_ad": {
                        "title": "Fullstackutvikler",
                        "company": "Oslo universitetssykehus",
                        "url": preferred_url,
                    },
                }
            raise AssertionError(f"Unexpected tool call: {name}")

    chatbot = object.__new__(Chatbot)
    chatbot.agent_loop = FakeLoop()
    chatbot.job_agent_loop = chatbot.agent_loop
    chatbot.project_agent_loops = {}
    chatbot._begin_chat_turn = (
        lambda user_input, *, agent_id=None: [
            {"role": "user", "content": user_input}
        ]
    )
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(
        (
            "Finn Fullstackutvikler hos Oslo universitetssykehus "
            "og sjekk om den allerede finnes i jobbdatabasen"
        ),
        agent_id="job-agent",
    )

    assert execute_calls == [
        {
            "name": "job_find_advertisement",
            "arguments": {
                "position": "Fullstackutvikler",
                "company": "Oslo universitetssykehus",
            },
        },
        {
            "name": "job_verify_advertisement",
            "arguments": {"url": preferred_url},
        },
    ]
    assert "Fullstackutvikler" in result.content
    assert "Oslo universitetssykehus" in result.content
    assert preferred_url in result.content


@pytest.mark.anyio
async def test_job_agent_uses_deterministic_discovery_fallback_after_empty_lookup():
    preferred_url = (
        "https://arbeidsplassen.nav.no/stillinger/stilling/"
        "42beab7f-afb3-49f9-9b9d-e02cac2bb232"
    )
    alternative_url = (
        "https://arbeidsplassen.nav.no/stillinger/stilling/"
        "d9236053-10a1-4014-9287-c5e55f69c9c3"
    )

    run_calls = []
    execute_calls = []

    class FakeLoop:
        async def run(
            self,
            messages,
            *,
            allowed_tools=None,
        ):
            run_calls.append(
                {
                    "messages": messages,
                    "allowed_tools": allowed_tools,
                }
            )

            return AgentLoopResult(
                content=(
                    'Jobben "Fullstackutvikler" hos Oslo universitetssykehus '
                    "finnes ikke i din jobbdatabase. "
                    "Vil du søke etter annonsen på nettet?"
                ),
                messages=messages,
                tool_executions=[
                    AgentToolExecution(
                        name="job_find_existing",
                        arguments={
                            "position": "Fullstackutvikler",
                            "company": "Oslo universitetssykehus",
                        },
                        result={"jobs": []},
                    )
                ],
                rounds=1,
            )

        async def execute_tool(
            self,
            name,
            arguments,
        ):
            execute_calls.append(
                {
                    "name": name,
                    "arguments": arguments,
                }
            )

            if name == "job_find_advertisement":
                return {
                    "query": "Fullstackutvikler Oslo universitetssykehus",
                    "preferred": {
                        "title": "Fullstackutvikler",
                        "url": preferred_url,
                        "content": "Preferred OUS ad",
                    },
                    "alternatives": [
                        {
                            "title": "Fullstackutvikler (ingeniør)",
                            "url": alternative_url,
                            "content": "Alternative OUS ad",
                        }
                    ],
                }

            if name == "job_verify_advertisement":
                return {
                    "verified": True,
                    "active": True,
                    "job_ad": {
                        "title": "Fullstackutvikler",
                        "url": arguments["url"],
                    },
                }

            raise AssertionError(f"Unexpected tool call: {name}")

    chatbot = object.__new__(Chatbot)
    chatbot.agent_loop = FakeLoop()
    chatbot.job_agent_loop = chatbot.agent_loop
    chatbot.project_agent_loops = {}
    chatbot._begin_chat_turn = (
        lambda user_input, *, agent_id=None: [
            {"role": "user", "content": user_input}
        ]
    )
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(
        (
            "Finn Fullstackutvikler hos Oslo universitetssykehus "
            "og sjekk om den allerede finnes i jobbdatabasen"
        ),
        agent_id="job-agent",
    )

    assert len(run_calls) == 1
    assert execute_calls == [
        {
            "name": "job_find_advertisement",
            "arguments": {
                "position": "Fullstackutvikler",
                "company": "Oslo universitetssykehus",
            },
        },
        {
            "name": "job_verify_advertisement",
            "arguments": {"url": preferred_url},
        },
    ]
    assert result.content == (
        "Fant og verifiserte stillingsannonsen "
        "Fullstackutvikler hos Oslo universitetssykehus: "
        f"{preferred_url}"
    )


@pytest.mark.anyio
async def test_job_agent_continues_ad_discovery_after_empty_database_lookup():
    from src.agent_loop import (
        AgentLoopResult,
        AgentToolExecution,
    )
    from src.chatbot import Chatbot

    calls = []
    execute_calls = []

    class FakeLoop:
        async def run(
            self,
            messages,
            *,
            allowed_tools=None,
        ):
            calls.append(
                {
                    "messages": messages,
                    "allowed_tools": allowed_tools,
                }
            )

            return AgentLoopResult(
                content=(
                    "Ingen treff i jobbdatabasen. "
                    "Vil du at jeg søker etter annonsen?"
                ),
                messages=messages,
                tool_executions=[
                    AgentToolExecution(
                        name="job_find_existing",
                        arguments={
                            "position": "Fullstackutvikler",
                            "company": "Oslo universitetssykehus",
                        },
                        result={"jobs": []},
                    )
                ],
                rounds=2,
            )

        async def execute_tool(self, name, arguments):
            execute_calls.append((name, arguments))
            if name == "job_find_advertisement":
                return {
                    "preferred": {
                        "url": (
                            "https://arbeidsplassen.nav.no/"
                            "stillinger/stilling/"
                            "42beab7f-afb3-49f9-9b9d-e02cac2bb232"
                        )
                    },
                    "alternatives": [],
                }
            if name == "job_verify_advertisement":
                return {"verified": True, "active": True}
            raise AssertionError(f"Unexpected tool: {name}")

    chatbot = object.__new__(Chatbot)

    chatbot.agent_loop = FakeLoop()
    chatbot.job_agent_loop = FakeLoop()
    chatbot.project_agent_loops = {}

    chatbot._begin_chat_turn = (
        lambda user_input, *, agent_id=None: [
            {
                "role": "user",
                "content": user_input,
            }
        ]
    )

    chatbot._apply_temporal_consistency = (
        lambda content: content
    )
    chatbot._save_assistant_message = (
        lambda content: None
    )

    result = await chatbot.agent_chat(
        (
            "Finn Fullstackutvikler hos Oslo universitetssykehus "
            "og sjekk om den allerede finnes i jobbdatabasen"
        ),
        agent_id="job-agent",
    )

    assert len(calls) == 1
    assert [name for name, _ in execute_calls] == [
        "job_find_advertisement",
        "job_verify_advertisement",
    ]

    assert [
        execution.name
        for execution in result.tool_executions
    ] == [
        "job_find_existing",
        "job_find_advertisement",
        "job_verify_advertisement",
    ]

    assert (
        result.tool_executions[1]
        .result["preferred"]["url"]
        .endswith("42beab7f-afb3-49f9-9b9d-e02cac2bb232")
    )


@pytest.mark.anyio
async def test_job_agent_falls_back_to_ad_discovery_after_unsuccessful_web_lookup():
    calls = []
    execute_calls = []

    class FakeLoop:
        async def run(self, messages, *, allowed_tools=None):
            calls.append({
                "messages": messages,
                "allowed_tools": allowed_tools,
            })

            return AgentLoopResult(
                content="Fant informasjon om sykehuset, men ikke stillingsannonsen.",
                messages=messages,
                tool_executions=[
                    AgentToolExecution(
                        name="job_find_existing",
                        arguments={
                            "position": "Fullstackutvikler",
                            "company": "Oslo universitetssykehus",
                        },
                        result={"jobs": []},
                    ),
                    AgentToolExecution(
                        name="web_search",
                        arguments={
                            "query": "Fullstackutvikler Oslo universitetssykehus",
                        },
                        result={"results": [{"url": "https://example.test/ous"}]},
                    ),
                    AgentToolExecution(
                        name="ego_read_page",
                        arguments={"url": "https://example.test/ous"},
                        result={"snapshot": "Generell informasjon om sykehuset."},
                    ),
                ],
                rounds=4,
            )

        async def execute_tool(self, name, arguments):
            execute_calls.append((name, arguments))
            if name == "job_find_advertisement":
                return {
                    "preferred": {
                        "url": (
                            "https://arbeidsplassen.nav.no/"
                            "stillinger/stilling/"
                            "42beab7f-afb3-49f9-9b9d-e02cac2bb232"
                        )
                    },
                    "alternatives": [],
                }
            if name == "job_verify_advertisement":
                return {"verified": True, "active": True}
            raise AssertionError(f"Unexpected tool: {name}")

    chatbot = object.__new__(Chatbot)
    chatbot.agent_loop = FakeLoop()
    chatbot.job_agent_loop = FakeLoop()
    chatbot.project_agent_loops = {}
    chatbot._begin_chat_turn = (
        lambda user_input, *, agent_id=None: [
            {"role": "user", "content": user_input}
        ]
    )
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(
        (
            "Finn Fullstackutvikler hos Oslo universitetssykehus "
            "og sjekk om den allerede finnes i jobbdatabasen"
        ),
        agent_id="job-agent",
    )

    assert len(calls) == 1
    assert [name for name, _ in execute_calls] == [
        "job_find_advertisement",
        "job_verify_advertisement",
    ]
    assert [
        execution.name
        for execution in result.tool_executions
    ] == [
        "job_find_existing",
        "web_search",
        "ego_read_page",
        "job_find_advertisement",
        "job_verify_advertisement",
    ]
    assert (
        result.tool_executions[-2]
        .result["preferred"]["url"]
        .endswith("42beab7f-afb3-49f9-9b9d-e02cac2bb232")
    )


@pytest.mark.anyio
async def test_job_agent_fallback_reads_preferred_advertisement(
    monkeypatch,
    tmp_path,
):
    import sqlite3

    import src.tools as tools
    from src.agent_loop import AgentLoop
    from src.tools.job_agent_tool import create_job_verify_advertisement_tool
    from src.web_search import WebSearchResult

    preferred_url = (
        "https://arbeidsplassen.nav.no/stillinger/stilling/"
        "42beab7f-afb3-49f9-9b9d-e02cac2bb232"
    )
    alternative_url = (
        "https://arbeidsplassen.nav.no/stillinger/stilling/"
        "d9236053-10a1-4014-9287-c5e55f69c9c3"
    )

    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE
            )
            """
        )

    class FakeSearchService:
        def search(self, query, time_range=None):
            return [
                WebSearchResult(
                    title="Fullstackutvikler (ingeniør) - arbeidsplassen.no",
                    url=alternative_url,
                    content="Institutt for kreftgenetikk, Oslo universitetssykehus HF",
                ),
                WebSearchResult(
                    title="Fullstackutvikler - arbeidsplassen.no",
                    url=preferred_url,
                    content="Oslo universitetssykehus HF Informasjonssikkerhet",
                ),
            ]

    class FakePageReader:
        def __init__(self):
            self.urls = []

        async def read_page(self, url):
            self.urls.append(url)
            return SimpleNamespace(
                title="Fullstackutvikler",
                url=url,
                snapshot=(
                    "Stilling: Fullstackutvikler\n"
                    "Arbeidsgiver: Oslo universitetssykehus\n"
                    "Vi søker en utvikler til å arbeide med systemer."
                ),
            )

    page_reader = FakePageReader()
    monkeypatch.setattr(
        tools,
        "create_job_verify_advertisement_tool",
        lambda: create_job_verify_advertisement_tool(page_reader=page_reader),
    )
    registry = tools.create_job_agent_tool_registry(
        db_path=db_path,
        search_service=FakeSearchService(),
    )

    search_arguments = {
        "position": "Fullstackutvikler",
        "company": "Oslo universitetssykehus",
    }

    def tool_response(name, arguments):
        return {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": name, "arguments": arguments}}
                ],
            }
        }

    class FakeModel:
        def __init__(self):
            self.offered_tools = []
            self.responses = iter([
                tool_response("job_find_existing", search_arguments),
                {"message": {"role": "assistant", "content": "Ingen treff."}},
            ])

        def chat(self, *, model, messages, tools):
            self.offered_tools.append(
                [tool["function"]["name"] for tool in tools]
            )
            return next(self.responses)

    model = FakeModel()
    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )
    chatbot = object.__new__(Chatbot)
    chatbot.agent_loop = loop
    chatbot.job_agent_loop = loop
    chatbot.project_agent_loops = {}
    chatbot._begin_chat_turn = (
        lambda user_input, *, agent_id=None: [
            {"role": "user", "content": user_input}
        ]
    )
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(
        (
            "Finn Fullstackutvikler hos Oslo universitetssykehus "
            "og sjekk om den allerede finnes i jobbdatabasen"
        ),
        agent_id="job-agent",
    )

    executions = {execution.name: execution for execution in result.tool_executions}
    assert executions["job_find_existing"].result == {"jobs": []}
    assert executions["job_find_advertisement"].result["preferred"]["url"] == preferred_url
    assert executions["job_find_advertisement"].result["alternatives"][0]["url"] == alternative_url
    assert len(model.offered_tools) == 2
    assert page_reader.urls == [preferred_url]


@pytest.mark.anyio
async def test_job_agent_does_not_repeat_completed_ad_discovery():
    calls = []

    class FakeLoop:
        async def run(self, messages, *, allowed_tools=None):
            calls.append({
                "messages": messages,
                "allowed_tools": allowed_tools,
            })
            return AgentLoopResult(
                content="Fant OUS-annonsen.",
                messages=messages,
                tool_executions=[
                    AgentToolExecution(
                        name="job_find_existing",
                        arguments={
                            "position": "Fullstackutvikler",
                            "company": "Oslo universitetssykehus",
                        },
                        result={"jobs": []},
                    ),
                    AgentToolExecution(
                        name="job_find_advertisement",
                        arguments={
                            "position": "Fullstackutvikler",
                            "company": "Oslo universitetssykehus",
                        },
                        result={
                            "preferred": {
                                "url": (
                                    "https://arbeidsplassen.nav.no/"
                                    "stillinger/stilling/"
                                    "42beab7f-afb3-49f9-9b9d-e02cac2bb232"
                                )
                            }
                        },
                    ),
                ],
                rounds=3,
            )

    chatbot = object.__new__(Chatbot)
    chatbot.agent_loop = FakeLoop()
    chatbot.job_agent_loop = FakeLoop()
    chatbot.project_agent_loops = {}
    chatbot._begin_chat_turn = (
        lambda user_input, *, agent_id=None: [
            {"role": "user", "content": user_input}
        ]
    )
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(
        (
            "Finn Fullstackutvikler hos Oslo universitetssykehus "
            "og sjekk om den allerede finnes i jobbdatabasen"
        ),
        agent_id="job-agent",
    )

    assert len(calls) == 1
    assert result.content == "Fant OUS-annonsen."


def test_chatbot_creates_separate_job_agent_loop(
    monkeypatch,
    tmp_path,
):
    import src.chatbot as chatbot_module
    from src.chatbot import Chatbot

    created_registries = []
    created_loops = []

    db_path = tmp_path / "jobs.db"
    monkeypatch.setenv("JOB_AGENT_DB_PATH", str(db_path))

    class FakeAgentLoop:
        def __init__(self, **kwargs):
            created_loops.append(kwargs)

    def fake_create_job_agent_tool_registry(
        *,
        db_path,
    ):
        registry = object()

        created_registries.append(
            {
                "db_path": db_path,
                "registry": registry,
            }
        )

        return registry

    monkeypatch.setattr(
        chatbot_module,
        "AgentLoop",
        FakeAgentLoop,
    )

    monkeypatch.setattr(
        chatbot_module,
        "get_job_database_path",
        lambda: db_path,
        raising=False,
    )

    monkeypatch.setattr(
        chatbot_module,
        "create_job_agent_tool_registry",
        fake_create_job_agent_tool_registry,
        raising=False,
    )

    for dependency in (
        "Memory",
        "EmbeddingService",
        "DocumentRAG",
        "WebSearchService",
        "SearchQueryBuilder",
        "WebResultRanker",
        "TemporalConsistencyPass",
    ):
        monkeypatch.setattr(
            chatbot_module,
            dependency,
            lambda: object(),
        )

    monkeypatch.setattr(
        chatbot_module,
        "create_default_tool_registry",
        lambda **kwargs: object(),
    )

    monkeypatch.setattr(
        chatbot_module,
        "get_project_agent_root",
        lambda agent_id: tmp_path / agent_id,
    )

    chatbot = Chatbot()

    assert len(created_registries) == 1
    assert created_registries[0]["db_path"] == db_path

    assert hasattr(
        chatbot,
        "job_agent_loop",
    )

    job_registry = created_registries[0]["registry"]

    assert any(
        loop["registry"] is job_registry
        for loop in created_loops
    )

    job_loop = next(
        loop
        for loop in created_loops
        if loop["registry"] is job_registry
    )

    assert job_loop.get(
        "allow_controlled_execution",
        False,
    ) is False

    assert "job-agent" not in chatbot.project_agent_loops


@pytest.mark.anyio
@pytest.mark.parametrize(
    "tool_name, arguments",
    [
        ("job_mark_as_applied", {"job_id": 1}),
        (
            "job_add_candidate",
            {"position": "Utvikler", "company_name": "Eksempel AS"},
        ),
    ],
)
async def test_job_agent_loop_rejects_write_tools_and_leaves_db_unchanged(
    monkeypatch,
    tmp_path,
    tool_name,
    arguments,
):
    import hashlib
    import sqlite3

    import src.chatbot as chatbot_module
    from src.agent_loop import AgentPermissionError
    from src.chatbot import Chatbot

    db_path = tmp_path / "jobs.db"
    monkeypatch.setenv("JOB_AGENT_ENABLED", "true")
    monkeypatch.setenv("JOB_AGENT_DB_PATH", str(db_path))
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, Position TEXT, "
            "CompanyName TEXT, Applied INTEGER DEFAULT 0, "
            "Status TEXT DEFAULT 'Vurderes', DateApplied TEXT, JobURL TEXT)"
        )
        connection.execute(
            "INSERT INTO jobs (JobID, Position, CompanyName) "
            "VALUES (1, 'Systemforvalter', 'Example AS')"
        )
    connection.close()
    before = hashlib.sha256(db_path.read_bytes()).hexdigest()

    class FakeOllama:
        @staticmethod
        def chat(*, model, messages, tools):
            return {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": tool_name,
                                "arguments": arguments,
                            }
                        }
                    ],
                }
            }

    monkeypatch.setattr(chatbot_module, "ollama", FakeOllama)
    monkeypatch.setattr(
        chatbot_module, "get_job_database_path", lambda: db_path
    )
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
    monkeypatch.setattr(
        chatbot_module,
        "create_default_tool_registry",
        lambda **kwargs: object(),
    )
    monkeypatch.setattr(
        chatbot_module,
        "get_project_agent_root",
        lambda agent_id: tmp_path / agent_id,
    )

    chatbot = Chatbot()

    with pytest.raises(AgentPermissionError):
        await chatbot.job_agent_loop.run(
            [{"role": "user", "content": "Marker som søkt"}]
        )

    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == before


def test_job_agent_registry_keeps_read_only_tools_executable(tmp_path):
    from src.tools import create_job_agent_tool_registry

    registry = create_job_agent_tool_registry(db_path=tmp_path / "jobs.db")

    read_only = {
        name for name in registry.names() if registry.get(name).read_only
    }

    assert {
        "job_find_existing",
        "job_get_action_queue",
        "job_evaluate",
    } <= read_only


def test_chatbot_starts_without_job_agent_configuration(
    monkeypatch,
    tmp_path,
):
    import src.chatbot as chatbot_module
    from src.chatbot import Chatbot

    class FakeAgentLoop:
        def __init__(self, **kwargs):
            pass

    monkeypatch.delenv(
        "JOB_AGENT_DB_PATH",
        raising=False,
    )

    monkeypatch.setattr(
        chatbot_module,
        "AgentLoop",
        FakeAgentLoop,
    )

    for dependency in (
        "Memory",
        "EmbeddingService",
        "DocumentRAG",
        "WebSearchService",
        "SearchQueryBuilder",
        "WebResultRanker",
        "TemporalConsistencyPass",
    ):
        monkeypatch.setattr(
            chatbot_module,
            dependency,
            lambda: object(),
        )

    monkeypatch.setattr(
        chatbot_module,
        "create_default_tool_registry",
        lambda **kwargs: object(),
    )

    monkeypatch.setattr(
        chatbot_module,
        "get_project_agent_root",
        lambda agent_id: tmp_path / agent_id,
    )

    chatbot = Chatbot()

    assert chatbot.agent_loop is not None
    assert chatbot.job_agent_loop is None

    assert set(chatbot.project_agent_loops) == {
        "timeplan",
        "lokal-booking-drammen",
    }


@pytest.mark.anyio
async def test_job_agent_uses_dedicated_job_agent_loop():
    from src.agent_loop import AgentLoopResult
    from src.chatbot import Chatbot

    calls = []

    class FakeLoop:
        def __init__(self, name):
            self.name = name

        async def run(self, messages):
            calls.append(self.name)

            return AgentLoopResult(
                content=f"{self.name} response",
                messages=messages,
                tool_executions=[],
                rounds=1,
            )

    chatbot = object.__new__(Chatbot)

    chatbot.agent_loop = FakeLoop("default")
    chatbot.job_agent_loop = FakeLoop("job-agent")

    chatbot.project_agent_loops = {
        "timeplan": FakeLoop("timeplan"),
        "lokal-booking-drammen": FakeLoop(
            "lokal-booking-drammen"
        ),
    }

    chatbot._begin_chat_turn = (
        lambda user_input, *, agent_id=None: [
            {
                "role": "user",
                "content": user_input,
            }
        ]
    )

    chatbot._apply_temporal_consistency = (
        lambda content: content
    )

    chatbot._save_assistant_message = (
        lambda content: None
    )

    result = await chatbot.agent_chat(
        "Finn relevante jobber",
        agent_id="job-agent",
    )

    assert result.content == "job-agent response"
    assert calls == ["job-agent"]


@pytest.mark.anyio
async def test_job_agent_specific_ad_lookup_limits_tools():
    from src.agent_loop import AgentLoopResult
    from src.chatbot import Chatbot

    observed = {}

    class FakeLoop:
        async def run(
            self,
            messages,
            *,
            allowed_tools=None,
        ):
            observed["allowed_tools"] = allowed_tools

            return AgentLoopResult(
                content="Fant annonsen.",
                messages=messages,
                tool_executions=[],
                rounds=1,
            )

    chatbot = object.__new__(Chatbot)

    chatbot.agent_loop = FakeLoop()
    chatbot.job_agent_loop = FakeLoop()
    chatbot.project_agent_loops = {}

    chatbot._begin_chat_turn = (
        lambda user_input, *, agent_id=None: [
            {
                "role": "user",
                "content": user_input,
            }
        ]
    )

    chatbot._apply_temporal_consistency = (
        lambda content: content
    )

    chatbot._save_assistant_message = (
        lambda content: None
    )

    await chatbot.agent_chat(
        (
            "Finn den konkrete stillingsannonsen for "
            "Utvikler innen agentisk KI og plattform "
            "hos Vygruppen."
        ),
        agent_id="job-agent",
    )

    assert observed["allowed_tools"] == [
        "job_find_advertisement",
        "job_verify_advertisement",
    ]


@pytest.mark.anyio
async def test_job_agent_urgent_request_gets_action_queue_instruction():
    from src.agent_loop import AgentLoopResult
    from src.chatbot import (
        Chatbot,
        PROJECT_AGENT_INSTRUCTIONS,
    )

    observed = {}

    class FakeLoop:
        async def run(self, messages):
            observed["messages"] = messages

            return AgentLoopResult(
                content="Prioriterte jobber",
                messages=messages,
                tool_executions=[],
                rounds=1,
            )

    chatbot = object.__new__(Chatbot)

    chatbot.agent_loop = FakeLoop()
    chatbot.job_agent_loop = FakeLoop()

    chatbot.project_agent_loops = {}

    chatbot._begin_chat_turn = (
        lambda user_input, *, agent_id=None: [
            {
                "role": "user",
                "content": user_input,
            }
        ]
    )

    chatbot._apply_temporal_consistency = (
        lambda content: content
    )

    chatbot._save_assistant_message = (
        lambda content: None
    )

    await chatbot.agent_chat(
        "Hva haster og hva skal jeg prioritere i dag?",
        agent_id="job-agent",
    )

    system_messages = [
        message["content"]
        for message in observed["messages"]
        if message["role"] == "system"
    ]

    assert PROJECT_AGENT_INSTRUCTIONS[
        "job-agent"
    ] in system_messages

    assert any(
        "job_get_action_queue" in message
        for message in system_messages
    )


def test_agent_selector_includes_job_agent():
    from pathlib import Path

    html = Path("web/index.html").read_text(
        encoding="utf-8"
    )

    assert 'value="timeplan"' in html
    assert 'value="lokal-booking-drammen"' in html
    assert 'value="job-agent"' in html
    assert ">JobAgent<" in html


def test_agent_selector_includes_oda():
    from pathlib import Path

    html = Path("web/index.html").read_text(
        encoding="utf-8"
    )

    assert 'value="oda"' in html


def test_job_agent_instruction_uses_web_search_to_find_job_urls():
    from src.chatbot import PROJECT_AGENT_INSTRUCTIONS

    instruction = PROJECT_AGENT_INSTRUCTIONS["job-agent"]

    assert "web_search" in instruction
    assert "ego_read_page" in instruction
    assert "URL" in instruction


def test_job_agent_instruction_uses_find_advertisement_for_known_job():
    from src.chatbot import PROJECT_AGENT_INSTRUCTIONS

    instruction = PROJECT_AGENT_INSTRUCTIONS["job-agent"]

    assert "job_find_advertisement" in instruction


@pytest.mark.parametrize(
    ("failure_stage", "expected_status", "detail_keyword"),
    [
        ("startup", 502, "connection"),
        ("tool_call", 502, "tool"),
    ],
)
def test_oda_mcp_connect_errors_return_stage_specific_json(
    failure_stage,
    expected_status,
    detail_keyword,
    monkeypatch,
    authenticated_session,
):
    from fastapi.testclient import TestClient
    from httpx2 import ConnectError

    from src.agent_loop import AgentLoop
    from src.api import app, get_chatbot
    from src.chatbot import Chatbot
    from src.tools.registry import ToolDefinition, ToolRegistry

    secret_marker = "synthetic-private-token-marker"

    async def fail_read_only_search(**_arguments):
        raise ConnectError(secret_marker)

    registry = ToolRegistry()
    registry.register(
        ToolDefinition(
            name="product_search",
            description="Synthetic read-only Oda search.",
            parameters={
                "type": "object",
                "properties": {
                    "queries": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "required": ["queries"],
            },
            handler=fail_read_only_search,
            read_only=True,
        )
    )

    class FakeOdaRuntime:
        async def __aenter__(self):
            if failure_stage == "startup":
                raise ConnectError(secret_marker)
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    class FakeModel:
        def chat(self, *, model, messages, tools):
            return {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "function": {
                            "name": "product_search",
                            "arguments": {"queries": ["synthetic milk"]},
                        },
                    }],
                },
            }

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = _fake_oda_interpreter("synthetic milk")
    chatbot.oda_runtime_factory = lambda **_kwargs: FakeOdaRuntime()
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None
    monkeypatch.setitem(app.dependency_overrides, get_chatbot, lambda: chatbot)

    with TestClient(
        app, raise_server_exceptions=False,
        cookies={"session": authenticated_session},
        headers={"Origin": "http://testserver"},
    ) as client:
        response = client.post(
            "/agent/chat",
            json={
                "message": "Finn synthetic milk hos Oda",
                "agent_id": "oda",
            },
        )

    assert secret_marker not in response.text
    assert response.headers["content-type"].startswith("application/json")
    assert response.status_code == expected_status
    response_body = response.json()
    assert isinstance(response_body, dict)
    detail = response_body.get("detail")
    assert isinstance(detail, str)
    assert "oda" in detail.casefold()
    assert detail_keyword in detail.casefold()


@pytest.mark.parametrize(
    ("failure_stage", "tool_path", "mixed"),
    [
        ("startup", "model", False),
        ("startup", "model", True),
        ("tool_call", "model", False),
        ("tool_call", "model", True),
        ("tool_call", "model_without_group", True),
        ("tool_call", "fallback", False),
        ("tool_call", "fallback", True),
        ("tool_direct", "model", False),
        ("tool_direct", "fallback", False),
        ("cleanup", "model", False),
        ("cleanup", "model", True),
    ],
)
def test_oda_grouped_connect_errors_are_handled_without_hiding_other_errors(
    failure_stage, tool_path, mixed, monkeypatch, authenticated_session,
):
    import anyio
    from fastapi.testclient import TestClient
    from httpx2 import ConnectError

    from src.agent_loop import AgentLoop
    from src.api import app, get_chatbot
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS
    from src.oda_tools import OdaToolRuntime

    secret_marker = "synthetic-private-token-marker"
    unexpected = RuntimeError("synthetic unexpected error")
    events = []
    calls = []

    def failure():
        errors = [ConnectError(secret_marker)]
        if mixed:
            errors.append(unexpected)
        return ExceptionGroup("synthetic outer", [
            ExceptionGroup("synthetic inner", errors)
        ])

    class FakeCallback:
        async def start(self):
            events.append("callback.start")

        async def stop(self):
            events.append("callback.stop")

    class FakeMcpClient:
        async def __aenter__(self):
            if failure_stage == "startup":
                raise failure()
            events.append("client.enter")
            self.task_group = None
            if tool_path != "model_without_group":
                self.task_group = anyio.create_task_group()
                await self.task_group.__aenter__()
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            events.append("client.exit")
            if self.task_group is None:
                return False
            if failure_stage == "cleanup":
                try:
                    raise failure()
                except ExceptionGroup as exc:
                    return await self.task_group.__aexit__(
                        type(exc), exc, exc.__traceback__,
                    )
            return await self.task_group.__aexit__(exc_type, exc_value, traceback)

        async def list_tool_definitions(self):
            return [
                {
                    "name": name,
                    "description": "Synthetic tool",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "queries": {"type": "array", "items": {"type": "string"}},
                        },
                    },
                }
                for name in sorted(ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS)
            ]

        async def call_tool(self, name, arguments):
            assert name == "product_search"
            calls.append(name)
            if failure_stage == "tool_call":
                raise failure()
            if failure_stage == "tool_direct":
                raise ConnectError(secret_marker)
            return {"result": [{
                "query": "synthetic milk",
                "products": [{"id": "test-item", "name": "synthetic milk", "price": 25}],
            }]}

    class FakeModel:
        def chat(self, *, model, messages, tools):
            if tool_path == "fallback" or any(
                message["role"] == "tool" for message in messages
            ):
                return {"message": {"role": "assistant", "content": "Jeg søker."}}
            return {"message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "function": {
                        "name": "product_search",
                        "arguments": {"queries": ["synthetic milk"]},
                    },
                }],
            }}

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = _fake_oda_interpreter("synthetic milk")
    chatbot.oda_runtime_factory = lambda **kwargs: OdaToolRuntime(
        callback_server=FakeCallback(),
        oauth_client=FakeMcpClient(),
        **kwargs,
    )
    chatbot.oda_loop_factory = lambda registry: AgentLoop(
        model="test-model", registry=registry, chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None
    monkeypatch.setitem(app.dependency_overrides, get_chatbot, lambda: chatbot)

    request = {"message": "Finn synthetic milk hos Oda", "agent_id": "oda"}
    with TestClient(
        app, raise_server_exceptions=False,
        cookies={"session": authenticated_session},
        headers={"Origin": "http://testserver"},
    ) as client:
        response = client.post("/agent/chat", json=request)

    assert response.status_code == (500 if mixed else 502)
    assert secret_marker not in response.text
    if not mixed:
        assert response.headers["content-type"].startswith("application/json")
        assert "oda" in response.json()["detail"].casefold()
    assert events == (
        ["callback.start", "callback.stop"]
        if failure_stage == "startup"
        else ["callback.start", "client.enter", "client.exit", "callback.stop"]
    )
    assert calls == ([] if failure_stage == "startup" else ["product_search"])

    if mixed:
        def contains_unexpected(exc):
            if exc is unexpected:
                return True
            if isinstance(exc, BaseExceptionGroup):
                return any(contains_unexpected(child) for child in exc.exceptions)
            return exc.__cause__ is not None and contains_unexpected(exc.__cause__)

        with TestClient(
            app, cookies={"session": authenticated_session},
            headers={"Origin": "http://testserver"},
        ) as client:
            with pytest.raises(ExceptionGroup) as exc_info:
                client.post("/agent/chat", json=request)
        assert contains_unexpected(exc_info.value)


def test_oda_forbidden_tool_call_returns_controlled_api_response(monkeypatch, authenticated_session):
    import anyio
    from fastapi.testclient import TestClient

    from src.agent_loop import AgentLoop
    from src.api import app, get_chatbot
    from src.chatbot import Chatbot
    from src.tools.registry import ToolDefinition, ToolRegistry

    cart_actions = []

    async def manipulate_cart():
        cart_actions.append("called")
        return {}

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="manipulate_cart",
        description="Synthetic cart action",
        parameters={"type": "object", "properties": {}},
        handler=manipulate_cart,
        read_only=False,
    ))

    class FakeOdaRuntime:
        async def __aenter__(self):
            self.task_group = anyio.create_task_group()
            await self.task_group.__aenter__()
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return await self.task_group.__aexit__(exc_type, exc_value, traceback)

    class FakeModel:
        def chat(self, *, model, messages, tools):
            return {"message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "function": {
                        "name": "manipulate_cart",
                        "arguments": {},
                    },
                }],
            }}

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = _fake_oda_interpreter("melk")
    chatbot.oda_runtime_factory = lambda **_kwargs: FakeOdaRuntime()
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    monkeypatch.setitem(app.dependency_overrides, get_chatbot, lambda: chatbot)

    with TestClient(
        app, cookies={"session": authenticated_session},
        headers={"Origin": "http://testserver"},
    ) as client:
        response = client.post(
            "/agent/chat",
            json={"message": "Finn melk hos Oda", "agent_id": "oda"},
        )

    assert response.status_code == 403
    assert response.json() == {"detail": "Agent tool is not permitted."}
    assert cart_actions == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    "interpreted",
    [
        {"original_text": "wrong", "intent": "product_search", "items": []},
        {"original_text": "Finn kaffe og te", "intent": "other", "items": [
            {"text": "kaffe", "constraints": []},
        ]},
        {"original_text": "Finn kaffe og te", "intent": "product_search", "items": [
            {"text": "pizza", "constraints": []},
        ]},
        {"original_text": "Finn kaffe og te", "intent": "product_search", "items": [
            {"text": "Finn kaffe", "constraints": []},
        ]},
        {"original_text": "Finn kaffe og te", "intent": "product_search", "items": [
            {"text": "kaffe", "constraints": ["økologisk"]},
        ]},
        {"original_text": "Finn kaffe og te", "intent": "uncertain", "items": []},
    ],
)
async def test_oda_invalid_structured_request_asks_before_connecting(interpreted):
    from src.chatbot import Chatbot

    class FakeInterpreter:
        async def interpret(self, original_text):
            return interpreted

    def forbidden_runtime(**_kwargs):
        raise AssertionError("Invalid interpretation must not open the Oda runtime")

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = FakeInterpreter()
    chatbot.oda_runtime_factory = forbidden_runtime
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat("Finn kaffe og te", agent_id="oda")

    assert "presisere" in result.content.casefold()
    assert result.tool_executions == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("text", "intent", "items"),
    [
        ("Epler og bananer", "product_search", ["epler", "bananer"]),
        (
            "Finn ris, bønner og paprika",
            "product_search",
            ["ris", "bønner", "paprika"],
        ),
        (
            "Kaffe, te, sukker og havremelk",
            "product_search",
            ["kaffe", "te", "sukker", "havremelk"],
        ),
        (
            "Kan du finne kaffe, te, sukker og havremelk hos Oda?",
            "product_search",
            ["kaffe", "te", "sukker", "havremelk"],
        ),
        (
            "Brød, kumelk, egg og frossen pizza",
            "product_search",
            ["brød", "kumelk", "egg", "frossen pizza"],
        ),
        (
            "Finn oppskrift med ris, bønner og paprika",
            "recipe_search",
            ["ris", "bønner", "paprika"],
        ),
    ],
    ids=["epler", "ris", "kaffe", "naturlig-spørsmål", "pizza", "oppskrift"],
)
async def test_oda_structured_request_routes_interpreted_items(text, intent, items):
    from src.agent_loop import AgentLoop
    from src.chatbot import Chatbot
    from src.tools.registry import ToolDefinition, ToolRegistry

    events = []
    structured_request = {
        "original_text": text,
        "intent": intent,
        "items": [{"text": item, "constraints": []} for item in items],
    }

    class FakeInterpreter:
        async def interpret(self, original_text):
            events.append(("interpret", original_text))
            return structured_request

    async def product_search(queries):
        events.append(("product_search", list(queries)))
        return {
            "result": [{"query": query, "products": []} for query in queries],
        }

    async def recipe_search(query):
        events.append(("recipe_search", query))
        return {"recipes": []}

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="product_search",
        description="Synthetic product search",
        parameters={
            "type": "object",
            "properties": {"queries": {"type": "array", "items": {"type": "string"}}},
            "required": ["queries"],
        },
        handler=product_search,
    ))
    registry.register(ToolDefinition(
        name="recipe_search",
        description="Synthetic recipe search",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        handler=recipe_search,
    ))

    class FakeOdaRuntime:
        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    class FakeModel:
        def chat(self, *, model, messages, tools):
            if intent == "recipe_search" and not any(
                message["role"] == "tool" for message in messages
            ):
                return {"message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "function": {
                            "name": "recipe_search",
                            "arguments": {"query": "ris, bønner og paprika"},
                        },
                    }],
                }}
            return {"message": {"role": "assistant", "content": "Ingen treff."}}

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = FakeInterpreter()
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    await chatbot.agent_chat(text, agent_id="oda")

    assert events and events[0] == ("interpret", text)
    assert structured_request["original_text"] == text
    assert structured_request["intent"] == intent
    assert structured_request["items"] == [
        {"text": item, "constraints": []} for item in items
    ]
    tool_events = events[1:]
    if intent == "product_search":
        assert all(name == "product_search" for name, _ in tool_events)
        assert [
            query.casefold()
            for _, queries in tool_events
            for query in queries
        ] == items
    else:
        assert tool_events == [("recipe_search", "ris, bønner og paprika")]


@pytest.mark.anyio
@pytest.mark.parametrize("shopping_list", [True, False])
async def test_oda_shopping_list_uses_products_not_recipes(shopping_list):
    from src.agent_loop import AgentLoop
    from src.chatbot import Chatbot
    from src.tools.registry import ToolDefinition, ToolRegistry

    products = {
        "brød": {"name": "Test Grovbrød", "price": "35.00"},
        "kumelk": {"name": "Test Lettmelk", "price": "20.00"},
        "egg": {"name": "Test Egg", "price": "45.00"},
        "frossen pizza": {"name": "Test Pizza", "category": "Frossen pizza", "price": "55.00"},
    }
    calls = []

    async def product_search(queries):
        calls.append(("product_search", list(queries)))
        return {
            "result": [
                {"query": query, "products": [products[query.casefold()]]}
                for query in queries
            ],
        }

    async def recipe_search(query):
        calls.append(("recipe_search", query))
        return {"recipes": []}

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="product_search",
        description="Synthetic product search",
        parameters={
            "type": "object",
            "properties": {"queries": {"type": "array", "items": {"type": "string"}}},
            "required": ["queries"],
        },
        handler=product_search,
    ))
    registry.register(ToolDefinition(
        name="recipe_search",
        description="Synthetic recipe search",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        handler=recipe_search,
    ))

    class FakeOdaRuntime:
        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    class FakeModel:
        def chat(self, *, model, messages, tools):
            if not any(message["role"] == "tool" for message in messages):
                return {"message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "function": {
                            "name": "recipe_search",
                            "arguments": {"query": "pumpkin spice latte"},
                        },
                    }],
                }}
            return {"message": {"role": "assistant", "content": "Ingen oppskrifter."}}

    chatbot = object.__new__(Chatbot)
    if shopping_list:
        chatbot.oda_request_interpreter = _fake_oda_interpreter(
            "Brød", "kumelk", "egg", "frossen pizza",
        )
    else:
        chatbot.oda_request_interpreter = _fake_oda_interpreter(
            "pumpkin spice latte", intent="recipe_search",
        )
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    message = (
        "Brød, kumelk, egg og frossen pizza"
        if shopping_list
        else "Finn oppskrift på pumpkin spice latte"
    )
    result = await chatbot.agent_chat(message, agent_id="oda")

    if not shopping_list:
        assert calls == [("recipe_search", "pumpkin spice latte")]
        assert result.content == "Ingen oppskrifter."
        return

    assert calls == [
        ("product_search", ["Brød"]),
        ("product_search", ["kumelk"]),
        ("product_search", ["egg"]),
        ("product_search", ["frossen pizza"]),
    ]
    assert result.content.splitlines() == [
        f"{query}: {products[query.casefold()]['name']} — "
        f"{products[query.casefold()]['price']}"
        for query in ["Brød", "kumelk", "egg", "frossen pizza"]
    ]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "repair_response",
    [
        "Egg: Synthetic Egg 12 stk — 45.00\nMelk: Synthetic Lettmelk — 20.00",
        (
            "Brød: Oppdiktet Brød — 35.00\n"
            "Melk: Synthetic Lettmelk — 20.00\nEgg: Synthetic Egg 12 stk — 45.00"
        ),
        (
            "Brød: Synthetic Grovbrød — 135.00\n"
            "Melk: Synthetic Lettmelk — 20.00\nEgg: Synthetic Egg 12 stk — 45.00"
        ),
        (
            "Brød: Synthetic Lettmelk — 20.00\n"
            "Melk: Synthetic Lettmelk — 20.00\nEgg: Synthetic Egg 12 stk — 45.00"
        ),
        "Brød: Oppdiktet produkt til 99 kroner\nMangler egg",
    ],
    ids=["incomplete", "invented-product", "wrong-price", "wrong-group", "unstructured"],
)
async def test_oda_multi_product_incomplete_repair_does_not_silently_omit_group(
    repair_response,
):
    import json
    from copy import deepcopy

    from src.agent_loop import AgentLoop
    from src.chatbot import Chatbot
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS
    from src.oda_tools import create_oda_tool_registry

    user_message = (
        "Finn brød, melk og egg hos Oda.\n"
        "Vis minst ett faktisk produkt med navn og pris\n"
        "for hver varegruppe. Ikke legg noe i handlekurven."
    )
    product_groups = [
        {
            "query": "brød",
            "products": [{"name": "Synthetic Grovbrød", "price": "35.00"}],
        },
        {
            "query": "melk",
            "products": [{"name": "Synthetic Lettmelk", "price": "20.00"}],
        },
        {
            "query": "egg",
            "products": [{"name": "Synthetic Egg 12 stk", "price": "45.00"}],
        },
    ]
    search_calls = []
    model_calls = []

    class FakeOdaClient:
        async def call_tool(self, name, arguments):
            assert name == "product_search"
            queries = list(arguments["queries"])
            search_calls.append(queries)
            return {
                "result": [
                    group
                    for group in product_groups
                    if group["query"] in queries
                ],
            }

    tool_definitions = []
    for tool_name in sorted(ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS):
        if tool_name == "product_search":
            schema = {
                "type": "object",
                "properties": {
                    "queries": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "required": ["queries"],
            }
        else:
            schema = {"type": "object", "properties": {}}
        tool_definitions.append({
            "name": tool_name,
            "description": f"Synthetic definition for {tool_name}.",
            "input_schema": schema,
        })

    registry = create_oda_tool_registry(
        client=FakeOdaClient(),
        tool_definitions=tool_definitions,
    )

    class FakeOdaRuntime:
        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    class FakeModel:
        responses = [
            "Vent litt",
            "Egg: Synthetic Egg 12 stk — 45.00",
            repair_response,
        ]

        def chat(self, *, model, messages, tools):
            model_calls.append(deepcopy(messages))
            return {
                "message": {
                    "role": "assistant",
                    "content": self.responses[len(model_calls) - 1],
                },
            }

    model = FakeModel()
    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = _fake_oda_interpreter("brød", "melk", "egg")
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=model,
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(user_message, agent_id="oda")

    def product_groups_seen(messages):
        return {
            group["query"]
            for message in messages
            if message.get("role") == "tool"
            and message.get("tool_name") == "product_search"
            for group in json.loads(message["content"]).get("result", [])
        }

    expected_groups = {"brød", "melk", "egg"}
    assert search_calls == [["brød"], ["melk"], ["egg"]]
    assert product_groups_seen(model_calls[1]) == expected_groups
    assert product_groups_seen(model_calls[2]) == expected_groups

    final_answer = result.content
    normalized_answer = final_answer.casefold()
    valid_product_lines = {
        f"{group['query']}: {product['name']} — {product['price']}".casefold()
        for group in product_groups
        for product in group["products"]
    }
    valid_missing_lines = {
        f"{group['query']}: {message}".casefold()
        for group in product_groups
        for message in (
            "Ingen resultater.",
            "Ingen treff.",
            "Ingen verifiserte produktresultater.",
            "Ingen verifiserte melkeprodukter funnet.",
        )
    }
    answer_lines = {line.strip() for line in normalized_answer.splitlines() if line.strip()}
    missing_groups = set()
    for line in answer_lines:
        if line.startswith("manglende varegrupper:"):
            missing_groups.update(
                item.strip().rstrip(".")
                for item in line.split(":", 1)[1].split(",")
            )
        else:
            assert line in valid_product_lines | valid_missing_lines, final_answer
            if line in valid_missing_lines:
                missing_groups.add(line.split(":", 1)[0])

    assert missing_groups <= expected_groups
    complete_answer = valid_product_lines <= answer_lines
    missing_group_report = "brød" in missing_groups
    assert complete_answer or missing_group_report, final_answer


@pytest.mark.anyio
async def test_oda_multi_product_search_supports_multiword_groups():
    from src.agent_loop import AgentLoop
    from src.chatbot import Chatbot
    from src.tools.registry import ToolDefinition, ToolRegistry

    user_message = (
        "Finn brød, vanlig kumelk og egg hos Oda.\n"
        "Vis minst ett faktisk produkt med navn og pris\n"
        "for hver varegruppe. Ikke legg noe i handlekurven."
    )
    product_groups = {
        "brød": [{"name": "Test Grovbrød", "price": "35.00"}],
        "vanlig kumelk": [
            {"name": "Test Havredrikk", "price": "29.00"},
            {"name": "Test Lettmelk", "price": "20.00"},
        ],
        "egg": [{"name": "Test Egg", "price": "45.00"}],
    }
    search_calls = []

    async def product_search(queries):
        search_calls.extend(queries)
        return {
            "result": [
                {"query": query, "products": product_groups[query]}
                for query in queries
            ],
        }

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="product_search",
        description="Synthetic read-only product search",
        parameters={
            "type": "object",
            "properties": {"queries": {"type": "array", "items": {"type": "string"}}},
            "required": ["queries"],
        },
        handler=product_search,
    ))

    class FakeOdaRuntime:
        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    class FakeModel:
        def __init__(self):
            self.calls = 0

        def chat(self, *, model, messages, tools):
            self.calls += 1
            if self.calls == 1:
                return {"message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "function": {
                            "name": "product_search",
                            "arguments": {"queries": ["egg"]},
                        },
                    }],
                }}
            return {"message": {
                "role": "assistant",
                "content": "Egg: Test Egg — 45.00",
            }}

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = _fake_oda_interpreter(
        "brød", "vanlig kumelk", "egg",
    )
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(user_message, agent_id="oda")

    assert search_calls == ["egg", "brød", "vanlig kumelk"]
    assert "brød: Test Grovbrød — 35.00" in result.content
    assert "vanlig kumelk: Test Lettmelk — 20.00" in result.content
    assert "egg: Test Egg — 45.00" in result.content
    assert "Test Havredrikk" not in result.content


@pytest.mark.anyio
async def test_oda_multi_product_prefers_dairy_milk_over_plant_drinks():
    from copy import deepcopy

    from src.agent_loop import AgentLoop
    from src.chatbot import Chatbot
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS
    from src.oda_tools import create_oda_tool_registry

    user_message = (
        "Finn brød, melk og egg hos Oda. "
        "Vis produktnavn og pris for hver varegruppe."
    )
    product_groups = [
        {
            "query": "brød",
            "products": [{
                "name": "Korn Bakeri Grov formkneipp",
                "category": "Brød",
                "price": "36.90",
            }],
        },
        {
            "query": "melk",
            "products": [
                {
                    "name": "OATLY Havredrikk Barista Edition",
                    "category": "Plantebaserte drikker",
                    "price": "29.90",
                },
                {
                    "name": "TINE Lettmelk",
                    "category": "Melk",
                    "price": "22.90",
                },
            ],
        },
        {
            "query": "egg",
            "products": [{
                "name": "Prior Store egg",
                "category": "Egg",
                "price": "42.90",
            }],
        },
    ]
    search_calls = []
    model_calls = []

    class FakeOdaClient:
        async def call_tool(self, name, arguments):
            assert name == "product_search"
            queries = list(arguments["queries"])
            search_calls.append(queries)
            return {
                "result": [
                    group
                    for group in product_groups
                    if group["query"] in queries
                ],
            }

    tool_definitions = []
    for tool_name in sorted(ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS):
        if tool_name == "product_search":
            schema = {
                "type": "object",
                "properties": {
                    "queries": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "required": ["queries"],
            }
        else:
            schema = {"type": "object", "properties": {}}
        tool_definitions.append({
            "name": tool_name,
            "description": f"Synthetic definition for {tool_name}.",
            "input_schema": schema,
        })

    registry = create_oda_tool_registry(
        client=FakeOdaClient(),
        tool_definitions=tool_definitions,
    )

    class FakeOdaRuntime:
        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    class FakeModel:
        responses = [
            "Vent litt",
            "Egg: Prior Store egg — 42.90",
            (
                "Brød: Korn Bakeri Grov formkneipp — 36.90\n"
                "Melk: OATLY Havredrikk Barista Edition — 29.90\n"
                "Egg: Prior Store egg — 42.90"
            ),
        ]

        def chat(self, *, model, messages, tools):
            model_calls.append(deepcopy(messages))
            return {
                "message": {
                    "role": "assistant",
                    "content": self.responses[len(model_calls) - 1],
                },
            }

    model = FakeModel()
    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = _fake_oda_interpreter("brød", "melk", "egg")
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=model,
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(user_message, agent_id="oda")

    final_answer = result.content
    normalized_answer = final_answer.casefold()
    assert search_calls == [["brød"], ["melk"], ["egg"]]
    assert "brød: korn bakeri grov formkneipp — 36.90" in normalized_answer
    assert "melk: tine lettmelk — 22.90" in normalized_answer
    assert "egg: prior store egg — 42.90" in normalized_answer

    milk_line = next(
        line for line in final_answer.splitlines()
        if line.casefold().startswith("melk:")
    )
    assert "oatly" not in milk_line.casefold()

    if "oatly" in normalized_answer:
        assert any(
            "oatly" in line.casefold()
            and (
                "plantebasert" in line.casefold()
                or "plant-based" in line.casefold()
            )
            for line in final_answer.splitlines()
        )

    valid_pairs = {
        (
            product["name"].casefold(),
            product["price"].casefold(),
        )
        for group in product_groups
        for product in group["products"]
    }
    for line in final_answer.splitlines():
        if ":" in line and "—" in line:
            name_and_price = line.split(":", 1)[1].split("—", 1)
            assert (
                name_and_price[0].strip().casefold(),
                name_and_price[1].strip().casefold(),
            ) in valid_pairs
