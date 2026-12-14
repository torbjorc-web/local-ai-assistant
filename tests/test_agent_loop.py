from __future__ import annotations

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from src.agent_loop import (
    MAX_TOOL_RESULT_CHARS,
    AgentEmptyResponseError,
    AgentLoop,
    AgentModelError,
    AgentMaxRoundsError,
    AgentPermissionError,
    AgentToolError,
)
from src.tools.registry import ToolDefinition, ToolRegistry


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeModel:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def chat(self, *, model, messages, tools):
        self.calls.append(
            {
                "model": model,
                "messages": deepcopy(messages),
                "tools": deepcopy(tools),
            }
        )
        return self.responses.pop(0)


def model_response(content="", tool_calls=None):
    return SimpleNamespace(
        message=SimpleNamespace(
            role="assistant",
            content=content,
            tool_calls=tool_calls or [],
        )
    )


def tool_call(name, arguments):
    return {
        "function": {
            "name": name,
            "arguments": arguments,
        }
    }


def register_tool(
    registry,
    *,
    name="read_demo",
    handler=None,
    read_only=True,
    controlled_execution=False,
    required=("value",),
):
    registry.register(
        ToolDefinition(
            name=name,
            description="Read demo data.",
            parameters={
                "type": "object",
                "additionalProperties": False,
                "required": list(required),
                "properties": {
                    "value": {"type": "string"},
                },
            },
            handler=handler or (lambda value: {"value": value}),
            read_only=read_only,
            controlled_execution=controlled_execution,
        )
    )


@pytest.mark.anyio
async def test_direct_answer_returns_without_executing_tools():
    model = FakeModel([model_response("  Hello.  ")])
    loop = AgentLoop(
        model="test-model",
        registry=ToolRegistry(),
        chat_model=model,
    )

    result = await loop.run([{"role": "user", "content": "Hi"}])

    assert result.content == "Hello."
    assert result.rounds == 1
    assert result.tool_executions == []
    assert model.calls[0]["tools"] == []


@pytest.mark.anyio
async def test_execute_tool_uses_registry():
    registry = ToolRegistry()
    register_tool(registry)
    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=FakeModel([]),
    )

    result = await loop.execute_tool("read_demo", {"value": "hello"})

    assert result == {"value": "hello"}


@pytest.mark.anyio
async def test_run_can_limit_tools_to_allowed_names():
    registry = ToolRegistry()
    register_tool(registry)

    model = FakeModel(
        [
            model_response("Done"),
        ]
    )

    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )

    await loop.run(
        [{"role": "user", "content": "Find it"}],
        allowed_tools=["read_demo"],
    )

    tool_names = [
        tool["function"]["name"]
        for tool in model.calls[0]["tools"]
    ]

    assert tool_names == ["read_demo"]


@pytest.mark.anyio
async def test_run_rejects_tool_call_outside_allowed_tools():
    registry = ToolRegistry()

    register_tool(
        registry,
        name="allowed_demo",
    )
    register_tool(
        registry,
        name="blocked_demo",
    )

    model = FakeModel(
        [
            model_response(
                tool_calls=[
                    tool_call(
                        "blocked_demo",
                        {"value": "hello"},
                    )
                ]
            )
        ]
    )

    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )

    with pytest.raises(AgentPermissionError):
        await loop.run(
            [{"role": "user", "content": "Read it"}],
            allowed_tools=["allowed_demo"],
        )


@pytest.mark.anyio
async def test_tool_call_result_is_returned_to_model_before_final_answer():
    registry = ToolRegistry()
    register_tool(registry)
    model = FakeModel(
        [
            model_response(
                tool_calls=[tool_call("read_demo", {"value": "hello"})]
            ),
            model_response("The value is hello."),
        ]
    )
    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )

    result = await loop.run([{"role": "user", "content": "Read it"}])

    assert result.content == "The value is hello."
    assert result.rounds == 2
    assert len(result.tool_executions) == 1
    assert result.tool_executions[0].result == {"value": "hello"}
    second_messages = model.calls[1]["messages"]
    assert second_messages[-2]["role"] == "assistant"
    assert second_messages[-2]["tool_calls"][0]["function"]["name"] == "read_demo"
    assert second_messages[-1] == {
        "role": "tool",
        "tool_name": "read_demo",
        "content": '{"value": "hello"}',
    }


@pytest.mark.anyio
async def test_job_agent_keeps_advertisement_discovery_available_after_empty_lookup(
    tmp_path,
):
    import sqlite3

    from src.tools import create_job_agent_tool_registry

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE
            )
            """
        )

    registry = create_job_agent_tool_registry(
        db_path=db_path,
    )

    model = FakeModel(
        [
            model_response(
                tool_calls=[
                    tool_call(
                        "job_find_existing",
                        {
                            "position": "Fullstackutvikler",
                            "company": "Oslo universitetssykehus",
                        },
                    )
                ]
            ),
            model_response(
                "Ingen treff."
            ),
        ]
    )

    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )

    result = await loop.run(
        [
            {
                "role": "user",
                "content": (
                    "Finn Fullstackutvikler hos Oslo universitetssykehus "
                    "og sjekk om den allerede finnes i jobbdatabasen"
                ),
            }
        ]
    )

    assert result.tool_executions[0].result == {
        "jobs": [],
    }

    second_tool_names = {
        tool["function"]["name"]
        for tool in model.calls[1]["tools"]
    }

    assert "job_find_advertisement" in second_tool_names


@pytest.mark.anyio
async def test_job_action_queue_result_is_returned_to_model_before_final_answer(
    tmp_path,
):
    import sqlite3

    from src.tools import create_job_agent_tool_registry

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                118,
                "Utvikler - agentisk KI og plattform",
                "Vygruppen",
                None,
                0,
                "Vurderes",
                "Søknadsfrist: Snarest.",
                "Høy",
            ),
        )

    registry = create_job_agent_tool_registry(
        db_path=db_path,
    )

    model = FakeModel(
        [
            model_response(
                tool_calls=[
                    tool_call(
                        "job_get_action_queue",
                        {
                            "today": "2026-12-08",
                        },
                    )
                ]
            ),
            model_response(
                "Vygruppen må prioriteres fordi fristen er snarest."
            ),
        ]
    )

    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )

    result = await loop.run(
        [
            {
                "role": "user",
                "content": "Hva haster i dag?",
            }
        ]
    )

    assert result.content == (
        "Vygruppen må prioriteres fordi fristen er snarest."
    )
    assert result.rounds == 2

    assert len(result.tool_executions) == 1

    execution = result.tool_executions[0]

    assert execution.name == "job_get_action_queue"
    assert execution.arguments == {
        "today": "2026-12-08",
    }

    assert [
        job["JobID"]
        for job in execution.result["jobs"]
    ] == [118]

    second_messages = model.calls[1]["messages"]

    assert second_messages[-1]["role"] == "tool"
    assert second_messages[-1]["tool_name"] == (
        "job_get_action_queue"
    )


@pytest.mark.anyio
async def test_job_agent_can_search_for_vy_job_url(tmp_path):
    from src.agent_loop import AgentLoop
    from src.tools import create_job_agent_tool_registry
    from src.web_search import WebSearchResult

    class FakeSearchService:
        def search(self, query):
            assert "Vygruppen" in query
            assert "agentisk KI" in query

            return [
                WebSearchResult(
                    title="Utvikler - agentisk KI og plattform",
                    url="https://example.test/vy-job",
                    content="Vygruppen stillingsannonse",
                )
            ]

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
        search_service=FakeSearchService(),
    )

    model = FakeModel(
        [
            model_response(
                tool_calls=[
                    tool_call(
                        "web_search",
                        {
                            "query": (
                                "Vygruppen Utvikler - agentisk KI "
                                "og plattform"
                            )
                        },
                    )
                ]
            ),
            model_response(
                "Fant den konkrete Vy-annonsen."
            ),
        ]
    )

    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )

    result = await loop.run(
        [
            {
                "role": "user",
                "content": (
                    "Finn den konkrete annonsen for "
                    "Utvikler - agentisk KI og plattform "
                    "hos Vygruppen."
                ),
            }
        ]
    )

    assert result.content == "Fant den konkrete Vy-annonsen."
    assert len(result.tool_executions) == 1
    assert result.tool_executions[0].name == "web_search"

    search_result = result.tool_executions[0].result
    assert search_result["results"][0]["url"] == (
        "https://example.test/vy-job"
    )

    second_messages = model.calls[1]["messages"]

    assert second_messages[-1]["role"] == "tool"
    assert second_messages[-1]["tool_name"] == "web_search"
    assert "https://example.test/vy-job" in second_messages[-1]["content"]


@pytest.mark.anyio
async def test_unknown_tool_stops_with_agent_tool_error():
    model = FakeModel(
        [model_response(tool_calls=[tool_call("missing", {})])]
    )
    loop = AgentLoop(
        model="test-model",
        registry=ToolRegistry(),
        chat_model=model,
    )

    with pytest.raises(AgentToolError, match="Unknown tool: missing"):
        await loop.run([{"role": "user", "content": "Use a tool"}])


@pytest.mark.anyio
async def test_invalid_tool_arguments_stop_with_agent_tool_error():
    registry = ToolRegistry()
    register_tool(registry)
    model = FakeModel(
        [model_response(tool_calls=[tool_call("read_demo", {})])]
    )
    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )

    with pytest.raises(AgentToolError, match="Tool call failed: read_demo"):
        await loop.run([{"role": "user", "content": "Use a tool"}])


@pytest.mark.anyio
async def test_writing_tool_is_blocked_before_execution():
    executed = False

    def write_tool(value):
        nonlocal executed
        executed = True
        return {"value": value}

    registry = ToolRegistry()
    register_tool(registry, handler=write_tool, read_only=False)
    model = FakeModel(
        [
            model_response(
                tool_calls=[tool_call("read_demo", {"value": "unsafe"})]
            )
        ]
    )
    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )

    with pytest.raises(AgentPermissionError, match="not permitted"):
        await loop.run([{"role": "user", "content": "Use a tool"}])
    assert executed is False


@pytest.mark.anyio
async def test_controlled_execution_tool_is_blocked_by_default():
    executed = False

    def controlled_tool(value):
        nonlocal executed
        executed = True
        return {"value": value}

    registry = ToolRegistry()
    register_tool(
        registry,
        handler=controlled_tool,
        read_only=False,
        controlled_execution=True,
    )

    model = FakeModel(
        [
            model_response(
                tool_calls=[
                    tool_call(
                        "read_demo",
                        {"value": "test"},
                    )
                ]
            )
        ]
    )
    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )

    with pytest.raises(
        AgentPermissionError,
        match="not permitted",
    ):
        await loop.run(
            [{"role": "user", "content": "Run tests"}]
        )

    assert executed is False


@pytest.mark.anyio
async def test_controlled_execution_tool_runs_when_explicitly_allowed():
    executed = []

    def controlled_tool(value):
        executed.append(value)
        return {"value": value}

    registry = ToolRegistry()
    register_tool(
        registry,
        handler=controlled_tool,
        read_only=False,
        controlled_execution=True,
    )

    model = FakeModel(
        [
            model_response(
                tool_calls=[
                    tool_call(
                        "read_demo",
                        {"value": "run-tests"},
                    )
                ]
            ),
            model_response(
                content="Tests completed."
            ),
        ]
    )

    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
        allow_controlled_execution=True,
    )

    result = await loop.run(
        [{"role": "user", "content": "Run tests"}]
    )

    assert executed == ["run-tests"]
    assert result.content == "Tests completed."


@pytest.mark.anyio
async def test_write_tool_remains_blocked_when_controlled_execution_allowed():
    executed = False

    def write_tool(value):
        nonlocal executed
        executed = True
        return {"value": value}

    registry = ToolRegistry()
    register_tool(
        registry,
        handler=write_tool,
        read_only=False,
        controlled_execution=False,
    )

    model = FakeModel(
        [
            model_response(
                tool_calls=[
                    tool_call(
                        "read_demo",
                        {"value": "unsafe"},
                    )
                ]
            )
        ]
    )

    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
        allow_controlled_execution=True,
    )

    with pytest.raises(
        AgentPermissionError,
        match="not permitted",
    ):
        await loop.run(
            [{"role": "user", "content": "Write something"}]
        )

    assert executed is False


@pytest.mark.anyio
async def test_multiple_controlled_test_commands_run_in_order():
    executions = []

    def controlled_tool(command_id):
        executions.append(command_id)
        return {
            "command_id": command_id,
            "success": True,
        }

    registry = ToolRegistry()
    registry.register(
        ToolDefinition(
            name="project_run_tests",
            description="Run predefined tests.",
            parameters={
                "type": "object",
                "properties": {
                    "command_id": {
                        "type": "string",
                    },
                },
                "required": ["command_id"],
            },
            handler=controlled_tool,
            read_only=False,
            controlled_execution=True,
        )
    )

    model = FakeModel(
        [
            model_response(
                tool_calls=[
                    tool_call(
                        "project_run_tests",
                        {"command_id": "frontend_tests"},
                    ),
                    tool_call(
                        "project_run_tests",
                        {"command_id": "backend_tests"},
                    ),
                ]
            ),
            model_response(
                content="Both test suites passed."
            ),
        ]
    )

    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
        allow_controlled_execution=True,
    )

    result = await loop.run(
        [{
            "role": "user",
            "content": "Run frontend and backend tests",
        }]
    )

    assert executions == [
        "frontend_tests",
        "backend_tests",
    ]
    assert result.content == "Both test suites passed."


@pytest.mark.anyio
async def test_maximum_rounds_stops_repeated_tool_calls():
    registry = ToolRegistry()
    executions = []
    register_tool(
        registry,
        handler=lambda value: executions.append(value) or {"value": value},
    )
    call = model_response(
        tool_calls=[tool_call("read_demo", {"value": "again"})]
    )
    model = FakeModel([call, call])
    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
        max_rounds=2,
    )

    with pytest.raises(AgentMaxRoundsError, match="exceeded 2 rounds"):
        await loop.run([{"role": "user", "content": "Keep going"}])
    assert len(model.calls) == 2
    assert executions == ["again", "again"]


@pytest.mark.anyio
async def test_empty_model_response_is_rejected():
    model = FakeModel([model_response()])
    loop = AgentLoop(
        model="test-model",
        registry=ToolRegistry(),
        chat_model=model,
    )

    with pytest.raises(AgentEmptyResponseError):
        await loop.run([{"role": "user", "content": "Say something"}])


@pytest.mark.anyio
async def test_model_runtime_error_is_wrapped_without_exposing_details():
    class FailingModel:
        def chat(self, **_kwargs):
            raise RuntimeError("private connection details")

    loop = AgentLoop(
        model="test-model",
        registry=ToolRegistry(),
        chat_model=FailingModel(),
    )

    with pytest.raises(AgentModelError, match="Model call failed") as error:
        await loop.run([{"role": "user", "content": "Hello"}])
    assert str(error.value) == "Model call failed."


@pytest.mark.anyio
async def test_tool_runtime_error_stops_without_exposing_details():
    def failing_tool(value):
        raise RuntimeError("private bridge details")

    registry = ToolRegistry()
    register_tool(registry, handler=failing_tool)
    model = FakeModel(
        [
            model_response(
                tool_calls=[tool_call("read_demo", {"value": "hello"})]
            )
        ]
    )
    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )

    with pytest.raises(
        AgentToolError,
        match="Tool execution failed: read_demo",
    ) as error:
        await loop.run([{"role": "user", "content": "Use a tool"}])
    assert "private bridge details" not in str(error.value)


@pytest.mark.anyio
async def test_non_json_tool_result_stops_with_agent_tool_error():
    registry = ToolRegistry()
    register_tool(
        registry,
        handler=lambda value: {"value": object()},
    )
    model = FakeModel(
        [
            model_response(
                tool_calls=[tool_call("read_demo", {"value": "hello"})]
            )
        ]
    )
    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )

    with pytest.raises(
        AgentToolError,
        match="Tool execution failed: read_demo",
    ):
        await loop.run([{"role": "user", "content": "Use a tool"}])


@pytest.mark.anyio
async def test_tool_result_is_truncated_before_next_model_call():
    registry = ToolRegistry()
    register_tool(
        registry,
        handler=lambda value: {"value": value * MAX_TOOL_RESULT_CHARS},
    )
    model = FakeModel(
        [
            model_response(
                tool_calls=[tool_call("read_demo", {"value": "x"})]
            ),
            model_response("Done."),
        ]
    )
    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )

    await loop.run([{"role": "user", "content": "Read a large result"}])

    tool_message = model.calls[1]["messages"][-1]
    assert len(tool_message["content"]) == MAX_TOOL_RESULT_CHARS
    assert tool_message["content"].endswith("[Tool result truncated]")


@pytest.mark.anyio
async def test_run_does_not_mutate_original_messages():
    registry = ToolRegistry()
    register_tool(registry)
    model = FakeModel(
        [
            model_response(
                tool_calls=[tool_call("read_demo", {"value": "hello"})]
            ),
            model_response("Done."),
        ]
    )
    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )
    original_messages = [
        {
            "role": "user",
            "content": "Read it",
            "metadata": {"source": "test"},
        }
    ]
    expected_messages = deepcopy(original_messages)

    result = await loop.run(original_messages)

    assert original_messages == expected_messages
    assert len(result.messages) == 4
    assert result.messages is not original_messages


@pytest.mark.anyio
async def test_multiple_tool_calls_execute_sequentially_in_order():
    registry = ToolRegistry()
    execution_order = []
    register_tool(
        registry,
        name="read_first",
        handler=lambda value: execution_order.append("first")
        or {"value": value},
        required=("value",),
    )
    register_tool(
        registry,
        name="read_second",
        handler=lambda value: execution_order.append("second")
        or {"value": value},
        required=("value",),
    )
    model = FakeModel(
        [
            model_response(
                tool_calls=[
                    tool_call("read_first", {"value": "one"}),
                    tool_call("read_second", {"value": "two"}),
                ]
            ),
            model_response("Both read."),
        ]
    )
    loop = AgentLoop(
        model="test-model",
        registry=registry,
        chat_model=model,
    )

    result = await loop.run([{"role": "user", "content": "Read both"}])

    assert execution_order == ["first", "second"]
    assert [
        message["tool_name"]
        for message in model.calls[1]["messages"]
        if message["role"] == "tool"
    ] == ["read_first", "read_second"]
    assert [execution.name for execution in result.tool_executions] == [
        "read_first",
        "read_second",
    ]
    assert json.loads(model.calls[1]["messages"][-1]["content"]) == {
        "value": "two"
    }
