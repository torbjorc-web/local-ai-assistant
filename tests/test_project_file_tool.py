from __future__ import annotations

from pathlib import Path

import pytest

from src.tools import create_default_tool_registry
from src.tools.project_file_tool import (
    PROJECT_LIST_FILES_TOOL_NAME,
    PROJECT_READ_FILE_TOOL_NAME,
    PROJECT_SEARCH_CODE_TOOL_NAME,
    create_project_list_files_tool,
    create_project_read_file_tool,
    create_project_search_code_tool,
)


@pytest.mark.anyio
async def test_project_read_file_reads_file_inside_project(tmp_path: Path):
    project_root = tmp_path / "project"
    project_root.mkdir()

    source_file = project_root / "example.py"
    source_file.write_text(
        "print('hello from project')",
        encoding="utf-8",
    )

    tool = create_project_read_file_tool(project_root)

    result = await tool.handler(path="example.py")

    assert result["path"] == "example.py"
    assert result["content"] == "print('hello from project')"
    assert tool.name == PROJECT_READ_FILE_TOOL_NAME
    assert tool.read_only is True


@pytest.mark.anyio
async def test_project_list_files_lists_files_inside_project(
    tmp_path: Path,
):
    project_root = tmp_path / "project"
    project_root.mkdir()

    (project_root / "README.md").write_text(
        "Project",
        encoding="utf-8",
    )

    src_dir = project_root / "src"
    src_dir.mkdir()

    (src_dir / "app.py").write_text(
        "print('hello')",
        encoding="utf-8",
    )

    tool = create_project_list_files_tool(
        project_root
    )

    result = await tool.handler(path=".")

    assert result["path"] == "."
    assert result["files"] == [
        "README.md",
        "src/app.py",
    ]
    assert tool.name == PROJECT_LIST_FILES_TOOL_NAME
    assert tool.read_only is True


@pytest.mark.anyio
async def test_project_list_files_blocks_directory_outside_project(
    tmp_path: Path,
):
    project_root = tmp_path / "project"
    project_root.mkdir()

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()

    (outside_dir / "secret.txt").write_text(
        "must not be listed",
        encoding="utf-8",
    )

    tool = create_project_list_files_tool(
        project_root
    )

    with pytest.raises(
        ValueError,
        match="outside project root",
    ):
        await tool.handler(path="../outside")


@pytest.mark.anyio
async def test_project_list_files_ignores_generated_directories(
    tmp_path: Path,
):
    project_root = tmp_path / "project"
    project_root.mkdir()

    (project_root / "README.md").write_text(
        "Project",
        encoding="utf-8",
    )

    ignored_directories = (
        ".git",
        "node_modules",
        ".venv",
        "__pycache__",
        "dist",
        "build",
    )

    for directory_name in ignored_directories:
        directory = project_root / directory_name
        directory.mkdir()

        (directory / "ignored.txt").write_text(
            "ignore me",
            encoding="utf-8",
        )

    src_dir = project_root / "src"
    src_dir.mkdir()
    (src_dir / "app.py").write_text(
        "print('hello')",
        encoding="utf-8",
    )

    tool = create_project_list_files_tool(
        project_root
    )

    result = await tool.handler(path=".")

    assert result["files"] == [
        "README.md",
        "src/app.py",
    ]


@pytest.mark.anyio
async def test_project_list_files_limits_result_count(
    tmp_path: Path,
):
    project_root = tmp_path / "project"
    project_root.mkdir()

    for index in range(250):
        (project_root / f"file-{index:03}.txt").write_text(
            "test",
            encoding="utf-8",
        )

    tool = create_project_list_files_tool(
        project_root
    )

    result = await tool.handler(path=".")

    assert len(result["files"]) == 200
    assert result["truncated"] is True


@pytest.mark.anyio
async def test_project_search_code_finds_matching_text(
    tmp_path: Path,
):
    project_root = tmp_path / "project"
    project_root.mkdir()

    src_dir = project_root / "src"
    src_dir.mkdir()

    (src_dir / "auth.py").write_text(
        "def authenticate_user():\n"
        "    return 'authenticated'\n",
        encoding="utf-8",
    )

    (src_dir / "other.py").write_text(
        "def calculate_total():\n"
        "    return 42\n",
        encoding="utf-8",
    )

    tool = create_project_search_code_tool(
        project_root
    )

    result = await tool.handler(
        query="authenticate_user"
    )

    assert result["query"] == "authenticate_user"
    assert result["matches"] == [
        {
            "path": "src/auth.py",
            "line": 1,
            "text": "def authenticate_user():",
        }
    ]
    assert tool.name == PROJECT_SEARCH_CODE_TOOL_NAME
    assert tool.read_only is True


@pytest.mark.anyio
async def test_project_search_code_ignores_generated_directories(
    tmp_path: Path,
):
    project_root = tmp_path / "project"
    project_root.mkdir()

    src_dir = project_root / "src"
    src_dir.mkdir()

    (src_dir / "auth.py").write_text(
        "authenticate_user\n",
        encoding="utf-8",
    )

    ignored_directories = (
        ".git",
        "node_modules",
        ".venv",
        "__pycache__",
        "dist",
        "build",
        "coverage",
    )

    for directory_name in ignored_directories:
        directory = project_root / directory_name
        directory.mkdir()

        (directory / "ignored.txt").write_text(
            "authenticate_user\n",
            encoding="utf-8",
        )

    tool = create_project_search_code_tool(
        project_root
    )

    result = await tool.handler(
        query="authenticate_user"
    )

    assert result["matches"] == [
        {
            "path": "src/auth.py",
            "line": 1,
            "text": "authenticate_user",
        }
    ]


@pytest.mark.anyio
async def test_project_search_code_limits_result_count(
    tmp_path: Path,
):
    project_root = tmp_path / "project"
    project_root.mkdir()

    for index in range(75):
        (project_root / f"file-{index:03}.py").write_text(
            "authenticate_user\n",
            encoding="utf-8",
        )

    tool = create_project_search_code_tool(
        project_root
    )

    result = await tool.handler(
        query="authenticate_user"
    )

    assert len(result["matches"]) == 50
    assert result["truncated"] is True


@pytest.mark.anyio
async def test_project_read_file_blocks_file_outside_project(tmp_path: Path):
    project_root = tmp_path / "project"
    project_root.mkdir()

    outside_file = tmp_path / "secret.txt"
    outside_file.write_text(
        "must not be readable",
        encoding="utf-8",
    )

    tool = create_project_read_file_tool(project_root)

    with pytest.raises(ValueError, match="outside project root"):
        await tool.handler(path="../secret.txt")


def test_default_registry_contains_project_read_file_tool(
    tmp_path: Path,
):
    registry = create_default_tool_registry(
        project_root=tmp_path,
    )

    assert PROJECT_READ_FILE_TOOL_NAME in registry.names()
    assert (
        registry.get(PROJECT_READ_FILE_TOOL_NAME).read_only
        is True
    )


def test_default_registry_contains_project_list_files_tool(
    tmp_path: Path,
):
    registry = create_default_tool_registry(
        project_root=tmp_path,
    )

    assert PROJECT_LIST_FILES_TOOL_NAME in registry.names()
    assert (
        registry.get(PROJECT_LIST_FILES_TOOL_NAME).read_only
        is True
    )


def test_default_registry_contains_project_search_code_tool(
    tmp_path: Path,
):
    registry = create_default_tool_registry(
        project_root=tmp_path,
    )

    assert PROJECT_SEARCH_CODE_TOOL_NAME in registry.names()
    assert (
        registry.get(PROJECT_SEARCH_CODE_TOOL_NAME).read_only
        is True
    )
