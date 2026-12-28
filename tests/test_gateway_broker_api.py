import pytest
from fastapi.testclient import TestClient

from src import gateway_broker_api
from src.api import app
from src.gateway_broker_client import GatewayBrokerError


@pytest.fixture
def client(authenticated_session):
    return TestClient(
        app,
        cookies={"session": authenticated_session},
        headers={"Origin": "http://testserver"},
    )


@pytest.mark.parametrize("enabled_value", [None, "false", "yes"])
def test_feature_switch_is_disabled_by_default_and_invalid_values(
    client,
    monkeypatch,
    enabled_value,
):
    if enabled_value is None:
        monkeypatch.delenv("LOCAL_AI_GATEWAY_BROKER_ENABLED", raising=False)
    else:
        monkeypatch.setenv("LOCAL_AI_GATEWAY_BROKER_ENABLED", enabled_value)

    def unexpected_client_creation():
        pytest.fail("disabled feature must not create a broker client")

    monkeypatch.setattr(
        gateway_broker_api,
        "GatewayBrokerClient",
        unexpected_client_creation,
    )

    response = client.get("/gateway-broker/synthetic-health")

    assert response.status_code == 503
    assert response.json() == {
        "status": "disabled",
        "code": "feature_disabled",
        "message": "Gateway Broker integration is disabled.",
    }


def test_enabled_feature_calls_only_synthetic_health(client, monkeypatch):
    monkeypatch.setenv("LOCAL_AI_GATEWAY_BROKER_ENABLED", "true")
    calls = []

    class FakeBrokerClient:
        def synthetic_health(self):
            calls.append("synthetic.health")
            return True

    monkeypatch.setattr(
        gateway_broker_api,
        "GatewayBrokerClient",
        FakeBrokerClient,
    )

    response = client.get("/gateway-broker/synthetic-health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "operation_id": "synthetic.health",
        "healthy": True,
    }
    assert calls == ["synthetic.health"]


def test_enabled_endpoint_still_requires_an_authenticated_session(monkeypatch):
    monkeypatch.setenv("LOCAL_AI_GATEWAY_BROKER_ENABLED", "true")

    def unexpected_client_creation():
        pytest.fail("unauthenticated request must not create a broker client")

    monkeypatch.setattr(
        gateway_broker_api,
        "GatewayBrokerClient",
        unexpected_client_creation,
    )

    response = TestClient(app).get("/gateway-broker/synthetic-health")

    assert response.status_code == 401


def test_enabled_feature_reports_broker_failure_without_fallback(
    client,
    monkeypatch,
):
    monkeypatch.setenv("LOCAL_AI_GATEWAY_BROKER_ENABLED", "true")

    class UnavailableBrokerClient:
        def synthetic_health(self):
            raise GatewayBrokerError("broker_unavailable")

    monkeypatch.setattr(
        gateway_broker_api,
        "GatewayBrokerClient",
        UnavailableBrokerClient,
    )

    response = client.get("/gateway-broker/synthetic-health")

    assert response.status_code == 503
    assert response.json() == {
        "status": "error",
        "code": "broker_unavailable",
        "message": "Gateway Broker is unavailable or returned an invalid response.",
    }
