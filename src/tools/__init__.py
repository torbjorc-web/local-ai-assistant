from src.tools.ego_browser_tool import (
    EGO_READ_PAGE_TOOL_NAME,
    ego_read_page,
    register_ego_browser_tools,
)
from src.tools.registry import (
    ToolAlreadyRegisteredError,
    ToolArgumentsError,
    ToolDefinition,
    ToolNotFoundError,
    ToolRegistry,
    ToolRegistryError,
)


def create_default_tool_registry() -> ToolRegistry:
    registry = ToolRegistry()
    register_ego_browser_tools(registry)
    return registry


__all__ = [
    "EGO_READ_PAGE_TOOL_NAME",
    "ToolAlreadyRegisteredError",
    "ToolArgumentsError",
    "ToolDefinition",
    "ToolNotFoundError",
    "ToolRegistry",
    "ToolRegistryError",
    "create_default_tool_registry",
    "ego_read_page",
    "register_ego_browser_tools",
]
