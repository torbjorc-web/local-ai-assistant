import http.client
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from src.services import job_readonly_reader as reader


@pytest.fixture
def local_server(monkeypatch):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.command, self.path, dict(self.headers)))
            if self.path == "/job/ad/2":
                self.send_response(302)
                self.send_header("Location", "https://127.0.0.1/admin")
                self.end_headers()
                return
            if self.path == "/job/ad/3":
                self.send_response(302)
                self.send_header("Location", "/job/ad/1")
                self.end_headers()
                return
            body = (
                b"<html><title>Test job</title><script>fetch('/delete');"
                b"window.open('/job/ad/11');new WebSocket('wss://evil.test/ws')</script>"
                b"<iframe src='/job/ad/9'></iframe><img src='/job/ad/10'></html>"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def do_HEAD(self):
            requests.append((self.command, self.path, dict(self.headers)))
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    real_getaddrinfo = socket.getaddrinfo

    def fake_getaddrinfo(host, *args, **kwargs):
        if host in {"www.finn.no", "arbeidsplassen.nav.no"}:
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", 443))]
        if host == "127.0.0.1":
            return real_getaddrinfo(host, *args, **kwargs)
        raise AssertionError("Unexpected DNS lookup")

    monkeypatch.setattr(reader.socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(
        reader,
        "_connection",
        lambda hostname, address, timeout: http.client.HTTPConnection(
            "127.0.0.1", server.server_port, timeout=timeout
        ),
    )
    try:
        yield requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_get_and_head_use_anonymous_request(local_server):
    page = reader.fetch_job_page("https://www.finn.no/job/ad/1")
    head = reader.fetch_job_page("https://www.finn.no/job/ad/1", method="HEAD")

    assert page.body.startswith("<html>")
    assert head.body == ""
    assert [request[0] for request in local_server] == ["GET", "HEAD"]
    for _, _, headers in local_server:
        assert "Cookie" not in headers
        assert "Authorization" not in headers


def test_finn_search_and_nav_ad_are_allowed(local_server):
    reader.fetch_job_page("https://www.finn.no/job/search?q=data+engineer")
    reader.fetch_job_page(
        "https://arbeidsplassen.nav.no/stillinger/stilling/"
        "00000000-0000-0000-0000-000000000001"
    )
    assert len(local_server) == 2


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
def test_unsafe_methods_are_rejected_before_network(local_server, method):
    with pytest.raises(reader.JobPageReadError):
        reader.fetch_job_page("https://www.finn.no/job/ad/1", method=method)
    assert local_server == []


@pytest.mark.parametrize(
    "url",
    [
        "http://www.finn.no/job/ad/1",
        "https://www.finn.no.evil.test/job/ad/1",
        "https://www.finn.no@evil.test/job/ad/1",
        "https://www.finn.no:444/job/ad/1",
        "https://127.0.0.1/job/ad/1",
        "file:///job/ad/1",
        "https://www.finn.no/job/ad/1?delete=true",
        "https://www.finn.no/job/ad/1/../../delete",
        "https://www.finn.no/job/%61d/1",
        "https://www.finn.no/job/search?q=test&action=delete",
        "https://arbeidsplassen.nav.no/stillinger/stilling/delete",
    ],
)
def test_unapproved_urls_are_rejected_before_network(local_server, url):
    with pytest.raises(reader.JobPageReadError):
        reader.fetch_job_page(url)
    assert local_server == []


def test_redirect_is_revalidated_before_following(local_server):
    with pytest.raises(reader.JobPageReadError):
        reader.fetch_job_page("https://www.finn.no/job/ad/2")
    assert len(local_server) == 1


def test_safe_redirect_is_followed_without_forwarding_credentials(local_server):
    page = reader.fetch_job_page("https://www.finn.no/job/ad/3")
    assert page.url == "https://www.finn.no/job/ad/1"
    assert len(local_server) == 2
    assert all("Cookie" not in request[2] for request in local_server)


def test_private_dns_address_is_rejected(monkeypatch, local_server):
    monkeypatch.setattr(
        reader.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 443))
        ],
    )
    with pytest.raises(reader.JobPageReadError):
        reader.fetch_job_page("https://www.finn.no/job/ad/1")
    assert local_server == []


def test_mixed_public_and_private_dns_answers_are_rejected(monkeypatch, local_server):
    monkeypatch.setattr(
        reader.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("169.254.169.254", 443)),
        ],
    )
    with pytest.raises(reader.JobPageReadError):
        reader.fetch_job_page("https://www.finn.no/job/ad/1")
    assert local_server == []


def test_ipv6_dns_answer_is_rejected(monkeypatch, local_server):
    monkeypatch.setattr(
        reader.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("::1", 443, 0, 0))
        ],
    )
    with pytest.raises(reader.JobPageReadError):
        reader.fetch_job_page("https://www.finn.no/job/ad/1")
    assert local_server == []


def test_pinned_connection_uses_validated_address_and_original_tls_name(monkeypatch):
    observed = {}

    class FakeSocket:
        def settimeout(self, value):
            observed["timeout"] = value

        def connect(self, address):
            observed["address"] = address

        def close(self):
            observed["closed"] = True

    class FakeTLS:
        def wrap_socket(self, sock, *, server_hostname):
            observed["server_hostname"] = server_hostname
            return sock

    monkeypatch.setattr(reader.socket, "socket", lambda *args: FakeSocket())
    monkeypatch.setattr(reader.ssl, "create_default_context", lambda: FakeTLS())
    connection = reader._connection("www.finn.no", "93.184.216.34", 5)
    connection.connect()
    assert observed == {
        "timeout": 5,
        "address": ("93.184.216.34", 443),
        "server_hostname": "www.finn.no",
    }


def test_blocked_url_log_does_not_include_sensitive_query(local_server, caplog):
    with pytest.raises(reader.JobPageReadError):
        reader.fetch_job_page("https://www.finn.no/job/ad/1?token=private-value")
    assert "private-value" not in caplog.text
    assert local_server == []


def test_jobagent_uses_the_restricted_reader_when_enabled(monkeypatch):
    from src.job_agent import create_job_agent_runtime

    monkeypatch.setenv("JOBAGENT_READONLY_NETWORK_ENABLED", "true")
    runtime = create_job_agent_runtime(search_service=object(), db_path="unused")
    assert isinstance(runtime.page_reader, reader.ReadOnlyJobPageReader)


@pytest.mark.anyio
async def test_job_verification_tool_uses_restricted_reader(local_server, monkeypatch):
    from src.tools.job_agent_tool import create_job_verify_advertisement_tool

    monkeypatch.setenv("JOBAGENT_READONLY_NETWORK_ENABLED", "true")
    tool = create_job_verify_advertisement_tool()
    with pytest.raises(reader.JobPageReadError):
        await tool.handler(url="https://evil.test/job/ad/1")
    assert local_server == []


@pytest.mark.anyio
async def test_job_reader_returns_static_html_without_executing_script(local_server):
    page = await reader.ReadOnlyJobPageReader().read_page("https://www.finn.no/job/ad/1")
    assert page.title == "Test job"
    assert "<script>" in page.snapshot
    assert len(local_server) == 1


@pytest.mark.anyio
async def test_jobagent_bridge_uses_static_reader_without_extra_requests(local_server, tmp_path, monkeypatch):
    from src.tools import create_job_agent_tool_registry

    monkeypatch.setenv("JOBAGENT_READONLY_NETWORK_ENABLED", "true")
    registry = create_job_agent_tool_registry(db_path=tmp_path / "jobs.db")
    result = await registry.execute("ego_read_page", {"url": "https://www.finn.no/job/ad/1"})
    assert result["title"] == "Test job"
    assert len(local_server) == 1
    assert "Cookie" not in local_server[0][2]
    assert "Authorization" not in local_server[0][2]


@pytest.fixture
def anyio_backend():
    return "asyncio"
