from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.tools import EGO_READ_PAGE_TOOL_NAME, create_default_tool_registry
import src.tools.ego_browser_tool as module


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_default_registry_executes_ego_read(monkeypatch):
    class FakeService:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def read_page(self, url, *, full_page, task_name):
            assert url == "https://example.com"
            assert full_page is False
            assert task_name == "Registry test"
            return SimpleNamespace(
                task_space_id=12,
                page="p1",
                title="Example Domain",
                url="https://example.com/",
                snapshot="root",
            )

    monkeypatch.setattr(module, "EgoBrowserService", FakeService)
    registry = create_default_tool_registry()
    result = await registry.execute(
        EGO_READ_PAGE_TOOL_NAME,
        {
            "url": "https://example.com",
            "full_page": False,
            "task_name": "Registry test",
        },
    )
    assert result["task_space_id"] == 12
    assert result["snapshot"] == "root"


def test_default_registry_contains_only_read_only_ego_tool():
    registry = create_default_tool_registry()
    assert registry.names() == (EGO_READ_PAGE_TOOL_NAME,)
    assert registry.get(EGO_READ_PAGE_TOOL_NAME).read_only is True
