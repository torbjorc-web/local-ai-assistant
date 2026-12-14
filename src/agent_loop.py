from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Protocol

from src.tools.registry import (
    ToolArgumentsError,
    ToolNotFoundError,
    ToolRegistry,
    ToolRegistryError,
)

MAX_TOOL_RESULT_CHARS = 20_000
_TOOL_RESULT_TRUNCATION_MARKER = "\n[Tool result truncated]"


class ChatModel(Protocol):
    def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> Any:
        ...


@dataclass(frozen=True, slots=True)
class AgentToolExecution:
    name: str
    arguments: dict[str, Any]
    result: dict[str, Any]


@dataclass(frozen=True, slots=True)
class AgentLoopResult:
    content: str
    messages: list[dict[str, Any]]
    tool_executions: list[AgentToolExecution] = field(
        default_factory=list
    )
    rounds: int = 0


class AgentLoopError(RuntimeError):
    """Base error for a failed agent run."""


class AgentModelError(AgentLoopError):
    """Raised when the model call fails or returns an invalid response."""


class AgentToolError(AgentLoopError):
    """Raised when a tool call is invalid or fails."""


class AgentPermissionError(AgentLoopError):
    """Raised when a tool is not permitted in AgentLoop v1."""


class AgentEmptyResponseError(AgentLoopError):
    """Raised when the model returns neither content nor tool calls."""


class AgentMaxRoundsError(AgentLoopError):
    """Raised when the model requests more rounds than are allowed."""


class AgentLoop:
    def __init__(
        self,
        *,
        model: str,
        registry: ToolRegistry,
        chat_model: ChatModel,
        max_rounds: int = 5,
        allow_controlled_execution: bool = False,
    ) -> None:
        if isinstance(max_rounds, bool) or not isinstance(max_rounds, int):
            raise TypeError("max_rounds must be an integer.")
        if max_rounds < 1:
            raise ValueError("max_rounds must be at least 1.")

        self._model = model
        self._registry = registry
        self._chat_model = chat_model
        self._max_rounds = max_rounds
        self._allow_controlled_execution = (
            allow_controlled_execution
        )

    async def execute_tool(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> dict:
        return await self._registry.execute(
            name,
            arguments,
        )

    async def run(
        self,
        messages: list[dict[str, Any]],
        *,
        allowed_tools: Sequence[str] | None = None,
    ) -> AgentLoopResult:
        working_messages = deepcopy(messages)
        executions: list[AgentToolExecution] = []
        ollama_tools = self._registry.ollama_tools()

        if allowed_tools is not None:
            allowed_tool_names = set(allowed_tools)

            ollama_tools = [
                tool
                for tool in ollama_tools
                if tool["function"]["name"] in allowed_tool_names
            ]

        for round_number in range(1, self._max_rounds + 1):
            try:
                response = await asyncio.to_thread(
                    self._chat_model.chat,
                    model=self._model,
                    messages=working_messages,
                    tools=ollama_tools,
                )
            except Exception as exc:
                raise AgentModelError("Model call failed.") from exc

            response_message = _get_value(response, "message")
            assistant_message = _normalize_message(response_message)
            working_messages.append(assistant_message)

            tool_calls = _extract_tool_calls(assistant_message)
            if not tool_calls:
                content = assistant_message.get("content", "").strip()
                if not content:
                    raise AgentEmptyResponseError(
                        "Model returned neither content nor tool calls."
                    )

                return AgentLoopResult(
                    content=content,
                    messages=working_messages,
                    tool_executions=executions,
                    rounds=round_number,
                )

            for name, arguments in tool_calls:
                if (
                    allowed_tools is not None
                    and name not in allowed_tool_names
                ):
                    raise AgentPermissionError(
                        f"Tool is not allowed in this agent run: {name}"
                    )

                try:
                    tool = self._registry.get(name)
                except ToolNotFoundError as exc:
                    raise AgentToolError(
                        f"Unknown tool: {name}"
                    ) from exc

                controlled_execution_allowed = (
                    tool.controlled_execution
                    and self._allow_controlled_execution
                )

                if (
                    not tool.read_only
                    and not controlled_execution_allowed
                ):
                    raise AgentPermissionError(
                        f"Tool is not permitted in v1: {name}"
                    )

                try:
                    result = await self._registry.execute(
                        name,
                        arguments,
                        allow_controlled_execution=(
                            controlled_execution_allowed
                        ),
                    )
                    serialized_result = _serialize_tool_result(result)
                except (ToolArgumentsError, ToolRegistryError) as exc:
                    raise AgentToolError(
                        f"Tool call failed: {name}"
                    ) from exc
                except Exception as exc:
                    raise AgentToolError(
                        f"Tool execution failed: {name}"
                    ) from exc

                executions.append(
                    AgentToolExecution(
                        name=name,
                        arguments=deepcopy(arguments),
                        result=result,
                    )
                )
                working_messages.append(
                    {
                        "role": "tool",
                        "tool_name": name,
                        "content": serialized_result,
                    }
                )

        raise AgentMaxRoundsError(
            f"Agent exceeded {self._max_rounds} rounds."
        )


def _get_value(value: Any, name: str) -> Any:
    if isinstance(value, Mapping):
        return value.get(name)
    return getattr(value, name, None)


def _normalize_message(message: Any) -> dict[str, Any]:
    if isinstance(message, Mapping):
        normalized = deepcopy(dict(message))
    else:
        model_dump = getattr(message, "model_dump", None)
        if callable(model_dump):
            try:
                normalized = model_dump(exclude_none=True)
            except Exception as exc:
                raise AgentModelError(
                    "Model returned an invalid message."
                ) from exc
        else:
            normalized = {
                name: getattr(message, name)
                for name in (
                    "role",
                    "content",
                    "thinking",
                    "images",
                    "tool_name",
                    "tool_calls",
                )
                if hasattr(message, name)
                and getattr(message, name) is not None
            }
            normalized = deepcopy(normalized)

    if not isinstance(normalized, dict):
        raise AgentModelError("Model returned an invalid message.")
    if normalized.get("role") != "assistant":
        raise AgentModelError(
            "Model returned a message with an invalid role."
        )

    content = normalized.get("content")
    if content is None:
        normalized["content"] = ""
    elif not isinstance(content, str):
        raise AgentModelError(
            "Model returned a message with invalid content."
        )

    return normalized


def _extract_tool_calls(
    message: Mapping[str, Any],
) -> list[tuple[str, dict[str, Any]]]:
    raw_tool_calls = message.get("tool_calls") or []
    if (
        not isinstance(raw_tool_calls, Sequence)
        or isinstance(raw_tool_calls, (str, bytes))
    ):
        raise AgentToolError("Model returned invalid tool calls.")

    tool_calls: list[tuple[str, dict[str, Any]]] = []
    for call in raw_tool_calls:
        function = _get_value(call, "function")
        name = _get_value(function, "name")
        arguments = _get_value(function, "arguments")
        if not isinstance(name, str) or not name.strip():
            raise AgentToolError("Model returned a tool call without a name.")
        if not isinstance(arguments, Mapping):
            raise AgentToolError(
                f"Tool arguments must be an object: {name}"
            )
        tool_calls.append((name, dict(arguments)))

    return tool_calls


def _serialize_tool_result(result: dict[str, Any]) -> str:
    content = json.dumps(result, ensure_ascii=False)
    if len(content) <= MAX_TOOL_RESULT_CHARS:
        return content

    content_limit = (
        MAX_TOOL_RESULT_CHARS - len(_TOOL_RESULT_TRUNCATION_MARKER)
    )
    return (
        content[:content_limit]
        + _TOOL_RESULT_TRUNCATION_MARKER
    )
