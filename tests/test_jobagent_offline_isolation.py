import errno
import json
import os
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener, urlopen

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "compose.jobagent-offline.yml"
SETTINGS = ROOT / "tests" / "fixtures" / "jobagent-offline-searxng.yml"
IN_CONTAINER = os.environ.get("JOBAGENT_OFFLINE_TEST_CONTAINER") == "1"


@pytest.fixture
def offline_namespace():
    assert Path("/.dockerenv").is_file()
    assert {path.name for path in Path("/sys/class/net").iterdir()} == {"lo"}
    assert len(Path("/proc/net/route").read_text().splitlines()) == 1
    assert not getattr(socket.socket, "_jobagent_network_guard", False)


def test_offline_compose_restricts_network_and_mounts():
    config = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    assert config["name"] == "jobagent-offline-safety-92e89b1d"
    assert set(config["services"]) == {"searxng", "tests"}
    searxng, tests = (config["services"][name] for name in ("searxng", "tests"))
    assert searxng["network_mode"] == "none"
    assert tests["network_mode"] == "service:searxng"
    assert searxng["image"] == "docker.io/searxng/searxng@sha256:7f87734ff460b341f1a7aad879e2cb026355772e1f89d75ae4c2960c0988018a"
    assert tests["image"] == "sha256:9db75f9d57ebcbea258fa389bfa52f59e51c00d060ee97c965b393bb6512313d"
    for service in (searxng, tests):
        assert service["read_only"] is True
        assert service["cap_drop"] == ["ALL"]
        assert "no-new-privileges:true" in service["security_opt"]
        assert service.get("privileged", False) is False
        assert not service.get("ports")
        assert not service.get("env_file")
        assert not service.get("cap_add")
        assert not service.get("devices")
        assert not service.get("volumes_from")
        assert all(mount.get("read_only") for mount in service.get("volumes", []))
    assert {(mount["source"], mount["target"]) for mount in searxng["volumes"]} == {
        ("./tests/fixtures/jobagent-offline-searxng.yml", "/test/settings.yml"),
        ("./tests/fixtures/jobagent_offline_test.py", "/usr/local/searxng/searx/engines/jobagent_offline_test.py"),
    }
    assert {(mount["source"], mount["target"]) for mount in tests["volumes"]} == {
        ("./src", "/app/src"),
        ("./tests", "/app/tests"),
        ("./compose.jobagent-offline.yml", "/app/compose.jobagent-offline.yml"),
        ("./tests/fixtures/jobagent-offline-profile.toml", "/app/data/job_search.toml"),
    }
    assert tests["environment"]["JOB_AGENT_COMMUTE_ENABLED"] == "false"
    assert tests["environment"]["JOB_AGENT_ENABLED"] == "false"
    assert tests["environment"]["JOB_AGENT_RUNNER_ENABLED"] == "false"
    assert tests["environment"]["JOB_REPORT_EMAIL_ENABLED"] == "false"


def test_offline_searxng_uses_only_synthetic_engine():
    settings = yaml.safe_load(SETTINGS.read_text(encoding="utf-8"))
    assert settings["use_default_settings"]["engines"]["keep_only"] == []
    assert len(settings["engines"]) == 1
    assert settings["engines"][0]["engine"] == "jobagent_offline_test"
    assert settings["engines"][0]["disabled"] is False


def test_disabled_entur_has_unknown_commute_and_no_provider(monkeypatch):
    from src.job_agent_startup_runner import create_commute_provider
    from src.services import commute
    from src.services.job_filters import geography_decision

    def forbidden(*args, **kwargs):
        pytest.fail("disabled Entur must not construct a provider or call transport")

    monkeypatch.setattr(commute, "commute_provider_from_env", forbidden)
    provider = create_commute_provider({
        "JOB_AGENT_COMMUTE_ENABLED": "false",
        "ENTUR_CLIENT_NAME": "test-jobagent",
        "JOB_AGENT_HOME_STOP_ID": "NSR:StopPlace:1",
    })
    assert provider is None
    _, decision = geography_decision({"location": "Oslo"}, 65)
    assert decision["status"] == "unknown"


@pytest.mark.skipif(not IN_CONTAINER, reason="requires the inspected offline test container")
def test_real_container_network_has_no_external_interfaces(offline_namespace):
    for address in (("192.0.2.1", 443), ("10.77.0.99", 25), ("10.77.0.99", 5432)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(2)
            assert sock.connect_ex(address) == errno.ENETUNREACH
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(2)
        assert sock.connect_ex(("127.0.0.1", 25)) == errno.ECONNREFUSED


@pytest.mark.skipif(not IN_CONTAINER, reason="requires the inspected offline test container")
def test_redirect_cannot_escape_the_offline_namespace(offline_namespace):
    received = []

    class RedirectHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(self.path)
            self.send_response(302)
            self.send_header("Location", "http://192.0.2.1:8081/redirect-bypass")
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        opener = build_opener(ProxyHandler({}))
        with pytest.raises(URLError) as error:
            opener.open(f"http://127.0.0.1:{server.server_port}/start", timeout=2)
        assert error.value.reason.errno == errno.ENETUNREACH
        assert received == ["/start"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.skipif(not IN_CONTAINER, reason="requires the inspected offline test container")
def test_real_container_has_no_production_database_or_credentials(offline_namespace):
    assert not Path("/job-agent/jobs.db").exists()
    with pytest.raises(FileNotFoundError):
        os.open("/job-agent/jobs.db", os.O_RDONLY)
    assert os.environ["JOB_AGENT_DB_PATH"] == "/tmp/synthetic-jobs.db"
    assert os.environ["JOB_AGENT_COMMUTE_ENABLED"] == "false"
    for name in ("ARBEIDSPLASSEN_FEED_TOKEN", "JOB_REPORT_SMTP_PASSWORD", "EGO_BRIDGE_API_KEY"):
        assert name not in os.environ


@pytest.mark.skipif(not IN_CONTAINER, reason="requires the inspected offline test container")
def test_real_searxng_serves_synthetic_results(offline_namespace):
    from src.services.job_network import create_job_search_service

    with urlopen("http://127.0.0.1:8080/config", timeout=2) as response:
        config = json.load(response)
    assert [engine["name"] for engine in config["engines"]] == ["synthetic jobs"]
    results = create_job_search_service().search("synthetic job")
    assert [(result.title, result.url) for result in results] == [
        ("Synthetic Job", "https://www.finn.no/job/ad/1234")
    ]
