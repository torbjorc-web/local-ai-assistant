from __future__ import annotations

from typing import Any

from src.services import EgoBrowserService
from src.tools.registry import ToolDefinition, ToolRegistry

EGO_READ_PAGE_TOOL_NAME = "ego_read_page"


async def ego_read_page(
    url: str,
    full_page: bool = False,
    task_name: str = "Local AI browser read",
) -> dict[str, Any]:
    """Read a public webpage through ego(lite) without modifying it."""
    async with EgoBrowserService() as ego:
        result = await ego.read_page(
            url,
            full_page=full_page,
            task_name=task_name,
        )

    return {
        "task_space_id": result.task_space_id,
        "page": result.page,
        "title": result.title,
        "url": result.url,
        "snapshot": result.snapshot,
    }


def register_ego_browser_tools(registry: ToolRegistry, *, handler=ego_read_page) -> None:
    registry.register(
        ToolDefinition(
            name=EGO_READ_PAGE_TOOL_NAME,
            description=(
                "Read a public HTTP or HTTPS webpage in ego(lite) and return "
                "its title, final URL, and semantic page snapshot. This tool is read-only."
            ),
            parameters={
                "type": "object",
                "additionalProperties": False,
                "required": ["url"],
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "Public HTTP or HTTPS URL to open.",
                    },
                    "full_page": {
                        "type": "boolean",
                        "description": "Capture the full semantic page instead of the viewport.",
                        "default": False,
                    },
                    "task_name": {
                        "type": "string",
                        "description": "Short descriptive name for the browser task.",
                        "default": "Local AI browser read",
                    },
                },
            },
            handler=handler,
            read_only=True,
        )
    )
