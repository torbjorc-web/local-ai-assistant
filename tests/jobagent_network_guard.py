"""Pytest plugin restricting test sockets to locally bound ephemeral ports."""

import ipaddress
import socket
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname


_socket = socket.socket
_getaddrinfo = socket.getaddrinfo
_sqlite_connect = sqlite3.connect
_ports = set()


def _permitted(address):
    if not isinstance(address, tuple) or len(address) < 2:
        return False
    try:
        return ipaddress.ip_address(address[0]).is_loopback and address[1] in _ports
    except ValueError:
        return False


class GuardedSocket(_socket):
    _jobagent_network_guard = True

    def bind(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6):
            try:
                allowed = ipaddress.ip_address(address[0]).is_loopback and address[1] == 0
            except (TypeError, ValueError):
                allowed = False
            if not allowed:
                raise PermissionError("Test network guard: only ephemeral loopback listeners are allowed")
        result = super().bind(address)
        if self.family in (socket.AF_INET, socket.AF_INET6):
            _ports.add(self.getsockname()[1])
        return result

    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _permitted(address):
            raise PermissionError("Test network guard: external or unowned connection blocked")
        return super().connect(address)

    def connect_ex(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _permitted(address):
            raise PermissionError("Test network guard: external or unowned connection blocked")
        return super().connect_ex(address)

    def sendto(self, data, *args):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _permitted(args[-1]):
            raise PermissionError("Test network guard: external datagram blocked")
        return super().sendto(data, *args)


def guarded_getaddrinfo(host, *args, **kwargs):
    if host not in ("localhost", "127.0.0.1", "::1"):
        raise PermissionError("Test network guard: external DNS blocked")
    return _getaddrinfo(host, *args, **kwargs)


def pytest_configure(config):
    basetemp = config.getoption("basetemp")
    if not basetemp:
        raise RuntimeError("Test network guard requires an explicit isolated --basetemp")
    root = Path(basetemp).resolve()

    def guarded_sqlite_connect(database, *args, **kwargs):
        name = str(database)
        if name != ":memory:":
            if name.startswith("file:"):
                parsed = urlsplit(name)
                if parsed.netloc:
                    raise PermissionError("Test database guard: remote URI blocked")
                name = url2pathname(parsed.path)
            try:
                Path(name).resolve().relative_to(root)
            except ValueError as error:
                raise PermissionError("Test database guard: path outside test directory") from error
        return _sqlite_connect(database, *args, **kwargs)

    socket.socket = GuardedSocket
    socket.getaddrinfo = guarded_getaddrinfo
    sqlite3.connect = guarded_sqlite_connect
