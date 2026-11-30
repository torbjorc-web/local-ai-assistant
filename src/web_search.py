from dataclasses import dataclass

import ollama


@dataclass(frozen=True)
class WebSearchResult:
    title: str
    url: str
    content: str


class WebSearchService:
    def __init__(self, max_results: int = 5):
        if not 1 <= max_results <= 10:
            raise ValueError(
                "max_results must be between 1 and 10."
            )

        self.max_results = max_results

    def search(
        self,
        query: str,
    ) -> list[WebSearchResult]:
        query = query.strip()

        if not query:
            raise ValueError(
                "Search query cannot be empty."
            )

        response = ollama.web_search(
            query=query,
            max_results=self.max_results,
        )

        results = []

        for result in response.results:
            results.append(
                WebSearchResult(
                    title=result.title,
                    url=result.url,
                    content=result.content,
                )
            )

        return results