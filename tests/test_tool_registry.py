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


@pytest.mark.anyio
async def test_registry_validates_nested_array_object_required_fields():
    async def handler(**arguments):
        return {"ok": True}

    registry = ToolRegistry()

    registry.register(
        ToolDefinition(
            name="nested_test",
            description="Test nested schema validation.",
            parameters={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "operations": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "quantity": {
                                    "type": "integer",
                                },
                            },
                            "required": [
                                "quantity",
                            ],
                        },
                    },
                },
                "required": [
                    "operations",
                ],
            },
            handler=handler,
            read_only=True,
        )
    )

    with pytest.raises(
        ToolArgumentsError,
        match="quantity",
    ):
        await registry.execute(
            "nested_test",
            {
                "operations": [
                    {},
                ],
            },
        )


@pytest.mark.anyio
async def test_registry_rejects_nested_additional_properties():
    async def handler(**arguments):
        return {"ok": True}

    registry = ToolRegistry()

    registry.register(
        ToolDefinition(
            name="nested_test",
            description="Nested schema test.",
            parameters={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "operations": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {
                                "quantity": {
                                    "type": "integer",
                                },
                            },
                            "required": ["quantity"],
                        },
                    },
                },
                "required": ["operations"],
            },
            handler=handler,
        )
    )

    with pytest.raises(ToolArgumentsError):
        await registry.execute(
            "nested_test",
            {
                "operations": [
                    {
                        "quantity": 1,
                        "unexpected": True,
                    },
                ],
            },
        )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("arguments", "valid"),
    [
        ({"operations": [{"quantity": 1}], "intent": None}, True),
        ({"operations": [{"quantity": 1}], "intent": "abc"}, True),
        ({"operations": "not-an-array"}, False),
        ({"operations": [{"quantity": True}]}, False),
        ({"operations": [{"quantity": 0}]}, False),
        ({"operations": [{"quantity": 1}], "intent": "abcd"}, False),
        ({"operations": [{"quantity": 1}], "intent": 42}, False),
    ],
)
async def test_registry_validates_nested_schema_constraints(arguments, valid):
    registry = ToolRegistry()
    calls = []

    def handler(**kwargs):
        calls.append(kwargs)
        return {"ok": True}

    registry.register(ToolDefinition(
        name="nested_test",
        description="Nested constraints.",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "operations": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "quantity": {"type": "integer", "exclusiveMinimum": 0},
                        },
                        "required": ["quantity"],
                        "additionalProperties": False,
                    },
                },
                "intent": {
                    "anyOf": [{"type": "string", "maxLength": 3}, {"type": "null"}],
                },
            },
            "required": ["operations"],
        },
        handler=handler,
    ))

    if valid:
        assert await registry.execute("nested_test", arguments) == {"ok": True}
        assert calls == [arguments]
    else:
        with pytest.raises(ToolArgumentsError):
            await registry.execute("nested_test", arguments)
        assert calls == []


@pytest.mark.anyio
async def test_registry_rejects_unspecified_top_level_arguments_by_default():
    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="test",
        description="Default argument policy.",
        parameters={"type": "object", "properties": {}},
        handler=lambda **kwargs: {},
    ))

    with pytest.raises(ToolArgumentsError, match="Unsupported arguments: unexpected"):
        await registry.execute("test", {"unexpected": True})


@pytest.mark.anyio
async def test_registry_accepts_explicitly_allowed_additional_arguments():
    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="test",
        description="Explicit additional arguments.",
        parameters={"type": "object", "properties": {}, "additionalProperties": True},
        handler=lambda **kwargs: kwargs,
    ))

    assert await registry.execute("test", {"extra": True}) == {"extra": True}


@pytest.mark.anyio
async def test_registry_reports_invalid_schema():
    from src.tools.registry import ToolRegistryError

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="invalid",
        description="Invalid schema.",
        parameters={"type": "not-a-json-schema-type"},
        handler=lambda **kwargs: {},
    ))

    with pytest.raises(ToolRegistryError, match="Tool parameter schema is invalid"):
        await registry.execute("invalid")
