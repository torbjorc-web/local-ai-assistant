from datetime import datetime
from types import SimpleNamespace

import src.chatbot as chatbot_module
from src.chatbot import Chatbot
from src.search_query import SearchQueryBuilder
from src.web_search import WebSearchResult
from src.web_result_ranker import WebResultRanker
from src.temporal_consistency import (
    TemporalConsistencyPass,
)


def test_system_prompt_contains_current_date(
    monkeypatch,
):
    class FakeDateTime:
        @classmethod
        def now(cls, tz):
            assert tz.key == "Europe/Oslo"
            return datetime(
                2026,
                11,
                30,
                tzinfo=tz,
            )

    monkeypatch.setattr(
        chatbot_module,
        "datetime",
        FakeDateTime,
    )

    chatbot = object.__new__(Chatbot)

    messages = chatbot._new_message_list()

    assert len(messages) == 1
    assert messages[0]["role"] == "system"
    assert (
        "Dagens dato er 2026-11-30."
        in messages[0]["content"]
    )
    assert (
        "nyeste"
        in messages[0]["content"]
    )


def test_temporal_grounding_is_empty_for_non_current_query():
    chatbot = object.__new__(Chatbot)

    assert (
        chatbot._build_temporal_grounding(False)
        == ""
    )


def test_temporal_grounding_contains_current_oslo_date(
    monkeypatch,
):
    class FakeDateTime:
        @classmethod
        def now(cls, tz):
            assert tz.key == "Europe/Oslo"
            return datetime(
                2026,
                11,
                30,
                tzinfo=tz,
            )

    monkeypatch.setattr(
        chatbot_module,
        "datetime",
        FakeDateTime,
    )

    chatbot = object.__new__(Chatbot)

    grounding = chatbot._build_temporal_grounding(
        True
    )

    assert "TEMPORAL GROUNDING\n" in grounding
    assert (
        "Dagens dato i Europe/Oslo er "
        "2026-11-30."
        in grounding
    )
    assert (
        "Ikke bruk modellens eldre kunnskap"
        in grounding
    )


def test_chat_stream_persists_complete_response(
    monkeypatch,
):
    saved_messages = []
    model_arguments = {}

    class FakeMemory:
        def create_conversation(self):
            return "streamed-conversation"

        def save_message(
            self,
            conversation_id,
            role,
            content,
        ):
            saved_messages.append(
                (conversation_id, role, content)
            )

    chatbot = object.__new__(Chatbot)
    chatbot.memory = FakeMemory()
    chatbot.conversation_id = None
    chatbot.messages = [
        {
            "role": "system",
            "content": "system prompt",
        }
    ]
    chatbot._get_messages_with_context = (
        lambda _message, agent_id=None: chatbot.messages
    )

    def fake_chat(**kwargs):
        model_arguments.update(kwargs)
        return iter(
            [
                SimpleNamespace(
                    message=SimpleNamespace(
                        content="Streaming "
                    )
                ),
                SimpleNamespace(
                    message=SimpleNamespace(
                        content="response."
                    )
                ),
            ]
        )

    monkeypatch.setattr(
        chatbot_module.ollama,
        "chat",
        fake_chat,
    )

    chunks = list(chatbot.chat_stream("Question"))

    assert chunks == ["Streaming ", "response."]
    assert model_arguments["stream"] is True
    assert saved_messages == [
        (
            "streamed-conversation",
            "user",
            "Question",
        ),
        (
            "streamed-conversation",
            "assistant",
            "Streaming response.",
        ),
    ]


def test_current_chat_stream_yields_and_saves_reviewed_response(
    monkeypatch,
):
    chatbot = _create_test_chatbot()
    chatbot.memory = SimpleNamespace(
        create_conversation=lambda: "current-stream",
        save_message=lambda *args: saved_messages.append(
            args
        ),
    )
    saved_messages = []
    chatbot.conversation_id = None
    chatbot.messages = [
        {
            "role": "system",
            "content": "system prompt",
        }
    ]
    chatbot._get_messages_with_context = (
        lambda _message, agent_id=None: chatbot.messages
    )
    chatbot.last_web_current_information = True
    chatbot.last_web_context = (
        "Release Date: 5 November 2026"
    )
    calls = []

    def fake_chat(**kwargs):
        calls.append(kwargs)

        if kwargs.get("stream"):
            return iter(
                [
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content="Spillet blir "
                        )
                    ),
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=(
                                "lansert 5. november "
                                "2026."
                            )
                        )
                    ),
                ]
            )

        return SimpleNamespace(
            message=SimpleNamespace(
                content=(
                    "Spillet ble lansert "
                    "5. november 2026."
                )
            )
        )

    monkeypatch.setattr(
        chatbot_module.ollama,
        "chat",
        fake_chat,
    )

    chunks = list(
        chatbot.chat_stream("When was it released?")
    )

    reviewed_response = (
        "Spillet ble lansert "
        "5. november 2026."
    )
    assert chunks == [reviewed_response]
    assert len(calls) == 2
    assert saved_messages[-1] == (
        "current-stream",
        "assistant",
        reviewed_response,
    )
    assert (
        chatbot.messages[-1]["content"]
        == reviewed_response
    )


def test_clear_history_resets_temporal_web_state():
    chatbot = object.__new__(Chatbot)
    chatbot._new_message_list = lambda: [
        {
            "role": "system",
            "content": "system prompt",
        }
    ]
    chatbot.conversation_id = "previous"
    chatbot.last_web_current_information = True
    chatbot.last_web_context = "previous web context"

    chatbot.clear_history()

    assert chatbot.last_web_current_information is False
    assert chatbot.last_web_context == ""


def test_load_conversation_resets_temporal_web_state():
    chatbot = object.__new__(Chatbot)
    chatbot.memory = SimpleNamespace(
        conversation_exists=lambda _conversation_id: True,
        load_messages=lambda _conversation_id: [],
    )
    chatbot._new_message_list = lambda: [
        {
            "role": "system",
            "content": "system prompt",
        }
    ]
    chatbot.last_web_current_information = True
    chatbot.last_web_context = "previous web context"

    loaded = chatbot.load_conversation(
        "loaded-conversation"
    )

    assert loaded is True
    assert chatbot.last_web_current_information is False
    assert chatbot.last_web_context == ""


def _create_test_chatbot():
    chatbot = object.__new__(Chatbot)

    chatbot.messages = [
        {
            "role": "system",
            "content": "system prompt",
        }
    ]

    chatbot.conversation_id = (
        "test-conversation"
    )
    chatbot.search_query_builder = (
        SearchQueryBuilder()
    )
    chatbot.web_result_ranker = (
        WebResultRanker()
    )
    chatbot.temporal_consistency = (
        TemporalConsistencyPass()
    )
    chatbot.last_web_current_information = False
    chatbot.last_web_context = ""

    return chatbot


def test_local_mode_does_not_use_web_search():
    chatbot = _create_test_chatbot()
    chatbot.last_web_current_information = True
    chatbot.last_web_context = "previous web context"

    class FakeWebSearchService:
        max_results = 5

        def search(self, query, time_range=None):
            raise AssertionError(
                "Web search should not run "
                "in local mode."
            )

    chatbot.web_search_service = (
        FakeWebSearchService()
    )
    chatbot.web_enabled = False

    messages = chatbot._add_web_context(
        "Explain Python decorators.",
        chatbot.messages.copy(),
    )

    assert messages == chatbot.messages
    assert chatbot.last_web_current_information is False
    assert chatbot.last_web_context == ""


def test_web_mode_adds_search_results_to_context():
    chatbot = _create_test_chatbot()

    class FakeWebSearchService:
        max_results = 5

        def search(self, query, time_range=None):
            assert query == (
                "latest Python information"
            )
            assert time_range is None

            return [
                WebSearchResult(
                    title="Python Documentation",
                    url="https://docs.python.org/",
                    content=(
                        "Official Python "
                        "documentation."
                    ),
                )
            ]

    chatbot.web_search_service = (
        FakeWebSearchService()
    )
    chatbot.web_enabled = True

    messages = chatbot._add_web_context(
        "latest Python information",
        chatbot.messages.copy(),
    )

    assert len(messages) == 2

    web_context = messages[1]

    assert web_context["role"] == "system"
    assert "WEB SEARCH RESULTS" in (
        web_context["content"]
    )
    assert "Python Documentation" in (
        web_context["content"]
    )
    assert "https://docs.python.org/" in (
        web_context["content"]
    )
    assert "Official Python documentation." in (
        web_context["content"]
    )
    assert (
        "Original question: "
        "latest Python information"
        in web_context["content"]
    )
    assert (
        "Search query used: "
        "latest Python information"
        in web_context["content"]
    )
    assert (
        "Current-information request: False"
        in web_context["content"]
    )


def test_web_mode_searches_with_current_information_query():
    chatbot = _create_test_chatbot()
    chatbot.search_query_builder._current_year = (
        lambda: 2026
    )
    requested_queries = []

    class FakeWebSearchService:
        max_results = 5

        def search(self, query, time_range=None):
            assert time_range == "year"
            requested_queries.append(query)
            return [
                WebSearchResult(
                    title="Current GTA 6 news",
                    url="https://example.com/gta-news",
                    content="Recent GTA 6 information.",
                )
            ]

    chatbot.web_search_service = (
        FakeWebSearchService()
    )
    chatbot.web_enabled = True

    messages = chatbot._add_web_context(
        "Hva er siste nytt om GTA 6?",
        chatbot.messages.copy(),
    )

    assert requested_queries == [
        "GTA 6 latest news 2026"
    ]

    web_context = messages[1]["content"]
    assert "TEMPORAL GROUNDING" in web_context
    assert (
        "Dagens dato i Europe/Oslo er "
        in web_context
    )
    assert (
        "Original question: "
        "Hva er siste nytt om GTA 6?"
        in web_context
    )
    assert (
        "Search query used: GTA 6 latest news 2026"
        in web_context
    )
    assert (
        "Current-information request: True"
        in web_context
    )
    assert chatbot.last_web_current_information is True
    assert chatbot.last_web_context == web_context


def test_current_web_query_adds_temporal_grounding(
    monkeypatch,
):
    class FakeDateTime:
        @classmethod
        def now(cls, tz):
            assert tz.key == "Europe/Oslo"

            return datetime(
                2026,
                12,
                1,
                12,
                0,
                tzinfo=tz,
            )

    monkeypatch.setattr(
        chatbot_module,
        "datetime",
        FakeDateTime,
    )

    chatbot = _create_test_chatbot()
    monkeypatch.setattr(
        chatbot.search_query_builder,
        "_current_year",
        lambda: 2026,
    )

    class FakeWebSearchService:
        max_results = 5

        def search(
            self,
            query,
            time_range=None,
        ):
            assert query == (
                "Zelda latest news 2026"
            )
            assert time_range == "year"

            return [
                WebSearchResult(
                    title="Nintendo news",
                    url="https://example.com/news",
                    content=(
                        "The game launched on "
                        "November 5, 2026."
                    ),
                )
            ]

    chatbot.web_search_service = (
        FakeWebSearchService()
    )
    chatbot.web_enabled = True

    messages = chatbot._add_web_context(
        "Hva er siste nytt om Zelda?",
        chatbot.messages.copy(),
    )

    web_context = messages[-1]["content"]

    assert (
        "TEMPORAL GROUNDING"
        in web_context
    )
    assert (
        "Dagens dato i Europe/Oslo er "
        "2026-12-01."
        in web_context
    )
    assert (
        "Datoer før dagens dato beskriver "
        "fortiden."
        in web_context
    )
    assert (
        "Ikke si at noe kommer"
        in web_context
    )
    assert (
        "Hvis en dato allerede har passert"
        in web_context
    )
    assert (
        "bruk fortidsform"
        in web_context
    )
    assert (
        "vil bli tilgjengelig"
        in web_context
    )
    assert (
        "oppdatere tidsformen"
        in web_context
    )


def test_current_answer_uses_temporal_consistency_pass(
    monkeypatch,
):
    chatbot = _create_test_chatbot()
    chatbot.last_web_current_information = True
    chatbot.last_web_context = (
        "Release Date: 5 November 2026"
    )

    calls = []

    def fake_chat(**kwargs):
        calls.append(kwargs)

        return SimpleNamespace(
            message=SimpleNamespace(
                content=(
                    "Spillet ble lansert "
                    "5. november 2026."
                )
            )
        )

    monkeypatch.setattr(
        chatbot_module.ollama,
        "chat",
        fake_chat,
    )

    result = (
        chatbot._apply_temporal_consistency(
            "Spillet blir lansert "
            "5. november 2026."
        )
    )

    assert result == (
        "Spillet ble lansert "
        "5. november 2026."
    )
    assert len(calls) == 1


def test_chat_saves_temporally_reviewed_answer(
    monkeypatch,
):
    chatbot = _create_test_chatbot()
    chatbot.last_web_current_information = True
    chatbot.last_web_context = "Release date source"
    chatbot._begin_chat_turn = lambda _message: []
    saved_messages = []
    chatbot._save_assistant_message = (
        saved_messages.append
    )
    calls = []

    def fake_chat(**kwargs):
        calls.append(kwargs)

        content = (
            "Draft with future tense."
            if len(calls) == 1
            else "Reviewed answer."
        )

        return SimpleNamespace(
            message=SimpleNamespace(
                content=content
            )
        )

    monkeypatch.setattr(
        chatbot_module.ollama,
        "chat",
        fake_chat,
    )

    result = chatbot.chat("Question")

    assert result == "Reviewed answer."
    assert saved_messages == ["Reviewed answer."]
    assert len(calls) == 2


def test_chat_uses_shared_call_with_existing_client(monkeypatch):
    chatbot = _create_test_chatbot()
    messages = [{"role": "user", "content": "synthetic"}]
    saved = []
    chatbot._begin_chat_turn = lambda text: messages
    chatbot._save_assistant_message = saved.append
    calls = []
    shared = chatbot_module.call_chat

    def observe_shared(client, *, model, messages):
        calls.append((client, model, messages))
        return shared(client, model=model, messages=messages)

    def fake_chat(**kwargs):
        assert kwargs == {"model": chatbot_module.MODEL, "messages": messages}
        return SimpleNamespace(message=SimpleNamespace(content="synthetic reply"))

    monkeypatch.setattr(chatbot_module, "call_chat", observe_shared)
    monkeypatch.setattr(chatbot_module.ollama, "chat", fake_chat)

    assert chatbot.chat("synthetic") == "synthetic reply"
    assert calls == [(chatbot_module.ollama, chatbot_module.MODEL, messages)]
    assert saved == ["synthetic reply"]


def test_chat_preserves_model_error_and_does_not_save_answer(monkeypatch):
    chatbot = _create_test_chatbot()
    chatbot._begin_chat_turn = lambda text: []
    saved = []
    chatbot._save_assistant_message = saved.append
    failure = RuntimeError("synthetic model failure")

    def fail_chat(**kwargs):
        raise failure

    monkeypatch.setattr(chatbot_module.ollama, "chat", fail_chat)
    try:
        chatbot.chat("synthetic")
    except RuntimeError as error:
        assert error is failure
    else:
        raise AssertionError("model error did not propagate")
    assert saved == []


def test_chat_preserves_memory_and_rag_orchestration(monkeypatch):
    chatbot = _create_test_chatbot()
    chatbot.conversation_id = None
    chatbot.web_enabled = False
    events = []

    def create_conversation():
        events.append("create_conversation")
        return "synthetic-conversation"

    def save_message(conversation_id, role, content):
        events.append(("save", conversation_id, role, content))

    def search_memories(**kwargs):
        events.append("search_memories")
        return []

    def create_embedding(text):
        events.append(("embedding", text))
        return [0.1]

    def search_documents(text):
        events.append(("rag", text))
        return []

    def fake_chat(**kwargs):
        events.append("model")
        return SimpleNamespace(message=SimpleNamespace(content="synthetic reply"))

    chatbot.memory = SimpleNamespace(
        create_conversation=create_conversation,
        save_message=save_message,
        search_memories=search_memories,
    )
    chatbot.embedding_service = SimpleNamespace(create_embedding=create_embedding)
    chatbot.document_rag = SimpleNamespace(search=search_documents)
    monkeypatch.setattr(chatbot_module.ollama, "chat", fake_chat)

    assert chatbot.chat("synthetic") == "synthetic reply"
    assert events == [
        "create_conversation",
        ("save", "synthetic-conversation", "user", "synthetic"),
        ("embedding", "synthetic"),
        "search_memories",
        ("rag", "synthetic"),
        "model",
        ("save", "synthetic-conversation", "assistant", "synthetic reply"),
    ]


def test_non_current_answer_skips_consistency_pass(
    monkeypatch,
):
    chatbot = _create_test_chatbot()
    chatbot.last_web_current_information = False

    def fail_chat(**_kwargs):
        raise AssertionError(
            "Consistency model should not run."
        )

    monkeypatch.setattr(
        chatbot_module.ollama,
        "chat",
        fail_chat,
    )

    result = (
        chatbot._apply_temporal_consistency(
            "Vanlig svar."
        )
    )

    assert result == "Vanlig svar."


def test_non_current_web_query_does_not_add_temporal_grounding():
    chatbot = _create_test_chatbot()
    chatbot.last_web_current_information = True
    chatbot.last_web_context = "previous web context"

    class FakeWebSearchService:
        max_results = 5

        def search(
            self,
            query,
            time_range=None,
        ):
            assert query == (
                "Fortell historien til "
                "Ocarina of Time"
            )
            assert time_range is None

            return [
                WebSearchResult(
                    title="Game history",
                    url="https://example.com/history",
                    content="Historical information.",
                )
            ]

    chatbot.web_search_service = (
        FakeWebSearchService()
    )
    chatbot.web_enabled = True

    messages = chatbot._add_web_context(
        (
            "Fortell historien til "
            "Ocarina of Time"
        ),
        chatbot.messages.copy(),
    )

    web_context = messages[-1]["content"]

    assert (
        "TEMPORAL GROUNDING"
        not in web_context
    )
    assert (
        "WEB SEARCH RESULTS"
        in web_context
    )
    assert chatbot.last_web_current_information is False
    assert chatbot.last_web_context == web_context


def test_web_mode_handles_no_results():
    chatbot = _create_test_chatbot()

    class FakeWebSearchService:
        max_results = 5

        def search(self, query, time_range=None):
            return []

    chatbot.web_search_service = (
        FakeWebSearchService()
    )
    chatbot.web_enabled = True

    messages = chatbot._add_web_context(
        "something obscure",
        chatbot.messages.copy(),
    )

    assert messages == chatbot.messages


def test_web_mode_can_be_disabled_after_being_enabled():
    chatbot = _create_test_chatbot()

    class FakeWebSearchService:
        max_results = 5

        def search(self, query, time_range=None):
            raise AssertionError(
                "Web search should not run "
                "after web mode is disabled."
            )

    chatbot.web_search_service = (
        FakeWebSearchService()
    )
    chatbot.web_enabled = True

    chatbot.set_web_enabled(False)

    assert chatbot.web_enabled is False

    messages = chatbot._add_web_context(
        "current information",
        chatbot.messages.copy(),
    )

    assert messages == chatbot.messages


def test_web_context_stores_web_sources():
    chatbot = _create_test_chatbot()

    class FakeWebSearchService:
        max_results = 5

        def search(self, query, time_range=None):
            return [
                WebSearchResult(
                    title="Python Documentation",
                    url="https://docs.python.org/",
                    content=(
                        "Official Python documentation."
                    ),
                ),
                WebSearchResult(
                    title="Python Release",
                    url="https://www.python.org/",
                    content="Official Python website.",
                ),
            ]

    chatbot.web_search_service = (
        FakeWebSearchService()
    )
    chatbot.web_enabled = True
    chatbot.last_web_sources = []

    chatbot._add_web_context(
        "Python 3.13",
        chatbot.messages.copy(),
    )

    assert chatbot.last_web_sources == [
        {
            "title": "Python Documentation",
            "url": "https://docs.python.org/",
        },
        {
            "title": "Python Release",
            "url": "https://www.python.org/",
        },
    ]


def test_local_mode_clears_web_sources():
    chatbot = _create_test_chatbot()

    chatbot.web_enabled = False
    chatbot.last_web_sources = [
        {
            "title": "Old source",
            "url": "https://example.com/",
        }
    ]

    messages = chatbot._add_web_context(
        "Local question",
        chatbot.messages.copy(),
    )

    assert messages == chatbot.messages
    assert chatbot.last_web_sources == []
