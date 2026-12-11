from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

import jsonschema

ToolHandler = Callable[..., Mapping[str, Any] | Awaitable[Mapping[str, Any]]]


class ToolRegistryError(RuntimeError):
    """Base error for tool registration and execution."""


class ToolAlreadyRegisteredError(ToolRegistryError):
    """Raised when a tool name is registered more than once."""


class ToolNotFoundError(ToolRegistryError):
    """Raised when an unknown tool is requested."""


class ToolArgumentsError(ToolRegistryError):
    """Raised when tool arguments are missing or unsupported."""


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler
    read_only: bool = True
    controlled_execution: bool = False

    def as_ollama_tool(self) -> dict[str, Any]:
        """Return the JSON schema expected by Ollama tool calling."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    """Explicit allow-list of tools that models may request."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        name = tool.name.strip()
        if not name:
            raise ValueError("Tool name must not be empty.")
        if name in self._tools:
            raise ToolAlreadyRegisteredError(f"Tool already registered: {name}")
        self._tools[name] = tool

    def get(self, name: str) -> ToolDefinition:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise ToolNotFoundError(f"Unknown tool: {name}") from exc

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._tools))

    def ollama_tools(self) -> list[dict[str, Any]]:
        return [self._tools[name].as_ollama_tool() for name in sorted(self._tools)]

    async def execute(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        allow_write: bool = False,
        allow_controlled_execution: bool = False,
    ) -> dict[str, Any]:
        tool = self.get(name)
        controlled_execution_allowed = (
            tool.controlled_execution
            and allow_controlled_execution
        )

        if (
            not tool.read_only
            and not controlled_execution_allowed
            and not allow_write
        ):
            raise ToolRegistryError(f"Tool requires write approval: {name}")

        supplied = dict(arguments or {})
        _validate_arguments(tool.parameters, supplied)

        try:
            result = tool.handler(**supplied)
            if inspect.isawaitable(result):
                result = await result
        except TypeError as exc:
            raise ToolArgumentsError(f"Invalid arguments for {name}: {exc}") from exc

        if not isinstance(result, Mapping):
            raise ToolRegistryError(f"Tool returned a non-object result: {name}")
        return dict(result)


def _validate_arguments(schema: Mapping[str, Any], arguments: Mapping[str, Any]) -> None:
    effective_schema = dict(schema)
    effective_schema.setdefault("additionalProperties", False)
    try:
        jsonschema.validate(instance=dict(arguments), schema=effective_schema)
    except jsonschema.ValidationError as exc:
        if not exc.absolute_path and exc.validator == "required":
            missing = [name for name in exc.validator_value if name not in arguments]
            raise ToolArgumentsError(
                f"Missing required arguments: {', '.join(missing)}"
            ) from exc
        if not exc.absolute_path and exc.validator == "additionalProperties":
            properties = exc.schema.get("properties", {})
            if not exc.schema.get("patternProperties"):
                unknown = sorted(set(arguments) - set(properties))
                raise ToolArgumentsError(
                    f"Unsupported arguments: {', '.join(unknown)}"
                ) from exc
        path = ".".join(str(part) for part in exc.absolute_path)
        if path:
            message = f"Invalid argument at {path}: {exc.message}"
        else:
            message = f"Invalid arguments: {exc.message}"
        raise ToolArgumentsError(message) from exc
    except jsonschema.SchemaError as exc:
        raise ToolRegistryError("Tool parameter schema is invalid.") from exc
