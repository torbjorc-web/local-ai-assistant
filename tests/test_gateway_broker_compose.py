from pathlib import Path

import yaml

from src.gateway_broker_client import BROKER_SOCKET_PATH


def test_assistant_mounts_only_the_canonical_broker_socket():
    compose = yaml.safe_load(Path("compose.yaml").read_text(encoding="utf-8"))
    services = compose["services"]
    assistant = services["assistant"]
    socket_mounts = [
        mount
        for mount in assistant["volumes"]
        if isinstance(mount, dict)
        and mount.get("target") == str(BROKER_SOCKET_PATH)
    ]

    assert len(socket_mounts) == 1
    assert socket_mounts[0]["source"] == str(BROKER_SOCKET_PATH)
    assert socket_mounts[0]["read_only"] is False
    assert socket_mounts[0]["bind"]["create_host_path"] is False
    assert assistant["group_add"] == ["12003"]
    assert (
        services["jobagent-runner"].get("group_add") is None
        and not any(
            isinstance(mount, dict)
            and mount.get("source") == str(BROKER_SOCKET_PATH)
            for mount in services["jobagent-runner"]["volumes"]
        )
    )


def test_compose_keeps_gateway_feature_disabled_by_default():
    compose = yaml.safe_load(Path("compose.yaml").read_text(encoding="utf-8"))
    environment = compose["services"]["assistant"]["environment"]

    assert (
        environment["LOCAL_AI_GATEWAY_BROKER_ENABLED"]
        == "${LOCAL_AI_GATEWAY_BROKER_ENABLED:-false}"
    )
