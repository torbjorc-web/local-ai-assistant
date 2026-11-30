import json
import os

from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlencode
from urllib.request import urlopen

import ollama


@dataclass(frozen=True)
class WebSearchResult:
    title: str
    url: str
    content: str


class WebSearchProvider(Protocol):
    def search(
        self,
        query: str,
        max_results: int,
    ) -> list[WebSearchResult]:
        """Run a web search and return normalized results."""


class SearXNGWebSearchProvider:
    def __init__(
        self,
        base_url: str | None = None,
        timeout: float = 15.0,
        opener=urlopen,
    ):
        configured_url = (
            base_url
            or os.getenv("SEARXNG_URL")
            or "http://localhost:8080"
        )

        self.base_url = configured_url.rstrip("/")
        self.timeout = timeout
        self.opener = opener

    def search(
        self,
        query: str,
        max_results: int,
    ) -> list[WebSearchResult]:
        parameters = urlencode(
            {
                "q": query,
                "format": "json",
            }
        )

        search_url = (
            f"{self.base_url}/search?{parameters}"
        )

        with self.opener(
            search_url,
            timeout=self.timeout,
        ) as response:
            payload = json.load(response)

        raw_results = payload.get("results", [])

        return [
            WebSearchResult(
                title=str(
                    result.get("title", "")
                ).strip(),
                url=str(
                    result.get("url", "")
                ).strip(),
                content=str(
                    result.get("content", "")
                ).strip(),
            )
            for result in raw_results[:max_results]
            if result.get("title")
            and result.get("url")
        ]


class OllamaWebSearchProvider:
    def search(
        self,
        query: str,
        max_results: int,
    ) -> list[WebSearchResult]:
        response = ollama.web_search(
            query=query,
            max_results=max_results,
        )

        return [
            WebSearchResult(
                title=result.title,
                url=result.url,
                content=result.content,
            )
            for result in response.results
        ]


class WebSearchService:
    def __init__(
        self,
        max_results: int = 5,
        provider: WebSearchProvider | None = None,
    ):
        if not 1 <= max_results <= 10:
            raise ValueError(
                "max_results must be between 1 and 10."
            )

        self.max_results = max_results
        self.provider = (
            provider
            if provider is not None
            else SearXNGWebSearchProvider()
        )

    def search(
        self,
        query: str,
    ) -> list[WebSearchResult]:
        query = query.strip()

        if not query:
            raise ValueError(
                "Search query cannot be empty."
            )

        return self.provider.search(
            query=query,
            max_results=self.max_results,
        )
