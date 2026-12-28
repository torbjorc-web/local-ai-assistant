import socket
import threading
import time

import pytest

from src.gateway_broker_client import GatewayBrokerClient, GatewayBrokerError


class FakeBroker:
    def __init__(self, socket_path, response, *, delay=0):
        self.socket_path = socket_path
        self.response = response
        self.delay = delay
        self.request = None
        self.thread = None
        self.listener = None

    def start(self):
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(str(self.socket_path))
        self.listener.listen(1)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        assert self.listener is not None
        try:
            connection, _address = self.listener.accept()
            with connection:
                request = bytearray()
                while b"\n" not in request:
                    chunk = connection.recv(1024)
                    if not chunk:
                        break
                    request.extend(chunk)
                self.request = bytes(request)
                if self.delay:
                    time.sleep(self.delay)
                if self.response is not None:
                    try:
                        connection.sendall(self.response)
                    except OSError:
                        pass
        finally:
            self.listener.close()

    def close(self):
        assert self.thread is not None
        self.thread.join(timeout=2)
        assert not self.thread.is_alive(), "fake broker did not finish"


@pytest.fixture
def fake_broker(tmp_path):
    brokers = []

    def start(response, *, delay=0):
        broker = FakeBroker(
            tmp_path / f"broker-{len(brokers)}.sock",
            response,
            delay=delay,
        )
        broker.start()
        brokers.append(broker)
        return broker

    yield start

    for broker in brokers:
        broker.close()


def test_sends_only_fixed_operation_and_returns_health(fake_broker):
    broker = fake_broker(b'{"ok":true,"result":{"healthy":true}}\n')

    assert GatewayBrokerClient(broker.socket_path).synthetic_health() is True
    assert broker.request == b'{"operation_id":"synthetic.health"}\n'


def test_operation_cannot_be_selected_by_caller():
    client = GatewayBrokerClient()

    with pytest.raises(TypeError):
        client.synthetic_health("arbitrary")


def test_false_health_is_a_valid_result(fake_broker):
    broker = fake_broker(b'{"ok":true,"result":{"healthy":false}}\n')

    assert GatewayBrokerClient(broker.socket_path).synthetic_health() is False


def test_broker_error_is_propagated_without_fallback(fake_broker):
    broker = fake_broker(b'{"ok":false,"error":"GATEWAY_UNAVAILABLE"}\n')

    with pytest.raises(GatewayBrokerError) as error:
        GatewayBrokerClient(broker.socket_path).synthetic_health()

    assert error.value.code == "GATEWAY_UNAVAILABLE"


@pytest.mark.parametrize(
    ("response", "expected_code"),
    [
        (b"not-json\n", "invalid_response"),
        (b'{"ok":true,"result":{"healthy":1}}\n', "invalid_response"),
        (b'{"ok":true,"result":{"healthy":true},"extra":1}\n', "invalid_response"),
        (b'{"ok":false,"error":"bad input"}\n', "invalid_response"),
        (b'{"ok":true,"ok":true,"result":{"healthy":true}}\n', "invalid_response"),
        (b'{"ok":true,"result":{"healthy":true}}', "incomplete_response"),
        (b'{"ok":true,"result":{"healthy":true}}\nextra\n', "invalid_response"),
        (b"x" * 1025 + b"\n", "response_too_large"),
    ],
)
def test_invalid_broker_responses_fail_closed(fake_broker, response, expected_code):
    broker = fake_broker(response)

    with pytest.raises(GatewayBrokerError) as error:
        GatewayBrokerClient(broker.socket_path).synthetic_health()

    assert error.value.code == expected_code


def test_request_timeout_is_bounded_and_fails_closed(fake_broker):
    broker = fake_broker(
        b'{"ok":true,"result":{"healthy":true}}\n',
        delay=0.15,
    )

    with pytest.raises(GatewayBrokerError) as error:
        GatewayBrokerClient(broker.socket_path, timeout=0.03).synthetic_health()

    assert error.value.code == "timeout"


def test_missing_broker_fails_closed(tmp_path):
    client = GatewayBrokerClient(tmp_path / "missing.sock")

    with pytest.raises(GatewayBrokerError) as error:
        client.synthetic_health()

    assert error.value.code == "broker_unavailable"


@pytest.mark.parametrize("timeout", [0, -1, 5.1, float("nan"), True])
def test_invalid_timeout_is_rejected(timeout, tmp_path):
    with pytest.raises(ValueError):
        GatewayBrokerClient(tmp_path / "broker.sock", timeout=timeout)


def test_relative_socket_path_is_rejected():
    with pytest.raises(ValueError):
        GatewayBrokerClient("broker.sock")
