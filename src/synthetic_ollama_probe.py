import argparse
import asyncio
import ipaddress
import json
import re
import sys
from collections.abc import Mapping, Sequence

import httpx

from src.ollama_chat_core import call_chat


TIMEOUT_SECONDS = 20.0
MAX_RESPONSE_BYTES = 65_536
SYNTHETIC_MESSAGE = "Reply with a short synthetic greeting."
MODEL_PATTERN = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._-]*"
    r"(?:/[A-Za-z0-9][A-Za-z0-9._-]*){0,2}"
    r"(?::[A-Za-z0-9][A-Za-z0-9._-]*)?"
)
PRIVATE_NETWORKS = tuple(
    ipaddress.IPv4Network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)


class ProbeError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _error(code: str) -> dict[str, str]:
    return {"status": "error", "code": code}


def _valid_target(target_ip: object, allowed_ip: object) -> bool:
    if not isinstance(target_ip, str) or not isinstance(allowed_ip, str):
        return False
    try:
        target = ipaddress.IPv4Address(target_ip)
        allowed = ipaddress.IPv4Address(allowed_ip)
    except ipaddress.AddressValueError:
        return False
    return target == allowed and (
        target == ipaddress.IPv4Address("127.0.0.1")
        or any(target in network for network in PRIVATE_NETWORKS)
    )


def _create_client(target_ip: str) -> httpx.AsyncClient:
    transport = httpx.AsyncHTTPTransport(retries=0, trust_env=False)
    return httpx.AsyncClient(
        base_url=f"http://{target_ip}:11434",
        transport=transport,
        trust_env=False,
        follow_redirects=False,
        timeout=httpx.Timeout(TIMEOUT_SECONDS),
        headers={"Accept-Encoding": "identity"},
    )


class _ProbeChatClient:
    def __init__(self, client: httpx.AsyncClient):
        self._client = client

    async def chat(
        self, *, model: str, messages: Sequence[Mapping[str, str]]
    ) -> dict:
        async with self._client.stream(
            "POST",
            "/api/chat",
            json={
                "model": model,
                "messages": list(messages),
                "stream": False,
                "options": {"num_predict": 64},
            },
        ) as response:
            if 300 <= response.status_code < 400:
                raise ProbeError("redirect")
            if response.status_code != 200 and response.status_code != 404:
                raise ProbeError("http_error")
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ProbeError("invalid_response")
            chunks = []
            size = 0
            async for chunk in response.aiter_raw():
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise ProbeError("invalid_response")
                chunks.append(chunk)

            try:
                result = json.loads(b"".join(chunks))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise ProbeError("invalid_response") from None

            if response.status_code == 404:
                error = result.get("error") if isinstance(result, dict) else None
                if isinstance(error, str) and "model" in error.lower() and (
                    "not found" in error.lower() or "does not exist" in error.lower()
                ):
                    raise ProbeError("model_missing")
                raise ProbeError("http_error")
            if not isinstance(result, dict):
                raise ProbeError("invalid_response")
            return result


async def run_probe(
    *,
    enabled: object = False,
    synthetic_mode: object = False,
    model: object = None,
    target_ip: object = None,
    allowed_ip: object = None,
    prompt: object = None,
) -> dict[str, str]:
    if enabled is False and synthetic_mode is False:
        return {"status": "disabled", "code": "disabled"}
    if enabled is not True or synthetic_mode is not True:
        return _error("invalid_activation")
    if (
        prompt is not None
        or not isinstance(model, str)
        or len(model) > 128
        or MODEL_PATTERN.fullmatch(model) is None
        or not isinstance(target_ip, str)
        or not _valid_target(target_ip, allowed_ip)
    ):
        return _error("invalid_configuration")

    try:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            async with _create_client(target_ip) as client:
                result = await call_chat(
                    _ProbeChatClient(client),
                    model=model,
                    messages=[{"role": "user", "content": SYNTHETIC_MESSAGE}],
                )
        message = result.get("message")
        if (
            result.get("model") != model
            or result.get("done") is not True
            or not isinstance(message, dict)
            or message.get("role") != "assistant"
            or not isinstance(message.get("content"), str)
            or not message["content"].strip()
        ):
            raise ProbeError("invalid_response")
        return {"status": "ok", "code": "ok"}
    except ProbeError as error:
        return _error(error.code)
    except (TimeoutError, httpx.TimeoutException):
        return _error("timeout")
    except httpx.RequestError:
        return _error("transport_error")
    except Exception:
        return _error("internal_error")


class _QuietParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ValueError("invalid arguments")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _QuietParser(add_help=False)
    parser.add_argument("--confirm-synthetic", action="store_true")
    parser.add_argument("--model")
    parser.add_argument("--target-ip")
    parser.add_argument("--allowed-ip")
    try:
        args = parser.parse_args(argv)
    except ValueError:
        result = _error("invalid_configuration")
    else:
        result = asyncio.run(
            run_probe(
                enabled=args.confirm_synthetic,
                synthetic_mode=args.confirm_synthetic,
                model=args.model,
                target_ip=args.target_ip,
                allowed_ip=args.allowed_ip,
            )
        )
    print(json.dumps(result))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
