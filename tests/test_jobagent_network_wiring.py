from urllib.request import urlopen

import pytest

from src.job_agent import create_job_agent_runtime
from src.services.ego_browser import EgoBrowserService
from src.services.job_network import open_job_search, open_nav_request
from src.services.job_readonly_reader import ReadOnlyJobPageReader
from src.tools import create_default_tool_registry, create_job_agent_tool_registry
from src.tools.ego_browser_tool import ego_read_page


@pytest.fixture(autouse=True)
def synthetic_bridge_config(monkeypatch):
    monkeypatch.setenv("EGO_BRIDGE_URL", "http://127.0.0.1:8765")
    monkeypatch.setenv("EGO_BRIDGE_API_KEY", "synthetic-bridge-key")


@pytest.mark.parametrize("value", [None, "false", "0", "", "unexpected", "true", " TRUE "])
def test_feature_flag_selects_runtime_and_registry(monkeypatch, tmp_path, value):
    if value is None:
        monkeypatch.delenv("JOBAGENT_READONLY_NETWORK_ENABLED", raising=False)
    else:
        monkeypatch.setenv("JOBAGENT_READONLY_NETWORK_ENABLED", value)
    monkeypatch.setenv("ARBEIDSPLASSEN_FEED_TOKEN", "synthetic-token")
    enabled = value is not None and value.strip().lower() == "true"

    runtime = create_job_agent_runtime(db_path="unused")
    assert isinstance(
        runtime.page_reader, ReadOnlyJobPageReader if enabled else EgoBrowserService
    )
    assert runtime.arbeidsplassen_provider.opener is (open_nav_request if enabled else urlopen)
    assert runtime.arbeidsplassen_provider.token == ("" if enabled else "synthetic-token")
    assert runtime.search_service.provider.opener is (open_job_search if enabled else urlopen)

    general = create_default_tool_registry()
    job = create_job_agent_tool_registry(db_path=tmp_path / "jobs.db")
    assert general.get("ego_read_page").handler is ego_read_page
    assert (job.get("ego_read_page").handler is not ego_read_page) == enabled


def test_feature_flag_warns_on_unknown_value(monkeypatch, caplog):
    from src.services.job_network import readonly_network_enabled

    monkeypatch.setenv("JOBAGENT_READONLY_NETWORK_ENABLED", "unexpected")
    assert readonly_network_enabled() is False
    assert "Invalid JOBAGENT_READONLY_NETWORK_ENABLED" in caplog.text
    assert "unexpected" not in caplog.text


@pytest.mark.anyio
@pytest.mark.parametrize("value", ["false", "true"])
async def test_feature_flag_applies_to_individual_tool_factories(monkeypatch, value):
    import src.job_agent as job_agent
    from src.tools.job_agent_tool import (
        create_job_find_advertisement_tool,
        create_job_verify_advertisement_tool,
    )

    monkeypatch.setenv("JOBAGENT_READONLY_NETWORK_ENABLED", value)
    expected = "restricted" if value == "true" else "legacy"
    observed = {}

    def fake_find_job_advertisement(*, position, company, search_service):
        observed["opener"] = search_service.provider.opener
        return {}

    async def legacy_read(self, url):
        raise RuntimeError("legacy")

    async def restricted_read(self, url):
        raise RuntimeError("restricted")

    monkeypatch.setattr(job_agent, "find_job_advertisement", fake_find_job_advertisement)
    monkeypatch.setattr(EgoBrowserService, "read_page", legacy_read)
    monkeypatch.setattr(ReadOnlyJobPageReader, "read_page", restricted_read)
    await create_job_find_advertisement_tool(None).handler(position="Test", company="Test")
    assert observed["opener"] is (open_job_search if value == "true" else urlopen)
    with pytest.raises(RuntimeError, match=expected):
        await create_job_verify_advertisement_tool().handler(url="https://example.test")


@pytest.mark.anyio
@pytest.mark.parametrize("value", ["false", "true"])
async def test_feature_flag_applies_to_registry_search_tools(monkeypatch, tmp_path, value):
    import src.job_agent as job_agent
    from src.web_search import WebSearchService

    monkeypatch.setenv("JOBAGENT_READONLY_NETWORK_ENABLED", value)
    observed = {}

    def fake_find(*, position, company, search_service):
        observed["find"] = search_service.provider.opener
        return {}

    def fake_search(self, query, time_range=None):
        observed["web"] = self.provider.opener
        return []

    monkeypatch.setattr(job_agent, "find_job_advertisement", fake_find)
    monkeypatch.setattr(WebSearchService, "search", fake_search)
    registry = create_job_agent_tool_registry(db_path=tmp_path / "jobs.db")
    await registry.execute("job_find_advertisement", {"position": "Test", "company": "Test"})
    await registry.execute("web_search", {"query": "Test"})
    expected = open_job_search if value == "true" else urlopen
    assert observed == {"find": expected, "web": expected}


@pytest.mark.anyio
@pytest.mark.parametrize("value", [None, "true"])
async def test_feature_flag_applies_to_scheduled_startup(monkeypatch, value):
    import src.job_agent_startup_runner as runner

    if value is None:
        monkeypatch.delenv("JOBAGENT_READONLY_NETWORK_ENABLED", raising=False)
    else:
        monkeypatch.setenv("JOBAGENT_READONLY_NETWORK_ENABLED", value)
    monkeypatch.setenv("JOB_AGENT_DB_PATH", "unused")
    monkeypatch.setattr(runner, "create_commute_provider", lambda: None)
    observed = {}

    class FakeRunner:
        def __init__(self, *, runtime, dry_run):
            observed["runtime"] = runtime

        async def run(self):
            return {}

    monkeypatch.setattr(runner, "DailyJobStartupRunner", FakeRunner)
    await runner.main()
    assert isinstance(
        observed["runtime"].page_reader,
        ReadOnlyJobPageReader if value == "true" else EgoBrowserService,
    )
    assert observed["runtime"].search_service.provider.opener is (
        open_job_search if value == "true" else urlopen
    )
    assert observed["runtime"].arbeidsplassen_provider.opener is (
        open_nav_request if value == "true" else urlopen
    )


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_jobagent_nav_and_search_use_restricted_transport(monkeypatch):
    monkeypatch.setenv("JOBAGENT_READONLY_NETWORK_ENABLED", "true")
    runtime = create_job_agent_runtime(db_path="unused")
    assert runtime.arbeidsplassen_provider.opener is not urlopen
    assert runtime.search_service.provider.opener is not urlopen


def test_jobagent_bridge_is_distinct_from_general_bridge(monkeypatch, tmp_path):
    monkeypatch.setenv("JOBAGENT_READONLY_NETWORK_ENABLED", "true")
    general = create_default_tool_registry()
    job = create_job_agent_tool_registry(db_path=tmp_path / "jobs.db")
    assert general.get("ego_read_page").handler is ego_read_page
    assert job.get("ego_read_page").handler is not ego_read_page
