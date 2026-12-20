import socket
import sqlite3

import pytest


def test_previous_external_tcp_attempt_is_blocked():
    assert getattr(socket.socket, "_jobagent_network_guard", False), "Run with -p jobagent_network_guard"
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(PermissionError, match="network guard"):
            sock.connect(("93.184.216.34", 61582))
    finally:
        sock.close()


def test_database_guard_blocks_non_test_path(tmp_path):
    with pytest.raises(PermissionError, match="database guard"):
        sqlite3.connect(tmp_path.parent.parent.parent / "not-a-test-database.db")
    with sqlite3.connect(tmp_path / "synthetic.db") as connection:
        assert connection.execute("SELECT 1").fetchone() == (1,)
