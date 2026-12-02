from __future__ import annotations

import os
from pathlib import Path


PROJECT_AGENT_ROOT_ENV = {
    "timeplan": "TIMEPLAN_PROJECT_ROOT",
    "lokal-booking-drammen": (
        "LOKAL_BOOKING_DRAMMEN_PROJECT_ROOT"
    ),
}


def get_project_agent_root(
    agent_id: str,
) -> Path:
    try:
        env_name = PROJECT_AGENT_ROOT_ENV[agent_id]
    except KeyError as exc:
        raise ValueError(
            f"Unknown project agent: {agent_id}"
        ) from exc

    try:
        root = os.environ[env_name]
    except KeyError as exc:
        raise ValueError(
            f"Project root is not configured: {agent_id}"
        ) from exc

    return Path(root)
