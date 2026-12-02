from __future__ import annotations

from pathlib import Path
import subprocess

import pytest

from src.tools import create_default_tool_registry
from src.tools.project_git_tool import (
    PROJECT_GIT_DIFF_TOOL_NAME,
    PROJECT_GIT_STATUS_TOOL_NAME,
    ProjectGitError,
    create_project_git_diff_tool,
    create_project_git_status_tool,
)


def _git(project_root: Path, *arguments: str) -> None:
    subprocess.run(
        [
            "git",
            "-C",
            str(project_root),
            *arguments,
        ],
        check=True,
        capture_output=True,
        text=True,
    )


def _create_git_repo(project_root: Path) -> None:
    project_root.mkdir()

    _git(project_root, "init")
    _git(project_root, "config", "user.name", "Test User")
    _git(
        project_root,
        "config",
        "user.email",
        "test@example.invalid",
    )
    _git(project_root, "config", "commit.gpgsign", "false")


def _commit_file(
    project_root: Path,
    file_name: str = "tracked.txt",
) -> Path:
    file_path = project_root / file_name
    file_path.write_text("initial content\n", encoding="utf-8")
    _git(project_root, "add", "--", file_name)
    _git(project_root, "commit", "-m", "Initial commit")
    return file_path


@pytest.mark.anyio
async def test_project_git_status_reports_clean_repository(
    tmp_path: Path,
):
    project_root = tmp_path / "project"
    _create_git_repo(project_root)
    _commit_file(project_root)

    tool = create_project_git_status_tool(project_root)
    result = await tool.handler()

    assert isinstance(result["branch"], str)
    assert result["clean"] is True
    assert result["changes"] == []
    assert result["truncated"] is False
    assert tool.name == PROJECT_GIT_STATUS_TOOL_NAME
    assert tool.read_only is True


@pytest.mark.anyio
async def test_project_git_status_reports_modified_and_untracked_files(
    tmp_path: Path,
):
    project_root = tmp_path / "project"
    _create_git_repo(project_root)
    tracked_file = _commit_file(project_root)
    tracked_file.write_text("modified content\n", encoding="utf-8")
    (project_root / "new-file.txt").write_text(
        "untracked content\n",
        encoding="utf-8",
    )

    tool = create_project_git_status_tool(project_root)
    result = await tool.handler()

    assert result["clean"] is False
    assert any("tracked.txt" in change for change in result["changes"])
    assert any("?? new-file.txt" in change for change in result["changes"])


@pytest.mark.anyio
async def test_project_git_status_rejects_non_repository(
    tmp_path: Path,
):
    project_root = tmp_path / "not-a-repository"
    project_root.mkdir()

    tool = create_project_git_status_tool(project_root)

    with pytest.raises(
        ProjectGitError,
        match="not a Git repository",
    ):
        await tool.handler()


@pytest.mark.anyio
async def test_project_git_status_limits_change_count(
    tmp_path: Path,
):
    project_root = tmp_path / "project"
    _create_git_repo(project_root)

    for index in range(105):
        (project_root / f"new-{index:03}.txt").write_text(
            "untracked\n",
            encoding="utf-8",
        )

    tool = create_project_git_status_tool(project_root)
    result = await tool.handler()

    assert len(result["changes"]) == 100
    assert result["truncated"] is True


@pytest.mark.anyio
async def test_project_git_status_uses_autocrlf_normalization(
    tmp_path: Path,
    monkeypatch,
):
    project_root = tmp_path / "project"
    project_root.mkdir()

    observed = {}

    def fake_run(arguments, **kwargs):
        observed["arguments"] = arguments

        return subprocess.CompletedProcess(
            args=arguments,
            returncode=0,
            stdout="## main\n",
            stderr="",
        )

    monkeypatch.setattr(
        subprocess,
        "run",
        fake_run,
    )

    tool = create_project_git_status_tool(
        project_root
    )

    result = await tool.handler()

    assert observed["arguments"][:4] == [
        "git",
        "-c",
        "core.autocrlf=true",
        "-C",
    ]
    assert result["branch"] == "main"
    assert result["clean"] is True


@pytest.mark.anyio
async def test_project_git_diff_reports_modified_file(
    tmp_path: Path,
):
    project_root = tmp_path / "project"
    _create_git_repo(project_root)

    tracked_file = _commit_file(
        project_root,
        "tracked.txt",
    )

    tracked_file.write_text(
        "initial content\nnew line\n",
        encoding="utf-8",
    )

    tool = create_project_git_diff_tool(
        project_root
    )

    result = await tool.handler()

    assert result["clean"] is False
    assert "tracked.txt" in result["diff"]
    assert "+new line" in result["diff"]
    assert result["truncated"] is False
    assert tool.name == PROJECT_GIT_DIFF_TOOL_NAME
    assert tool.read_only is True


@pytest.mark.anyio
async def test_project_git_diff_reports_clean_repository(
    tmp_path: Path,
):
    project_root = tmp_path / "project"
    _create_git_repo(project_root)
    _commit_file(project_root)

    tool = create_project_git_diff_tool(
        project_root
    )

    result = await tool.handler()

    assert result["clean"] is True
    assert result["diff"] == ""
    assert result["truncated"] is False


@pytest.mark.anyio
async def test_project_git_diff_rejects_non_repository(
    tmp_path: Path,
):
    project_root = tmp_path / "not-a-repository"
    project_root.mkdir()

    tool = create_project_git_diff_tool(
        project_root
    )

    with pytest.raises(
        ProjectGitError,
        match="Git diff could not be read",
    ):
        await tool.handler()


@pytest.mark.anyio
async def test_project_git_diff_limits_diff_size(
    tmp_path: Path,
):
    project_root = tmp_path / "project"
    _create_git_repo(project_root)

    tracked_file = _commit_file(
        project_root,
        "large.txt",
    )

    tracked_file.write_text(
        "changed line\n" * 3_000,
        encoding="utf-8",
    )

    tool = create_project_git_diff_tool(
        project_root
    )

    result = await tool.handler()

    assert result["clean"] is False
    assert len(result["diff"]) <= 20_000
    assert result["truncated"] is True


@pytest.mark.anyio
async def test_project_git_diff_uses_autocrlf_normalization(
    tmp_path: Path,
    monkeypatch,
):
    project_root = tmp_path / "project"
    project_root.mkdir()

    observed = {}

    def fake_run(arguments, **kwargs):
        observed["arguments"] = arguments

        return subprocess.CompletedProcess(
            args=arguments,
            returncode=0,
            stdout="",
            stderr="",
        )

    monkeypatch.setattr(
        subprocess,
        "run",
        fake_run,
    )

    tool = create_project_git_diff_tool(
        project_root
    )

    result = await tool.handler()

    assert observed["arguments"][:4] == [
        "git",
        "-c",
        "core.autocrlf=true",
        "-C",
    ]
    assert result["clean"] is True


def test_default_registry_contains_project_git_status_tool(
    tmp_path: Path,
):
    registry = create_default_tool_registry(
        project_root=tmp_path,
    )

    assert PROJECT_GIT_STATUS_TOOL_NAME in registry.names()
    assert (
        registry.get(PROJECT_GIT_STATUS_TOOL_NAME).read_only
        is True
    )


def test_default_registry_contains_project_git_diff_tool(
    tmp_path: Path,
):
    registry = create_default_tool_registry(
        project_root=tmp_path,
    )

    assert PROJECT_GIT_DIFF_TOOL_NAME in registry.names()
    assert (
        registry.get(PROJECT_GIT_DIFF_TOOL_NAME).read_only
        is True
    )
