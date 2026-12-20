import http.client
import io
import ipaddress
import logging
import os
import re
import socket
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlsplit
from urllib.request import Request

from src.services import job_readonly_reader


_NAV_HOST = "pam-stilling-feed.nav.no"
_PRIVATE_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_LOG = logging.getLogger(__name__)


class JobNetworkPolicyError(RuntimeError):
    """A JobAgent network request failed or was denied."""

    def __init__(self, message):
        _LOG.warning("JobAgent request blocked or failed: %s", message)
        super().__init__(message)


def readonly_network_enabled():
    value = os.getenv("JOBAGENT_READONLY_NETWORK_ENABLED", "").strip().lower()
    if value not in {"", "false", "0", "true"}:
        _LOG.warning("Invalid JOBAGENT_READONLY_NETWORK_ENABLED value; using existing clients")
    return value == "true"


def _url_parts(url):
    if not isinstance(url, str) or any(ord(char) <= 32 or ord(char) == 127 for char in url):
        raise JobNetworkPolicyError("Invalid network URL")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as error:
        raise JobNetworkPolicyError("Invalid network URL") from error
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise JobNetworkPolicyError("Network URL credentials or fragment are not allowed")
    return parsed, port


def _response(body, status):
    result = io.BytesIO(body)
    result.status = status
    return result


def open_nav_request(request, timeout=30.0):
    if not isinstance(request, Request) or request.get_method() != "GET" or request.data is not None:
        raise JobNetworkPolicyError("NAV feed permits GET only")
    parsed, port = _url_parts(request.full_url)
    path = parsed.path
    feed = path == "/api/v1/feed"
    entry = re.fullmatch(r"/api/v1/(?:feed|feedentry)/[a-zA-Z0-9_-]{1,128}", path)
    token = path == "/api/publicToken"
    if (
        parsed.scheme != "https"
        or parsed.hostname != _NAV_HOST
        or port not in (None, 443)
        or not (feed or entry or token)
        or (parsed.query and not (feed and parsed.query == "last=true"))
    ):
        raise JobNetworkPolicyError("NAV feed URL is not allowed")
    headers = dict(request.header_items())
    if any(key.lower() not in {"accept", "authorization"} for key in headers):
        raise JobNetworkPolicyError("NAV feed request header is not allowed")
    authorization = request.get_header("Authorization")
    if authorization and (
        token or not authorization.startswith("Bearer ")
        or any(ord(char) < 32 or ord(char) == 127 for char in authorization)
    ):
        raise JobNetworkPolicyError("NAV feed authorization is not allowed")
    try:
        address = job_readonly_reader._resolve_public(_NAV_HOST)
        connection = job_readonly_reader._connection(_NAV_HOST, address, timeout)
        try:
            target = path + (f"?{parsed.query}" if parsed.query else "")
            connection.request("GET", target, headers={"Host": _NAV_HOST, **headers})
            response = connection.getresponse()
            if response.status == 401:
                raise HTTPError("NAV feed", 401, "Unauthorized", {}, None)
            if response.status == 304:
                return _response(b"", 304)
            if response.status != 200:
                raise JobNetworkPolicyError(f"NAV feed returned HTTP {response.status}")
            body = response.read(_MAX_RESPONSE_BYTES + 1)
            if len(body) > _MAX_RESPONSE_BYTES:
                raise JobNetworkPolicyError("NAV feed response exceeds size limit")
            return _response(body, 200)
        finally:
            connection.close()
    except job_readonly_reader.JobPageReadError as error:
        raise JobNetworkPolicyError("NAV feed DNS resolution failed") from error
    except HTTPError:
        raise
    except (OSError, http.client.HTTPException) as error:
        raise JobNetworkPolicyError("NAV feed request failed") from error


class _PinnedSearchConnection(http.client.HTTPConnection):
    def __init__(self, address, timeout):
        super().__init__(address, port=8080, timeout=timeout)
        self._address = address

    def connect(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.settimeout(self.timeout)
            sock.connect((self._address, 8080))
            self.sock = sock
        finally:
            if self.sock is None:
                sock.close()


def _searx_connection(host, timeout):
    if host in {"localhost", "127.0.0.1"}:
        return _PinnedSearchConnection("127.0.0.1", timeout)
    try:
        answers = socket.getaddrinfo(host, 8080, family=socket.AF_INET, type=socket.SOCK_STREAM)
        addresses = {answer[4][0] for answer in answers}
        if not addresses or any(
            not any(ipaddress.ip_address(address) in network for network in _PRIVATE_NETWORKS)
            for address in addresses
        ):
            raise JobNetworkPolicyError("SearXNG service address is not allowed")
    except (OSError, ValueError) as error:
        raise JobNetworkPolicyError("SearXNG service resolution failed") from error
    return _PinnedSearchConnection(sorted(addresses)[0], timeout)


def open_job_search(url, timeout=15.0):
    if not isinstance(url, str):
        raise JobNetworkPolicyError("SearXNG search permits GET URLs only")
    parsed, port = _url_parts(url)
    try:
        pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
    except ValueError as error:
        raise JobNetworkPolicyError("SearXNG search query is invalid") from error
    params = dict(pairs)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"searxng", "localhost", "127.0.0.1"}
        or port != 8080
        or parsed.path != "/search"
        or len(params) != len(pairs)
        or set(params) not in ({"q", "format"}, {"q", "format", "time_range"})
        or params.get("format") != "json"
        or not params.get("q")
        or len(params["q"]) > 512
        or any(not char.isprintable() for char in params["q"])
        or ("time_range" in params and params["time_range"] not in {"day", "month", "year"})
    ):
        raise JobNetworkPolicyError("SearXNG search URL is not allowed")
    try:
        connection = _searx_connection(parsed.hostname, timeout)
        try:
            connection.request(
                "GET",
                f"/search?{parsed.query}",
                headers={"Host": f"{parsed.hostname}:8080", "Accept": "application/json"},
            )
            response = connection.getresponse()
            if response.status != 200:
                raise JobNetworkPolicyError(f"SearXNG returned HTTP {response.status}")
            body = response.read(_MAX_RESPONSE_BYTES + 1)
            if len(body) > _MAX_RESPONSE_BYTES:
                raise JobNetworkPolicyError("SearXNG response exceeds size limit")
            return _response(body, 200)
        finally:
            connection.close()
    except (OSError, http.client.HTTPException) as error:
        raise JobNetworkPolicyError("SearXNG search failed") from error


def create_job_search_service(max_results=5):
    from src.web_search import SearXNGWebSearchProvider, WebSearchService

    return WebSearchService(
        max_results=max_results,
        provider=SearXNGWebSearchProvider(opener=open_job_search),
    )
