from types import SimpleNamespace

import pytest

import src.chatbot as chatbot_module
from src import config
from src.agent_loop import AgentLoopResult, AgentToolExecution
from src.chatbot import (
    PROJECT_AGENT_INSTRUCTIONS,
    Chatbot,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_chatbot_preserves_injected_job_agent_runtime(
    monkeypatch,
    tmp_path,
):
    from src.chatbot import Chatbot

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


def test_timeplan_instruction_requires_both_test_commands():
    instruction = PROJECT_AGENT_INSTRUCTIONS[
        "timeplan"
    ]

    assert "frontend_tests" in instruction
    assert "backend_tests" in instruction
    assert "all_tests" in instruction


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


def test_chatbot_creates_separate_job_agent_loop(
    monkeypatch,
    tmp_path,
):
    import src.chatbot as chatbot_module
    from src.chatbot import Chatbot

    created_registries = []
    created_loops = []

    db_path = tmp_path / "jobs.db"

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

    assert "job-agent" not in chatbot.project_agent_loops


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
