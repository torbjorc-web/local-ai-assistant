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
) -> Path | None:
    try:
        env_name = PROJECT_AGENT_ROOT_ENV[agent_id]
    except KeyError as exc:
        raise ValueError(
            f"Unknown project agent: {agent_id}"
        ) from exc

    root = os.environ.get(env_name)
    if root is None:
        return None

    if not root.strip():
        raise ValueError(
            f"{env_name} must not be empty or whitespace"
        )

    path = Path(root)
    if not path.is_dir():
        raise ValueError(
            f"{env_name} must be an existing directory: {root}"
        )

    return path
