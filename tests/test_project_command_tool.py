from pathlib import Path
import subprocess

import pytest

from src.tools import create_default_tool_registry
from src.tools.project_command_tool import (
    PROJECT_RUN_TESTS_TOOL_NAME,
    ProjectCommandError,
    create_project_run_tests_tool,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_project_run_tests_executes_frontend_tests(
    tmp_path: Path,
    monkeypatch,
):
    project_root = tmp_path / "timeplan"
    project_root.mkdir()

    observed = {}

    def fake_run(arguments, **kwargs):
        observed["arguments"] = arguments
        observed["kwargs"] = kwargs

        return subprocess.CompletedProcess(
            args=arguments,
            returncode=0,
            stdout=(
                "Test Files 15 passed\n"
                "Tests 82 passed\n"
            ),
            stderr="",
        )

    monkeypatch.setattr(
        subprocess,
        "run",
        fake_run,
    )

    tool = create_project_run_tests_tool(
        project_root
    )

    result = await tool.handler(
        command_id="frontend_tests"
    )

    assert observed["arguments"] == [
        "npm",
        "test",
        "--prefix",
        str(project_root),
        "--",
        "--run",
    ]

    assert observed["kwargs"]["shell"] is False

    assert result == {
        "command_id": "frontend_tests",
        "success": True,
        "exit_code": 0,
        "output": (
            "Test Files 15 passed\n"
            "Tests 82 passed\n"
        ),
        "truncated": False,
    }

    assert tool.name == PROJECT_RUN_TESTS_TOOL_NAME


@pytest.mark.anyio
async def test_project_run_tests_rejects_unknown_command(
    tmp_path: Path,
    monkeypatch,
):
    project_root = tmp_path / "timeplan"
    project_root.mkdir()

    called = False

    def fake_run(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError(
            "subprocess.run must not be called"
        )

    monkeypatch.setattr(
        subprocess,
        "run",
        fake_run,
    )

    tool = create_project_run_tests_tool(
        project_root
    )

    with pytest.raises(
        ValueError,
        match="Unsupported command",
    ):
        await tool.handler(
            command_id="npm_install"
        )

    assert called is False


@pytest.mark.anyio
async def test_project_run_tests_executes_backend_tests(
    tmp_path: Path,
    monkeypatch,
):
    project_root = tmp_path / "timeplan"
    project_root.mkdir()

    server_root = project_root / "server"
    server_root.mkdir()

    observed = {}

    def fake_run(arguments, **kwargs):
        observed["arguments"] = arguments
        observed["kwargs"] = kwargs

        return subprocess.CompletedProcess(
            args=arguments,
            returncode=0,
            stdout=(
                "Test Files 9 passed\n"
                "Tests 59 passed\n"
            ),
            stderr="",
        )

    monkeypatch.setattr(
        subprocess,
        "run",
        fake_run,
    )

    tool = create_project_run_tests_tool(
        project_root
    )

    result = await tool.handler(
        command_id="backend_tests"
    )

    assert observed["arguments"] == [
        "npm",
        "test",
        "--prefix",
        str(server_root),
        "--",
        "--run",
    ]

    assert observed["kwargs"]["shell"] is False

    assert result == {
        "command_id": "backend_tests",
        "success": True,
        "exit_code": 0,
        "output": (
            "Test Files 9 passed\n"
            "Tests 59 passed\n"
        ),
        "truncated": False,
    }


@pytest.mark.anyio
async def test_project_run_tests_executes_all_tests(
    tmp_path: Path,
    monkeypatch,
):
    project_root = tmp_path / "timeplan"
    project_root.mkdir()

    server_root = project_root / "server"
    server_root.mkdir()

    observed = []

    def fake_run(arguments, **kwargs):
        observed.append(arguments)

        if str(server_root) in arguments:
            output = (
                "Test Files 9 passed (9)\n"
                "Tests 59 passed (59)\n"
            )
        else:
            output = (
                "Test Files 15 passed (15)\n"
                "Tests 82 passed (82)\n"
            )

        return subprocess.CompletedProcess(
            args=arguments,
            returncode=0,
            stdout=output,
            stderr="",
        )

    monkeypatch.setattr(
        subprocess,
        "run",
        fake_run,
    )

    tool = create_project_run_tests_tool(
        project_root
    )

    result = await tool.handler(
        command_id="all_tests"
    )

    assert observed == [
        [
            "npm",
            "test",
            "--prefix",
            str(project_root),
            "--",
            "--run",
        ],
        [
            "npm",
            "test",
            "--prefix",
            str(server_root),
            "--",
            "--run",
        ],
    ]

    assert result["command_id"] == "all_tests"
    assert result["success"] is True
    assert result["exit_code"] == 0
    assert "82 passed" in result["output"]
    assert "59 passed" in result["output"]
    assert result["truncated"] is False


@pytest.mark.anyio
async def test_project_run_tests_handles_timeout(
    tmp_path: Path,
    monkeypatch,
):
    project_root = tmp_path / "timeplan"
    project_root.mkdir()

    def fake_run(arguments, **kwargs):
        raise subprocess.TimeoutExpired(
            cmd=arguments,
            timeout=kwargs["timeout"],
        )

    monkeypatch.setattr(
        subprocess,
        "run",
        fake_run,
    )

    tool = create_project_run_tests_tool(
        project_root
    )

    with pytest.raises(
        ProjectCommandError,
        match="timed out",
    ):
        await tool.handler(
            command_id="frontend_tests"
        )


@pytest.mark.anyio
async def test_project_run_tests_handles_missing_executable(
    tmp_path: Path,
    monkeypatch,
):
    project_root = tmp_path / "timeplan"
    project_root.mkdir()

    def fake_run(arguments, **kwargs):
        raise FileNotFoundError("npm")

    monkeypatch.setattr(
        subprocess,
        "run",
        fake_run,
    )

    tool = create_project_run_tests_tool(
        project_root
    )

    with pytest.raises(
        ProjectCommandError,
        match="executable is not available",
    ):
        await tool.handler(
            command_id="frontend_tests"
        )


@pytest.mark.anyio
async def test_project_run_tests_limits_output(
    tmp_path: Path,
    monkeypatch,
):
    project_root = tmp_path / "timeplan"
    project_root.mkdir()

    large_output = "test output\n" * 3_000

    def fake_run(arguments, **kwargs):
        return subprocess.CompletedProcess(
            args=arguments,
            returncode=1,
            stdout=large_output,
            stderr="",
        )

    monkeypatch.setattr(
        subprocess,
        "run",
        fake_run,
    )

    tool = create_project_run_tests_tool(
        project_root
    )

    result = await tool.handler(
        command_id="frontend_tests"
    )

    assert result["success"] is False
    assert result["exit_code"] == 1
    assert len(result["output"]) <= 20_000
    assert result["truncated"] is True


def test_default_registry_contains_project_run_tests_tool(
    tmp_path: Path,
):
    registry = create_default_tool_registry(
        project_root=tmp_path,
    )

    assert PROJECT_RUN_TESTS_TOOL_NAME in registry.names()

    tool = registry.get(
        PROJECT_RUN_TESTS_TOOL_NAME
    )

    assert tool.read_only is False
    assert tool.controlled_execution is True