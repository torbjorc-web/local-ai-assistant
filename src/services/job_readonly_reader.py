import asyncio
import http.client
import ipaddress
import logging
import re
import socket
import ssl
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urljoin, urlsplit

from src.services.ego_browser import (
    EgoBrowserHealth,
    EgoBrowserReadResult,
    EgoBrowserResponseError,
)


_LOG = logging.getLogger(__name__)
_MAX_BYTES = 2 * 1024 * 1024
_MAX_REDIRECTS = 4
_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"


class JobPageReadError(EgoBrowserResponseError):
    """A job page could not be read under the read-only policy."""


@dataclass(frozen=True)
class _Page:
    url: str
    body: str


def _reject(reason: str) -> None:
    _LOG.warning("Job page request blocked: %s", reason)
    raise JobPageReadError(f"Job page request blocked: {reason}")


def _validate_url(url: str, method: str):
    if method not in {"GET", "HEAD"}:
        _reject("method is not allowed")
    if not isinstance(url, str) or any(ord(char) <= 32 or ord(char) == 127 for char in url):
        _reject("invalid URL")
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        _reject("invalid URL")
    if (
        parsed.scheme != "https"
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
        or parsed.fragment
        or "%" in parsed.path
        or "\\" in parsed.path
    ):
        _reject("URL authority or path is not allowed")
    path = parsed.path
    if hostname in {"www.finn.no", "finn.no"}:
        if re.fullmatch(r"/job/ad/[0-9]+/?", path):
            allowed = not parsed.query
        elif path == "/job/search":
            try:
                pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
            except ValueError:
                _reject("search query is not allowed")
            allowed = (
                len(pairs) == 1
                and pairs[0][0] == "q"
                and 0 < len(pairs[0][1]) <= 160
                and all(char.isprintable() for char in pairs[0][1])
            )
        else:
            allowed = False
    elif hostname == "arbeidsplassen.nav.no":
        allowed = bool(re.fullmatch(rf"/stillinger/stilling/{_UUID}/?", path)) and not parsed.query
    else:
        allowed = False
    if not allowed:
        _reject("host, path or query is not allowed")
    return parsed


def _resolve_public(hostname: str) -> str:
    try:
        results = socket.getaddrinfo(hostname, 443, family=socket.AF_INET, type=socket.SOCK_STREAM)
        addresses = {result[4][0] for result in results}
        if not addresses:
            _reject("host has no addresses")
        for address in addresses:
            ip = ipaddress.ip_address(address)
            if ip.version != 4 or not ip.is_global or ip.is_multicast:
                _reject("host has a non-public address")
    except (OSError, ValueError) as error:
        raise JobPageReadError("Job page DNS resolution failed") from error
    return sorted(addresses)[0]


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, hostname: str, address: str, timeout: float):
        super().__init__(hostname, timeout=timeout, context=ssl.create_default_context())
        self._address = address

    def connect(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.settimeout(self.timeout)
            sock.connect((self._address, 443))
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        finally:
            if self.sock is None:
                sock.close()


def _connection(hostname: str, address: str, timeout: float):
    return _PinnedHTTPSConnection(hostname, address, timeout)


def fetch_job_page(
    url: str, *, method: str = "GET", timeout: float = 15.0, allow_redirects: bool = True
) -> _Page:
    current = url
    max_redirects = _MAX_REDIRECTS if allow_redirects else 0
    for redirects in range(max_redirects + 1):
        parsed = _validate_url(current, method)
        address = _resolve_public(parsed.hostname)
        connection = _connection(parsed.hostname, address, timeout)
        try:
            target = parsed.path + (f"?{parsed.query}" if parsed.query else "")
            connection.request(
                method,
                target,
                headers={"Host": parsed.hostname, "Accept": "text/html", "Accept-Encoding": "identity"},
            )
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location")
                if not location or redirects == max_redirects:
                    _reject("redirect is invalid or exceeds limit")
                current = urljoin(current, location)
                continue
            if response.status != 200:
                raise JobPageReadError(f"Job page returned HTTP {response.status}")
            if method == "HEAD":
                return _Page(current, "")
            if response.headers.get_content_type() not in {"text/html", "application/xhtml+xml"}:
                raise JobPageReadError("Job page is not HTML")
            content = response.read(_MAX_BYTES + 1)
            if len(content) > _MAX_BYTES:
                raise JobPageReadError("Job page exceeds size limit")
            charset = response.headers.get_content_charset() or "utf-8"
            try:
                body = content.decode(charset)
            except (LookupError, UnicodeError) as error:
                raise JobPageReadError("Job page has invalid text encoding") from error
            return _Page(current, body)
        except (OSError, http.client.HTTPException) as error:
            raise JobPageReadError("Job page network request failed") from error
        finally:
            connection.close()
    raise JobPageReadError("Job page redirect limit exceeded")


class _TitleParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_title = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.parts.append(data)


class ReadOnlyJobPageReader:
    async def health(self) -> EgoBrowserHealth:
        return EgoBrowserHealth(status="ok", ego_browser_found=True, api_key_configured=False)

    async def read_page(
        self,
        url: str,
        *,
        full_page: bool = False,
        task_name: str = "Local AI read-only task",
    ) -> EgoBrowserReadResult:
        if not task_name.strip():
            raise ValueError("task_name must not be empty")
        page = await asyncio.to_thread(fetch_job_page, url)
        parser = _TitleParser()
        parser.feed(page.body)
        return EgoBrowserReadResult(
            task_space_id=0,
            page="static-html",
            title="".join(parser.parts).strip(),
            url=page.url,
            snapshot=page.body,
        )
