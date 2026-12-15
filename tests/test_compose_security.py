from pathlib import Path

import pytest
import yaml


@pytest.mark.parametrize(
    ("service", "binding"),
    [
        ("assistant", "127.0.0.1:8000:8000"),
        ("ollama", "127.0.0.1:11434:11434"),
        ("searxng", "127.0.0.1:8080:8080"),
    ],
)
def test_service_port_is_bound_to_localhost(service, binding):
    compose_path = (
        Path(__file__).resolve().parents[1]
        / "compose.yaml"
    )

    with compose_path.open(encoding="utf-8") as file:
        compose = yaml.safe_load(file)

    ports = compose["services"][service]["ports"]

    assert ports == [binding]
