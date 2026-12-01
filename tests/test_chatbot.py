from datetime import datetime
from types import SimpleNamespace

import src.chatbot as chatbot_module
from src.chatbot import Chatbot
from src.search_query import SearchQueryBuilder
from src.web_search import WebSearchResult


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
        lambda _message: chatbot.messages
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

    return chatbot


def test_local_mode_does_not_use_web_search():
    chatbot = _create_test_chatbot()

    class FakeWebSearchService:
        def search(self, query):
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


def test_web_mode_adds_search_results_to_context():
    chatbot = _create_test_chatbot()

    class FakeWebSearchService:
        def search(self, query):
            assert query == (
                "latest Python information"
            )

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


def test_web_mode_searches_with_current_information_query():
    chatbot = _create_test_chatbot()
    chatbot.search_query_builder._current_year = (
        lambda: 2026
    )
    requested_queries = []

    class FakeWebSearchService:
        def search(self, query):
            requested_queries.append(query)
            return []

    chatbot.web_search_service = (
        FakeWebSearchService()
    )
    chatbot.web_enabled = True

    chatbot._add_web_context(
        "Hva er siste nytt om GTA 6?",
        chatbot.messages.copy(),
    )

    assert requested_queries == [
        "GTA 6 latest news 2026"
    ]


def test_web_mode_handles_no_results():
    chatbot = _create_test_chatbot()

    class FakeWebSearchService:
        def search(self, query):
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
        def search(self, query):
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
        def search(self, query):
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
