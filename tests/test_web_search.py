import io
import json

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from src.web_search import (
    OllamaWebSearchProvider,
    SearXNGWebSearchProvider,
    WebSearchResult,
    WebSearchService,
)


def test_searxng_provider_returns_normalized_results():
    payload = {
        "results": [
            {
                "title": "Python Documentation",
                "url": "https://docs.python.org/",
                "content": (
                    "Official Python documentation."
                ),
                "publishedDate": "2026-11-30T12:00:00Z",
                "score": 2.5,
                "engines": ["python-docs", "duckduckgo"],
            },
            {
                "title": "Ollama Documentation",
                "url": "https://docs.ollama.com/",
                "content": (
                    "Official Ollama documentation."
                ),
            },
        ]
    }

    requested = {}

    def fake_opener(url, timeout):
        requested["url"] = url
        requested["timeout"] = timeout

        return io.BytesIO(
            json.dumps(payload).encode("utf-8")
        )

    provider = SearXNGWebSearchProvider(
        base_url="http://localhost:8080/",
        timeout=9.0,
        opener=fake_opener,
    )

    results = provider.search(
        query="Python Ollama",
        max_results=1,
    )

    assert requested["timeout"] == 9.0
    assert requested["url"].startswith(
        "http://localhost:8080/search?"
    )
    assert "q=Python+Ollama" in requested["url"]
    assert "format=json" in requested["url"]
    assert "time_range=" not in requested["url"]

    assert results == [
        WebSearchResult(
            title="Python Documentation",
            url="https://docs.python.org/",
            content=(
                "Official Python documentation."
            ),
            published_date="2026-11-30T12:00:00Z",
            source_score=2.5,
            engines=("python-docs", "duckduckgo"),
        )
    ]


def test_searxng_provider_adds_time_range():
    payload = {
        "results": [
            {
                "title": "Current result",
                "url": "https://example.com/current",
                "content": "Recent information.",
            }
        ]
    }

    requested = {}

    def fake_opener(url, timeout):
        requested["url"] = url

        return io.BytesIO(
            json.dumps(payload).encode("utf-8")
        )

    provider = SearXNGWebSearchProvider(
        opener=fake_opener
    )

    provider.search(
        query="current information",
        max_results=3,
        time_range="year",
    )

    assert "time_range=year" in (
        requested["url"]
    )


def test_searxng_provider_ignores_invalid_results():
    payload = {
        "results": [
            {
                "title": "",
                "url": "https://example.com/empty-title",
                "content": "Ignored.",
            },
            {
                "title": "Missing URL",
                "url": "",
                "content": "Ignored.",
            },
            {
                "title": "Valid result",
                "url": "https://example.com/valid",
                "content": "Included.",
            },
        ]
    }

    def fake_opener(url, timeout):
        return io.BytesIO(
            json.dumps(payload).encode("utf-8")
        )

    provider = SearXNGWebSearchProvider(
        opener=fake_opener
    )

    results = provider.search(
        query="test",
        max_results=5,
    )

    assert results == [
        WebSearchResult(
            title="Valid result",
            url="https://example.com/valid",
            content="Included.",
        )
    ]


def test_ollama_provider_returns_normalized_results():
    fake_response = SimpleNamespace(
        results=[
            SimpleNamespace(
                title="Ollama Documentation",
                url="https://docs.ollama.com/",
                content="Ollama documentation.",
            )
        ]
    )

    provider = OllamaWebSearchProvider()

    with patch(
        "src.web_search.ollama.web_search",
        return_value=fake_response,
    ) as mock_search:
        results = provider.search(
            query="Ollama",
            max_results=3,
            time_range="year",
        )

    mock_search.assert_called_once_with(
        query="Ollama",
        max_results=3,
    )

    assert results == [
        WebSearchResult(
            title="Ollama Documentation",
            url="https://docs.ollama.com/",
            content="Ollama documentation.",
        )
    ]


def test_web_search_uses_searxng_by_default():
    service = WebSearchService()

    assert isinstance(
        service.provider,
        SearXNGWebSearchProvider,
    )


def test_web_search_uses_injected_provider():
    calls = []

    class FakeProvider:
        def search(
            self,
            query,
            max_results,
            time_range=None,
        ):
            calls.append(
                (query, max_results, time_range)
            )

            return [
                WebSearchResult(
                    title="Test result",
                    url="https://example.com/",
                    content="Test content.",
                )
            ]

    service = WebSearchService(
        max_results=2,
        provider=FakeProvider(),
    )

    results = service.search(
        "  provider test  "
    )

    assert calls == [
        ("provider test", 2, None)
    ]

    assert results == [
        WebSearchResult(
            title="Test result",
            url="https://example.com/",
            content="Test content.",
        )
    ]


def test_web_search_passes_time_range_to_provider():
    calls = []

    class FakeProvider:
        def search(
            self,
            query,
            max_results,
            time_range=None,
        ):
            calls.append(
                (query, max_results, time_range)
            )
            return []

    service = WebSearchService(
        max_results=3,
        provider=FakeProvider(),
    )

    service.search(
        "current test",
        time_range="year",
    )

    assert calls == [
        ("current test", 3, "year")
    ]


def test_web_search_rejects_empty_query():
    service = WebSearchService()

    with pytest.raises(
        ValueError,
        match="Search query cannot be empty",
    ):
        service.search("   ")


@pytest.mark.parametrize(
    "max_results",
    [0, 11],
)
def test_web_search_rejects_invalid_max_results(
    max_results,
):
    with pytest.raises(
        ValueError,
        match=(
            "max_results must be between 1 and 10"
        ),
    ):
        WebSearchService(
            max_results=max_results
        )
