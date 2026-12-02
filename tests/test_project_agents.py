from pathlib import Path

import pytest

from src.project_agents import get_project_agent_root
from src.tools import create_default_tool_registry
from src.tools.project_file_tool import (
    PROJECT_READ_FILE_TOOL_NAME,
)


def test_timeplan_agent_uses_configured_project_root(
    monkeypatch,
):
    monkeypatch.setenv(
        "TIMEPLAN_PROJECT_ROOT",
        "/projects/timeplan",
    )

    root = get_project_agent_root("timeplan")

    assert root == Path("/projects/timeplan")


def test_booking_agent_uses_configured_project_root(
    monkeypatch,
):
    monkeypatch.setenv(
        "LOKAL_BOOKING_DRAMMEN_PROJECT_ROOT",
        "/projects/lokal-booking-drammen",
    )

    root = get_project_agent_root(
        "lokal-booking-drammen"
    )

    assert root == Path(
        "/projects/lokal-booking-drammen"
    )


def test_unknown_agent_id_is_rejected():
    with pytest.raises(
        ValueError,
        match="Unknown project agent",
    ):
        get_project_agent_root(
            "unknown-project"
        )


def test_project_agent_rejects_missing_project_root(
    monkeypatch,
):
    monkeypatch.delenv(
        "TIMEPLAN_PROJECT_ROOT",
        raising=False,
    )

    with pytest.raises(
        ValueError,
        match="Project root is not configured",
    ):
        get_project_agent_root("timeplan")


@pytest.mark.anyio
async def test_timeplan_registry_cannot_read_booking_project(
    tmp_path,
    monkeypatch,
):
    timeplan_root = tmp_path / "timeplan"
    booking_root = tmp_path / "lokal-booking-drammen"

    timeplan_root.mkdir()
    booking_root.mkdir()

    (timeplan_root / "timeplan.txt").write_text(
        "Timeplan project",
        encoding="utf-8",
    )

    (booking_root / "booking.txt").write_text(
        "Booking project",
        encoding="utf-8",
    )

    monkeypatch.setenv(
        "TIMEPLAN_PROJECT_ROOT",
        str(timeplan_root),
    )

    project_root = get_project_agent_root(
        "timeplan"
    )

    registry = create_default_tool_registry(
        project_root=project_root,
    )

    allowed = await registry.execute(
        PROJECT_READ_FILE_TOOL_NAME,
        {
            "path": "timeplan.txt",
        },
    )

    assert allowed["content"] == "Timeplan project"

    with pytest.raises(
        ValueError,
        match="outside project root",
    ):
        await registry.execute(
            PROJECT_READ_FILE_TOOL_NAME,
            {
                "path": "../lokal-booking-drammen/booking.txt",
            },
        )
