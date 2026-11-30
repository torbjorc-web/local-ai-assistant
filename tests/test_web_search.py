from types import SimpleNamespace
from unittest.mock import patch

import pytest

from src.web_search import (
    WebSearchResult,
    WebSearchService,
)


def test_web_search_returns_normalized_results():
    fake_response = SimpleNamespace(
        results=[
            SimpleNamespace(
                title="Python Documentation",
                url="https://docs.python.org/",
                content="Python documentation example.",
            ),
            SimpleNamespace(
                title="Ollama Documentation",
                url="https://docs.ollama.com/",
                content="Ollama documentation example.",
            ),
        ]
    )

    service = WebSearchService(
        max_results=2
    )

    with patch(
        "src.web_search.ollama.web_search",
        return_value=fake_response,
    ) as mock_search:
        results = service.search(
            "Python Ollama"
        )

    mock_search.assert_called_once_with(
        query="Python Ollama",
        max_results=2,
    )

    assert results == [
        WebSearchResult(
            title="Python Documentation",
            url="https://docs.python.org/",
            content="Python documentation example.",
        ),
        WebSearchResult(
            title="Ollama Documentation",
            url="https://docs.ollama.com/",
            content="Ollama documentation example.",
        ),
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
        match="max_results must be between 1 and 10",
    ):
        WebSearchService(
            max_results=max_results
        )