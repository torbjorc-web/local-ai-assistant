from __future__ import annotations

import pytest

from src.tools.registry import (
    ToolAlreadyRegisteredError,
    ToolArgumentsError,
    ToolDefinition,
    ToolNotFoundError,
    ToolRegistry,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def make_tool(handler):
    return ToolDefinition(
        name="read_demo",
        description="Read demo data.",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["value"],
            "properties": {"value": {"type": "string"}},
        },
        handler=handler,
        read_only=True,
    )


def test_register_and_export_ollama_schema():
    registry = ToolRegistry()
    registry.register(make_tool(lambda value: {"value": value}))
    schema = registry.ollama_tools()[0]
    assert schema["type"] == "function"
    assert schema["function"]["name"] == "read_demo"
    assert schema["function"]["parameters"]["required"] == ["value"]


def test_duplicate_registration_is_rejected():
    registry = ToolRegistry()
    tool = make_tool(lambda value: {"value": value})
    registry.register(tool)
    with pytest.raises(ToolAlreadyRegisteredError):
        registry.register(tool)


@pytest.mark.anyio
async def test_execute_async_tool():
    async def handler(value: str):
        return {"value": value.upper()}

    registry = ToolRegistry()
    registry.register(make_tool(handler))
    assert await registry.execute("read_demo", {"value": "hello"}) == {"value": "HELLO"}


@pytest.mark.anyio
async def test_unknown_tool_is_rejected():
    registry = ToolRegistry()
    with pytest.raises(ToolNotFoundError):
        await registry.execute("missing")


@pytest.mark.anyio
async def test_missing_and_unknown_arguments_are_rejected():
    registry = ToolRegistry()
    registry.register(make_tool(lambda value: {"value": value}))
    with pytest.raises(ToolArgumentsError, match="Missing required"):
        await registry.execute("read_demo", {})
    with pytest.raises(ToolArgumentsError, match="Unsupported"):
        await registry.execute("read_demo", {"value": "ok", "extra": True})
