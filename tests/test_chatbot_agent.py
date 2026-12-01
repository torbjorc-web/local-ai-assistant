from types import SimpleNamespace

import pytest

import src.chatbot as chatbot_module
from src import config
from src.agent_loop import AgentLoopResult, AgentToolExecution
from src.chatbot import Chatbot


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_agent_chat_uses_configured_agent_model(monkeypatch):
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

    Chatbot()

    assert observed["model"] == config.AGENT_MODEL


def test_chatbot_passes_project_root_to_tool_registry(
    monkeypatch,
    tmp_path,
):
    observed = {}

    class FakeAgentLoop:
        def __init__(self, **kwargs):
            observed.update(kwargs)

    def fake_create_default_tool_registry(
        *,
        project_root=None,
    ):
        observed["project_root"] = project_root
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

    Chatbot(project_root=tmp_path)

    assert observed["project_root"] == tmp_path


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
    chatbot._begin_chat_turn = lambda _user_input: [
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
        lambda _user_input: chatbot.messages.copy()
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
