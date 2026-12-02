from __future__ import annotations

import os
from pathlib import Path

from src.tools.registry import ToolDefinition


PROJECT_LIST_FILES_MAX_RESULTS = 200
PROJECT_LIST_FILES_TOOL_NAME = "project_list_files"
PROJECT_SEARCH_CODE_MAX_RESULTS = 50
PROJECT_SEARCH_CODE_TOOL_NAME = "project_search_code"
PROJECT_READ_FILE_TOOL_NAME = "project_read_file"
IGNORED_PROJECT_DIRECTORIES = {
    ".git",
    "node_modules",
    ".venv",
    "__pycache__",
    "dist",
    "build",
    "coverage",
}


def create_project_list_files_tool(
    project_root: Path,
) -> ToolDefinition:
    project_root = project_root.resolve()

    async def project_list_files(
        path: str,
    ) -> dict[str, object]:
        requested_path = (
            project_root / path
        ).resolve()

        try:
            requested_path.relative_to(project_root)
        except ValueError as exc:
            raise ValueError(
                "Path is outside project root."
            ) from exc

        files = []

        for directory_path, directory_names, file_names in os.walk(
            requested_path
        ):
            directory_names[:] = [
                directory_name
                for directory_name in directory_names
                if directory_name
                not in IGNORED_PROJECT_DIRECTORIES
            ]

            for file_name in file_names:
                file_path = Path(directory_path) / file_name
                if file_path.is_file():
                    files.append(
                        str(
                            file_path.relative_to(
                                project_root
                            )
                        ).replace("\\", "/")
                    )

        files.sort()

        truncated = (
            len(files)
            > PROJECT_LIST_FILES_MAX_RESULTS
        )

        return {
            "path": path,
            "files": files[
                :PROJECT_LIST_FILES_MAX_RESULTS
            ],
            "truncated": truncated,
        }

    return ToolDefinition(
        name=PROJECT_LIST_FILES_TOOL_NAME,
        description=(
            "List files inside the configured project root."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": (
                        "Directory path relative to the project root."
                    ),
                },
            },
            "required": ["path"],
        },
        handler=project_list_files,
        read_only=True,
    )


def create_project_search_code_tool(
    project_root: Path,
) -> ToolDefinition:
    project_root = project_root.resolve()

    async def project_search_code(
        query: str,
    ) -> dict[str, object]:
        matches = []

        for directory_path, directory_names, file_names in os.walk(
            project_root
        ):
            directory_names[:] = [
                directory_name
                for directory_name in directory_names
                if directory_name
                not in IGNORED_PROJECT_DIRECTORIES
            ]

            for file_name in file_names:
                file_path = Path(directory_path) / file_name

                try:
                    lines = file_path.read_text(
                        encoding="utf-8"
                    ).splitlines()
                except (UnicodeDecodeError, OSError):
                    continue

                for line_number, line in enumerate(
                    lines,
                    start=1,
                ):
                    if query in line:
                        matches.append(
                            {
                                "path": str(
                                    file_path.relative_to(
                                        project_root
                                    )
                                ).replace("\\", "/"),
                                "line": line_number,
                                "text": line.strip(),
                            }
                        )

        truncated = (
            len(matches)
            > PROJECT_SEARCH_CODE_MAX_RESULTS
        )

        return {
            "query": query,
            "matches": matches[
                :PROJECT_SEARCH_CODE_MAX_RESULTS
            ],
            "truncated": truncated,
        }

    return ToolDefinition(
        name=PROJECT_SEARCH_CODE_TOOL_NAME,
        description=(
            "Search for text inside files in the "
            "configured project root."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "Text to search for in project files."
                    ),
                },
            },
            "required": ["query"],
        },
        handler=project_search_code,
        read_only=True,
    )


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
