from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

from src.tools.registry import ToolDefinition


PROJECT_RUN_TESTS_TOOL_NAME = "project_run_tests"
PROJECT_COMMAND_TIMEOUT_SECONDS = 120
PROJECT_COMMAND_MAX_OUTPUT_CHARS = 20_000


class ProjectCommandError(RuntimeError):
    """Raised when a predefined project command cannot complete safely."""


def create_project_run_tests_tool(
    project_root: Path,
) -> ToolDefinition:
    project_root = project_root.resolve()

    async def project_run_tests(
        command_id: str,
    ) -> dict[str, object]:
        commands = {
            "frontend_tests": [
                "npm",
                "test",
                "--prefix",
                str(project_root),
                "--",
                "--run",
            ],
            "backend_tests": [
                "npm",
                "test",
                "--prefix",
                str(project_root / "server"),
                "--",
                "--run",
            ],
        }

        if command_id == "all_tests":
            command_ids = [
                "frontend_tests",
                "backend_tests",
            ]
        else:
            if command_id not in commands:
                raise ValueError(
                    f"Unsupported command: {command_id}"
                )

            command_ids = [command_id]

        outputs = []
        exit_code = 0

        for current_command_id in command_ids:
            arguments = commands[current_command_id]

            try:
                result = await asyncio.to_thread(
                    subprocess.run,
                    arguments,
                    capture_output=True,
                    check=False,
                    encoding="utf-8",
                    errors="replace",
                    shell=False,
                    text=True,
                    timeout=PROJECT_COMMAND_TIMEOUT_SECONDS,
                )
            except FileNotFoundError as exc:
                raise ProjectCommandError(
                    "Project command executable is not available."
                ) from exc
            except subprocess.TimeoutExpired as exc:
                raise ProjectCommandError(
                    "Project test command timed out."
                ) from exc

            outputs.append(
                result.stdout + result.stderr
            )

            if result.returncode != 0:
                exit_code = result.returncode

        output = "\n".join(outputs)
        truncated = (
            len(output)
            > PROJECT_COMMAND_MAX_OUTPUT_CHARS
        )

        return {
            "command_id": command_id,
            "success": exit_code == 0,
            "exit_code": exit_code,
            "output": output[
                :PROJECT_COMMAND_MAX_OUTPUT_CHARS
            ],
            "truncated": truncated,
        }

    return ToolDefinition(
        name=PROJECT_RUN_TESTS_TOOL_NAME,
        description=(
            "Run a predefined test command for the "
            "configured project."
        ),
        parameters={
            "type": "object",
            "properties": {
                "command_id": {
                    "type": "string",
                    "description": (
                        "Identifier of the predefined "
                        "test command to run."
                    ),
                },
            },
            "required": ["command_id"],
        },
        handler=project_run_tests,
        read_only=False,
        controlled_execution=True,
    )
