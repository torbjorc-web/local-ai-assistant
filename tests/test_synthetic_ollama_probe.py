import asyncio
import builtins
import io
import json
import logging
import os
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from src import synthetic_ollama_probe as probe


VALID = {
    "enabled": True,
    "synthetic_mode": True,
    "model": "gemma3:4b",
    "target_ip": "172.18.0.2",
    "allowed_ip": "172.18.0.2",
}


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("a real network operation was attempted")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(socket.socket, "sendto", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


class SyntheticStream(httpx.AsyncByteStream):
    def __init__(self, content):
        self.content = content

    async def __aiter__(self):
        yield self.content


def response(status=200, payload=None, *, content=None, headers=None):
    if content is None:
        content = json.dumps(payload).encode()
    return httpx.Response(status, headers=headers, stream=SyntheticStream(content))


def success():
    return response(
        payload={
            "model": VALID["model"],
            "done": True,
            "message": {"role": "assistant", "content": "Synthetic reply"},
        }
    )


def install_transport(monkeypatch, handler):
    calls = []
    real_client = httpx.AsyncClient

    def tracked_handler(request):
        calls.append(request)
        return handler(request)

    def transport(**kwargs):
        assert kwargs == {"retries": 0, "trust_env": False}
        return httpx.MockTransport(tracked_handler)

    def client(**kwargs):
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False
        assert kwargs["timeout"].connect == probe.TIMEOUT_SECONDS
        assert kwargs["headers"] == {"Accept-Encoding": "identity"}
        return real_client(**kwargs)

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", transport)
    monkeypatch.setattr(httpx, "AsyncClient", client)
    return calls


def run(**kwargs):
    return asyncio.run(probe.run_probe(**kwargs))


def test_disabled_by_default_does_not_create_client(monkeypatch):
    monkeypatch.setattr(probe, "_create_client", lambda target: pytest.fail("client created"))
    assert run() == {"status": "disabled", "code": "disabled"}


def test_cli_is_disabled_by_default(monkeypatch, capsys):
    monkeypatch.setattr(probe, "_create_client", lambda target: pytest.fail("client created"))
    assert probe.main([]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "status": "disabled",
        "code": "disabled",
    }


@pytest.mark.parametrize(
    "enabled,synthetic_mode",
    [(True, False), (False, True), ("true", True), (True, "true")],
)
def test_invalid_activation_does_not_create_client(monkeypatch, enabled, synthetic_mode):
    monkeypatch.setattr(probe, "_create_client", lambda target: pytest.fail("client created"))
    assert run(**{**VALID, "enabled": enabled, "synthetic_mode": synthetic_mode}) == {
        "status": "error",
        "code": "invalid_activation",
    }


@pytest.mark.parametrize(
    "override",
    [
        {"prompt": "private user prompt"},
        {"model": None},
        {"model": ""},
        {"model": "invalid model"},
        {"model": "a" * 129},
        {"target_ip": "ollama"},
        {"target_ip": "8.8.8.8", "allowed_ip": "8.8.8.8"},
        {"target_ip": "172.18.0.2:11434"},
        {"target_ip": "::1", "allowed_ip": "::1"},
        {"allowed_ip": "172.18.0.3"},
    ],
)
def test_invalid_configuration_prevents_client_creation(monkeypatch, override):
    monkeypatch.setattr(probe, "_create_client", lambda target: pytest.fail("client created"))
    assert run(**{**VALID, **override}) == {
        "status": "error",
        "code": "invalid_configuration",
    }


def test_one_synthetic_post_with_explicit_transport(monkeypatch):
    def handler(request):
        assert request.method == "POST"
        assert str(request.url) == "http://172.18.0.2:11434/api/chat"
        assert json.loads(request.content) == {
            "model": "gemma3:4b",
            "messages": [{"role": "user", "content": probe.SYNTHETIC_MESSAGE}],
            "stream": False,
            "options": {"num_predict": 64},
        }
        return success()

    calls = install_transport(monkeypatch, handler)
    assert run(**VALID) == {"status": "ok", "code": "ok"}
    assert len(calls) == 1


def test_environment_proxy_lookup_is_not_used(monkeypatch):
    def forbidden_proxy_lookup():
        pytest.fail("environment proxy lookup was attempted")

    monkeypatch.setattr(httpx._client, "get_environment_proxies", forbidden_proxy_lookup)
    calls = install_transport(monkeypatch, lambda request: success())
    assert run(**VALID)["status"] == "ok"
    assert len(calls) == 1


def test_ollama_api_key_is_not_read(monkeypatch):
    original_getenv = os.getenv

    def checked_getenv(key, default=None):
        if key == "OLLAMA_API_KEY":
            pytest.fail("Ollama API key was read")
        return original_getenv(key, default)

    monkeypatch.setattr(os, "getenv", checked_getenv)
    calls = install_transport(monkeypatch, lambda request: success())
    assert run(**VALID)["status"] == "ok"
    assert len(calls) == 1


@pytest.mark.parametrize(
    "status,payload,headers,expected",
    [
        (301, {}, {"Location": "http://example.invalid"}, "redirect"),
        (404, {"error": "model 'gemma3:4b' not found"}, {}, "model_missing"),
        (404, {"error": "endpoint not found"}, {}, "http_error"),
        (500, {"error": "private server detail"}, {}, "http_error"),
        (200, [], {}, "invalid_response"),
        (200, {"model": "other", "done": True, "message": {"role": "assistant", "content": "ok"}}, {}, "invalid_response"),
        (200, {"model": "gemma3:4b", "done": False, "message": {"role": "assistant", "content": "ok"}}, {}, "invalid_response"),
        (200, {"model": "gemma3:4b", "done": True, "message": {"role": "assistant", "content": ""}}, {}, "invalid_response"),
        (200, {"model": "gemma3:4b", "done": True, "message": {"role": "user", "content": "ok"}}, {}, "invalid_response"),
        (200, {}, {"Content-Encoding": "gzip"}, "invalid_response"),
    ],
)
def test_errors_are_sanitized_without_redirect_or_retry(
    monkeypatch, status, payload, headers, expected
):
    calls = install_transport(
        monkeypatch, lambda request: response(status, payload, headers=headers)
    )
    assert run(**VALID) == {"status": "error", "code": expected}
    assert len(calls) == 1


@pytest.mark.parametrize("content", [b"not json", b"x" * (probe.MAX_RESPONSE_BYTES + 1)])
def test_invalid_or_oversized_response(monkeypatch, content):
    calls = install_transport(monkeypatch, lambda request: response(content=content))
    assert run(**VALID) == {"status": "error", "code": "invalid_response"}
    assert len(calls) == 1


def test_transport_error_is_not_retried_or_exposed(monkeypatch, capsys):
    secret = "PRIVATE-TRANSPORT-DETAIL"
    logs = io.StringIO()
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [logging.StreamHandler(logs)])
    monkeypatch.setattr(root, "level", logging.NOTSET)

    def handler(request):
        raise httpx.ConnectError(secret, request=request)

    calls = install_transport(monkeypatch, handler)
    assert run(**VALID) == {"status": "error", "code": "transport_error"}
    assert len(calls) == 1
    output = capsys.readouterr()
    assert secret not in output.out + output.err + logs.getvalue()


def test_model_error_body_is_not_exposed(monkeypatch, capsys):
    secret = "PRIVATE-MODEL-DETAIL"
    calls = install_transport(
        monkeypatch,
        lambda request: response(404, {"error": f"model {secret} not found"}),
    )
    result = run(**VALID)
    output = capsys.readouterr()
    assert result == {"status": "error", "code": "model_missing"}
    assert secret not in str(result) + output.out + output.err
    assert len(calls) == 1


def test_unexpected_error_is_sanitized(monkeypatch, capsys):
    secret = "PRIVATE-INTERNAL-DETAIL"
    logs = io.StringIO()
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [logging.StreamHandler(logs)])
    monkeypatch.setattr(root, "level", logging.NOTSET)

    def handler(request):
        raise RuntimeError(secret)

    calls = install_transport(monkeypatch, handler)
    assert run(**VALID) == {"status": "error", "code": "internal_error"}
    assert len(calls) == 1
    output = capsys.readouterr()
    assert secret not in output.out + output.err + logs.getvalue()


def test_http_timeout_is_sanitized_without_retry(monkeypatch):
    def handler(request):
        raise httpx.ReadTimeout("PRIVATE-TIMEOUT", request=request)

    calls = install_transport(monkeypatch, handler)
    assert run(**VALID) == {"status": "error", "code": "timeout"}
    assert len(calls) == 1


def test_total_deadline_cancels_slow_request(monkeypatch):
    async def handler(request):
        await asyncio.sleep(1)
        return success()

    monkeypatch.setattr(probe, "TIMEOUT_SECONDS", 0.01)
    calls = install_transport(monkeypatch, handler)
    assert run(**VALID) == {"status": "error", "code": "timeout"}
    assert len(calls) == 1


def test_probe_does_not_write_files_or_open_sqlite(monkeypatch):
    calls = install_transport(monkeypatch, lambda request: success())
    original_open = builtins.open
    original_io_open = io.open
    original_os_open = os.open

    def checked_open(file, mode="r", *args, **kwargs):
        if any(flag in mode for flag in "wax+"):
            pytest.fail("persistent file write attempted")
        return original_open(file, mode, *args, **kwargs)

    def checked_io_open(file, mode="r", *args, **kwargs):
        if any(flag in mode for flag in "wax+"):
            pytest.fail("persistent file write attempted")
        return original_io_open(file, mode, *args, **kwargs)

    def checked_os_open(path, flags, *args, **kwargs):
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            pytest.fail("persistent file write attempted")
        return original_os_open(path, flags, *args, **kwargs)

    def forbidden(*args, **kwargs):
        pytest.fail("database or directory creation attempted")

    monkeypatch.setattr(builtins, "open", checked_open)
    monkeypatch.setattr(io, "open", checked_io_open)
    monkeypatch.setattr(os, "open", checked_os_open)
    monkeypatch.setattr(os, "mkdir", forbidden)
    monkeypatch.setattr(sqlite3, "connect", forbidden)
    assert run(**VALID) == {"status": "ok", "code": "ok"}
    assert len(calls) == 1


def test_fresh_probe_import_excludes_storage_jobagent_oda_and_sdk():
    code = """
import builtins
original = builtins.__import__
forbidden = ('sqlite3', '_sqlite3', 'src.memory', 'src.document_store',
             'src.rag', 'src.api', 'src.job_agent', 'src.jobagent',
             'src.oda', 'src.services.job', 'ollama')
def guarded(name, *args, **kwargs):
    if any(name == item or name.startswith(item + '.') or
           name.startswith(item + '_') for item in forbidden):
        raise AssertionError('forbidden import')
    return original(name, *args, **kwargs)
builtins.__import__ = guarded
import src.synthetic_ollama_probe
import asyncio
import httpx
import json
class Stream(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield json.dumps({'model': 'gemma3:4b', 'done': True,
                          'message': {'role': 'assistant', 'content': 'synthetic'}}).encode()
def handler(request):
    return httpx.Response(200, stream=Stream())
httpx.AsyncHTTPTransport = lambda **kwargs: httpx.MockTransport(handler)
result = asyncio.run(src.synthetic_ollama_probe.run_probe(
    enabled=True, synthetic_mode=True, model='gemma3:4b',
    target_ip='172.18.0.2', allowed_ip='172.18.0.2'))
assert result == {'status': 'ok', 'code': 'ok'}
import sys
assert not any(name == item or name.startswith(item + '.') or
               name.startswith(item + '_')
               for name in sys.modules for item in forbidden)
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_cli_rejects_user_prompt_without_leaking_it(capsys):
    secret = "PRIVATE-USER-PROMPT"
    assert probe.main(["--prompt", secret]) == 1
    output = capsys.readouterr()
    assert secret not in output.out + output.err
    assert json.loads(output.out) == {
        "status": "error",
        "code": "invalid_configuration",
    }
