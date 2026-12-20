import http.client
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request

import pytest

from src.services import job_network
from src.services import job_readonly_reader

_ORIGINAL_RESOLVER = job_readonly_reader._resolve_public


@pytest.fixture
def service(monkeypatch):
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append((self.path, dict(self.headers)))
            if self.path == "/api/v1/feed/fallback" and not self.headers.get("Authorization"):
                self.send_response(401)
                self.end_headers()
                return
            if self.path == "/api/publicToken":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"synthetic-public-token")
                return
            if self.path == "/api/v1/feed/not-modified":
                self.send_response(304)
                self.end_headers()
                return
            if self.path.startswith("/api/v1/feed/redirect"):
                self.send_response(302)
                self.send_header("Location", "https://127.0.0.1/private")
                self.end_headers()
                return
            if self.path.startswith("/search?q=redirect"):
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:8080/admin")
                self.end_headers()
                return
            if self.path.startswith("/search?q=error"):
                self.send_response(503)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"items": [], "results": []}')

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    observed = []
    monkeypatch.setattr(job_readonly_reader, "_resolve_public", lambda host: "93.184.216.34")

    def nav_connection(host, address, timeout):
        observed.append((host, address))
        return http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=timeout)

    monkeypatch.setattr(job_readonly_reader, "_connection", nav_connection)
    monkeypatch.setattr(
        job_network, "_searx_connection",
        lambda host, timeout: http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=timeout),
    )
    try:
        yield received, observed
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_nav_allowed_get_pins_address_and_never_uses_cookies(service):
    received, observed = service
    request = Request("https://pam-stilling-feed.nav.no/api/v1/feed?last=true")
    with job_network.open_nav_request(request, timeout=1) as response:
        assert b'"items"' in response.read()
    assert observed == [("pam-stilling-feed.nav.no", "93.184.216.34")]
    assert received[0][0] == "/api/v1/feed?last=true"
    assert "Cookie" not in received[0][1]


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_nav_writes_are_blocked_before_transport(service, method):
    received, observed = service
    request = Request("https://pam-stilling-feed.nav.no/api/v1/feed", method=method)
    with pytest.raises(job_network.JobNetworkPolicyError):
        job_network.open_nav_request(request, timeout=1)
    assert received == observed == []


@pytest.mark.parametrize("url", [
    "https://pam-stilling-feed.nav.no/api/v1/feed?delete=true",
    "https://pam-stilling-feed.nav.no/api/v1/delete/1",
    "https://127.0.0.1/api/v1/feed",
    "https://pam-stilling-feed.nav.no.evil.test/api/v1/feed",
])
def test_nav_rejects_unapproved_hosts_and_paths(service, url):
    received, observed = service
    with pytest.raises(job_network.JobNetworkPolicyError):
        job_network.open_nav_request(Request(url), timeout=1)
    assert received == observed == []


def test_nav_redirect_is_blocked_without_followup(service):
    received, _ = service
    request = Request("https://pam-stilling-feed.nav.no/api/v1/feed/redirect")
    with pytest.raises(job_network.JobNetworkPolicyError):
        job_network.open_nav_request(request, timeout=1)
    assert len(received) == 1


def test_nav_public_token_fallback_and_no_configured_user_token(monkeypatch, service):
    from src.job_agent import create_job_agent_runtime

    received, _ = service
    monkeypatch.setenv("JOBAGENT_READONLY_NETWORK_ENABLED", "true")
    monkeypatch.setenv("ARBEIDSPLASSEN_FEED_TOKEN", "synthetic-private-token")
    provider = create_job_agent_runtime(db_path="unused").arbeidsplassen_provider
    payload = provider._open_json("https://pam-stilling-feed.nav.no/api/v1/feed/fallback")
    assert payload["items"] == []
    assert [path for path, _ in received] == [
        "/api/v1/feed/fallback", "/api/publicToken", "/api/v1/feed/fallback"
    ]
    assert "Authorization" not in received[0][1]
    assert "Authorization" not in received[1][1]
    assert received[2][1]["Authorization"] == "Bearer synthetic-public-token"


def test_nav_not_modified_remains_read_only(service, monkeypatch):
    from src.job_agent import create_job_agent_runtime

    monkeypatch.setenv("JOBAGENT_READONLY_NETWORK_ENABLED", "true")
    received, _ = service
    provider = create_job_agent_runtime(db_path="unused").arbeidsplassen_provider
    assert provider._open_json("https://pam-stilling-feed.nav.no/api/v1/feed/not-modified") is None
    assert len(received) == 1


def test_nav_rejects_cookie_before_transport(service):
    request = Request(
        "https://pam-stilling-feed.nav.no/api/v1/feed",
        headers={"Cookie": "session=synthetic-secret"},
    )
    with pytest.raises(job_network.JobNetworkPolicyError):
        job_network.open_nav_request(request)
    assert service[0] == service[1] == []


def test_nav_private_dns_answer_is_rejected(monkeypatch, service):
    received, observed = service
    monkeypatch.setattr(job_readonly_reader, "_resolve_public", _ORIGINAL_RESOLVER)
    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 443))
        ],
    )
    with pytest.raises(job_network.JobNetworkPolicyError):
        job_network.open_nav_request(
            Request("https://pam-stilling-feed.nav.no/api/v1/feed"), timeout=1
        )
    assert received == observed == []


def test_searx_search_only_get(service):
    received, _ = service
    with job_network.open_job_search("http://localhost:8080/search?q=jobs&format=json", timeout=1) as response:
        assert b'"results"' in response.read()
    assert received[0][0] == "/search?q=jobs&format=json"


@pytest.mark.parametrize("url", [
    "http://localhost:8081/search?q=jobs&format=json",
    "http://localhost:8080/admin",
    "http://127.0.0.1:8765/search?q=jobs&format=json",
    "http://searxng:8080/search?q=jobs&format=json&action=delete",
    "http://169.254.169.254/search?q=jobs&format=json",
])
def test_searx_denies_other_local_services_and_endpoints(service, url):
    received, _ = service
    with pytest.raises(job_network.JobNetworkPolicyError):
        job_network.open_job_search(url, timeout=1)
    assert received == []


def test_searx_post_is_rejected(service):
    received, _ = service
    request = Request("http://localhost:8080/search?q=jobs&format=json", method="POST")
    with pytest.raises(job_network.JobNetworkPolicyError):
        job_network.open_job_search(request, timeout=1)
    assert received == []


@pytest.mark.parametrize("query", ["redirect", "error"])
def test_searx_redirect_or_failure_is_not_followed(service, query):
    received, _ = service
    with pytest.raises(job_network.JobNetworkPolicyError):
        job_network.open_job_search(f"http://localhost:8080/search?q={query}&format=json", timeout=1)
    assert len(received) == 1


@pytest.mark.parametrize("address", ["127.0.0.1", "169.254.169.254", "93.184.216.34"])
def test_searx_docker_name_rejects_non_private_dns_answers(monkeypatch, address):
    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 8080))
        ],
    )
    with pytest.raises(job_network.JobNetworkPolicyError):
        job_network._searx_connection("searxng", 1)


def test_searx_docker_connection_pins_validated_address(monkeypatch):
    observed = []
    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("10.0.0.8", 8080))
        ],
    )

    class FakeSocket:
        def settimeout(self, timeout):
            pass

        def connect(self, address):
            observed.append(address)

        def close(self):
            pass

    monkeypatch.setattr(socket, "socket", lambda *args: FakeSocket())
    connection = job_network._searx_connection("searxng", 1)
    connection.connect()
    assert observed == [("10.0.0.8", 8080)]


def test_network_denial_log_does_not_contain_query_secret(service, caplog):
    with pytest.raises(job_network.JobNetworkPolicyError):
        job_network.open_job_search("http://localhost:8080/admin?secret=synthetic-secret")
    assert "synthetic-secret" not in caplog.text
    assert service[0] == []


def test_jobagent_bridge_isolated_but_default_bridge_unchanged(tmp_path, monkeypatch):
    from src.tools import create_default_tool_registry, create_job_agent_tool_registry
    from src.tools.ego_browser_tool import ego_read_page

    monkeypatch.setenv("JOBAGENT_READONLY_NETWORK_ENABLED", "true")
    default = create_default_tool_registry()
    job = create_job_agent_tool_registry(db_path=tmp_path / "jobs.db")
    assert default.get("ego_read_page").handler is ego_read_page
    assert job.get("ego_read_page").handler is not ego_read_page
