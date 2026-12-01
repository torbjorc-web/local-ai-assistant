from __future__ import annotations

from pathlib import Path

from src.tools.registry import ToolDefinition


PROJECT_READ_FILE_TOOL_NAME = "project_read_file"


def create_project_read_file_tool(
    project_root: Path,
) -> ToolDefinition:
    project_root = project_root.resolve()

    async def project_read_file(path: str) -> dict[str, str]:
        requested_path = (
            project_root / path
        ).resolve()

        try:
            requested_path.relative_to(project_root)
        except ValueError as exc:
            raise ValueError(
                "Path is outside project root."
            ) from exc

        content = requested_path.read_text(
            encoding="utf-8"
        )

        return {
            "path": path,
            "content": content,
        }

    return ToolDefinition(
        name=PROJECT_READ_FILE_TOOL_NAME,
        description=(
            "Read a text file inside the configured "
            "project root."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": (
                        "Path relative to the project root."
                    ),
                },
            },
            "required": ["path"],
        },
        handler=project_read_file,
        read_only=True,
    )
