from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

from src.tools.registry import ToolDefinition


PROJECT_GIT_DIFF_MAX_CHARS = 20_000
PROJECT_GIT_STATUS_MAX_CHANGES = 100
PROJECT_GIT_STATUS_TIMEOUT_SECONDS = 10
PROJECT_GIT_DIFF_TOOL_NAME = "project_git_diff"
PROJECT_GIT_STATUS_TOOL_NAME = "project_git_status"


class ProjectGitError(RuntimeError):
    """Raised when Git status cannot be read safely."""


def create_project_git_diff_tool(
    project_root: Path,
) -> ToolDefinition:
    project_root = project_root.resolve()

    async def project_git_diff() -> dict[str, object]:
        try:
            result = await asyncio.to_thread(
                subprocess.run,
                [
                    "git",
                    "-c",
                    "core.autocrlf=true",
                    "-C",
                    str(project_root),
                    "diff",
                    "--",
                ],
                capture_output=True,
                check=False,
                encoding="utf-8",
                errors="replace",
                shell=False,
                text=True,
                timeout=PROJECT_GIT_STATUS_TIMEOUT_SECONDS,
            )
        except FileNotFoundError as exc:
            raise ProjectGitError(
                "Git executable is not available."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise ProjectGitError(
                "Git diff timed out."
            ) from exc
        except OSError as exc:
            raise ProjectGitError(
                "Git diff could not be read."
            ) from exc

        if result.returncode != 0:
            raise ProjectGitError(
                "Git diff could not be read."
            )

        diff = result.stdout
        clean = not bool(diff.strip())
        truncated = len(diff) > PROJECT_GIT_DIFF_MAX_CHARS

        return {
            "clean": clean,
            "diff": diff[:PROJECT_GIT_DIFF_MAX_CHARS],
            "truncated": truncated,
        }

    return ToolDefinition(
        name=PROJECT_GIT_DIFF_TOOL_NAME,
        description=(
            "Read the unstaged Git diff for the configured "
            "project repository."
        ),
        parameters={
            "type": "object",
            "properties": {},
            "required": [],
        },
        handler=project_git_diff,
        read_only=True,
    )


def create_project_git_status_tool(
    project_root: Path,
) -> ToolDefinition:
    project_root = project_root.resolve()

    async def project_git_status() -> dict[str, object]:
        try:
            result = await asyncio.to_thread(
                subprocess.run,
                [
                    "git",
                    "-c",
                    "core.autocrlf=true",
                    "-C",
                    str(project_root),
                    "status",
                    "--short",
                    "--branch",
                ],
                capture_output=True,
                check=False,
                encoding="utf-8",
                errors="replace",
                shell=False,
                text=True,
                timeout=PROJECT_GIT_STATUS_TIMEOUT_SECONDS,
            )
        except FileNotFoundError as exc:
            raise ProjectGitError(
                "Git executable is not available."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise ProjectGitError(
                "Git status timed out."
            ) from exc
        except OSError as exc:
            raise ProjectGitError(
                "Git status could not be read."
            ) from exc

        if result.returncode != 0:
            raise ProjectGitError(
                "Configured project root is not a Git repository."
            )

        status_lines = result.stdout.splitlines()
        branch_status = next(
            (
                line
                for line in status_lines
                if line.startswith("## ")
            ),
            None,
        )
        if branch_status is None:
            raise ProjectGitError(
                "Git status returned an invalid response."
            )

        branch = branch_status[3:]
        if branch.startswith("No commits yet on "):
            branch = branch[len("No commits yet on "):]
        elif branch.endswith(" (no branch)"):
            branch = "HEAD"
        else:
            branch = branch.split("...", 1)[0]

        changes = [
            line
            for line in status_lines
            if line and not line.startswith("## ")
        ]
        truncated = (
            len(changes)
            > PROJECT_GIT_STATUS_MAX_CHANGES
        )

        return {
            "branch": branch,
            "clean": not changes,
            "changes": changes[
                :PROJECT_GIT_STATUS_MAX_CHANGES
            ],
            "truncated": truncated,
        }

    return ToolDefinition(
        name=PROJECT_GIT_STATUS_TOOL_NAME,
        description=(
            "Report the branch and working tree status of the "
            "configured project repository."
        ),
        parameters={
            "type": "object",
            "properties": {},
            "required": [],
        },
        handler=project_git_status,
        read_only=True,
    )
