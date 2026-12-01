from pathlib import Path

from src.tools.ego_browser_tool import (
    EGO_READ_PAGE_TOOL_NAME,
    ego_read_page,
    register_ego_browser_tools,
)
from src.tools.project_file_tool import (
    PROJECT_READ_FILE_TOOL_NAME,
    create_project_read_file_tool,
)
from src.tools.registry import (
    ToolAlreadyRegisteredError,
    ToolArgumentsError,
    ToolDefinition,
    ToolNotFoundError,
    ToolRegistry,
    ToolRegistryError,
)


def create_default_tool_registry(
    project_root: Path | None = None,
) -> ToolRegistry:
    registry = ToolRegistry()
    register_ego_browser_tools(registry)

    if project_root is not None:
        registry.register(
            create_project_read_file_tool(
                project_root
            )
        )

    return registry


__all__ = [
    "EGO_READ_PAGE_TOOL_NAME",
    "PROJECT_READ_FILE_TOOL_NAME",
    "ToolAlreadyRegisteredError",
    "ToolArgumentsError",
    "ToolDefinition",
    "ToolNotFoundError",
    "ToolRegistry",
    "ToolRegistryError",
    "create_default_tool_registry",
    "create_project_read_file_tool",
    "ego_read_page",
    "register_ego_browser_tools",
]
