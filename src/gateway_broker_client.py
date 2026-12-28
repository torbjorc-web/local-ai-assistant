"""Fail-closed client for the fixed Local AI gateway-broker operation."""

from __future__ import annotations

import json
import math
import re
import socket
import time
from pathlib import Path


BROKER_SOCKET_PATH = Path("/run/aigw-gateway-broker/broker.sock")
BROKER_TIMEOUT_SECONDS = 2.0
MAX_TIMEOUT_SECONDS = 5.0
MAX_RESPONSE_BYTES = 1024
_REQUEST = b'{"operation_id":"synthetic.health"}\n'
_BROKER_ERROR_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}\Z")


class GatewayBrokerError(RuntimeError):
    """A broker request failed or the broker response was invalid."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class GatewayBrokerClient:
    """Request only ``synthetic.health`` from the local Unix-socket broker."""

    def __init__(
        self,
        socket_path: str | Path = BROKER_SOCKET_PATH,
        *,
        timeout: float = BROKER_TIMEOUT_SECONDS,
    ):
        self.socket_path = Path(socket_path)
        if not self.socket_path.is_absolute():
            raise ValueError("broker socket path must be absolute")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or not 0 < timeout <= MAX_TIMEOUT_SECONDS
        ):
            raise ValueError("broker timeout is outside allowed bounds")
        self.timeout = float(timeout)

    def synthetic_health(self) -> bool:
        """Return the broker's health result or raise without any fallback."""
        deadline = time.monotonic() + self.timeout
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(self._remaining(deadline))
                connection.connect(str(self.socket_path))
                connection.settimeout(self._remaining(deadline))
                connection.sendall(_REQUEST)
                connection.shutdown(socket.SHUT_WR)
                response = self._read_response(connection, deadline)
            return self._parse_response(response)
        except GatewayBrokerError:
            raise
        except TimeoutError as exc:
            raise GatewayBrokerError("timeout") from exc
        except OSError as exc:
            raise GatewayBrokerError("broker_unavailable") from exc

    @staticmethod
    def _remaining(deadline: float) -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise GatewayBrokerError("timeout")
        return remaining

    @classmethod
    def _read_response(cls, connection: socket.socket, deadline: float) -> bytes:
        received = bytearray()
        while True:
            remaining_capacity = MAX_RESPONSE_BYTES + 1 - len(received)
            if remaining_capacity <= 0:
                raise GatewayBrokerError("response_too_large")
            connection.settimeout(cls._remaining(deadline))
            chunk = connection.recv(remaining_capacity)
            if not chunk:
                raise GatewayBrokerError("incomplete_response")

            newline = chunk.find(b"\n")
            if newline >= 0:
                if newline != len(chunk) - 1:
                    raise GatewayBrokerError("invalid_response")
                received.extend(chunk[:newline])
                if len(received) > MAX_RESPONSE_BYTES:
                    raise GatewayBrokerError("response_too_large")
                cls._require_eof(connection, deadline)
                return bytes(received)

            received.extend(chunk)
            if len(received) > MAX_RESPONSE_BYTES:
                raise GatewayBrokerError("response_too_large")

    @classmethod
    def _require_eof(cls, connection: socket.socket, deadline: float) -> None:
        connection.settimeout(cls._remaining(deadline))
        if connection.recv(1):
            raise GatewayBrokerError("invalid_response")

    @staticmethod
    def _object_without_duplicates(
        pairs: list[tuple[str, object]],
    ) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    @staticmethod
    def _reject_json_constant(_value: str) -> None:
        raise ValueError("non-standard JSON constant")

    @classmethod
    def _parse_response(cls, response: bytes) -> bool:
        try:
            payload = json.loads(
                response.decode("utf-8"),
                object_pairs_hook=cls._object_without_duplicates,
                parse_constant=cls._reject_json_constant,
            )
        except (UnicodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
            raise GatewayBrokerError("invalid_response") from exc

        if not isinstance(payload, dict):
            raise GatewayBrokerError("invalid_response")
        if payload.get("ok") is True:
            result = payload.get("result")
            if (
                set(payload) != {"ok", "result"}
                or not isinstance(result, dict)
                or set(result) != {"healthy"}
                or type(result["healthy"]) is not bool
            ):
                raise GatewayBrokerError("invalid_response")
            return result["healthy"]
        if payload.get("ok") is False:
            error = payload.get("error")
            if (
                set(payload) != {"ok", "error"}
                or not isinstance(error, str)
                or not _BROKER_ERROR_CODE.fullmatch(error)
            ):
                raise GatewayBrokerError("invalid_response")
            raise GatewayBrokerError(error)
        raise GatewayBrokerError("invalid_response")
