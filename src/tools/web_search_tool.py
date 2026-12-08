from src.tools.registry import ToolDefinition
from src.web_search import WebSearchService
from src.web_result_ranker import WebResultRanker


WEB_SEARCH_TOOL_NAME = "web_search"


def create_web_search_tool(
    search_service: WebSearchService | None = None,
    result_ranker: WebResultRanker | None = None,
) -> ToolDefinition:
    service = (
        search_service
        if search_service is not None
        else WebSearchService()
    )
    ranker = (
        result_ranker
        if result_ranker is not None
        else WebResultRanker()
    )

    async def web_search(
        query: str,
    ) -> dict:
        results = service.search(query)

        results = ranker.rank(
            results,
            query=query,
            current_information=True,
            max_results=len(results),
        )

        return {
            "query": query,
            "results": [
                {
                    "title": result.title,
                    "url": result.url,
                    "content": result.content,
                }
                for result in results
            ],
        }

    return ToolDefinition(
        name=WEB_SEARCH_TOOL_NAME,
        description=(
            "Search the web for current information. "
            "This tool is read-only."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "query": {
                    "type": "string",
                },
            },
            "required": [
                "query",
            ],
        },
        handler=web_search,
        read_only=True,
    )
