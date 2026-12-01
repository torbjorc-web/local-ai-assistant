from __future__ import annotations

from pathlib import Path

import pytest

from src.tools import create_default_tool_registry
from src.tools.project_file_tool import (
    PROJECT_READ_FILE_TOOL_NAME,
    create_project_read_file_tool,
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
