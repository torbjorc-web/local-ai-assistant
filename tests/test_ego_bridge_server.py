import pytest


def test_ego_bridge_health_reports_ready_state(
    monkeypatch,
):
    from fastapi.testclient import TestClient

    from src.ego_bridge_server import app

    monkeypatch.setenv(
        "EGO_BRIDGE_API_KEY",
        "test-api-key",
    )

    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "ego_browser_found": True,
        "api_key_configured": True,
    }


def test_ego_bridge_health_reports_missing_api_key(
    monkeypatch,
):
    from fastapi.testclient import TestClient

    import src.ego_bridge_server as module

    monkeypatch.delenv(
        "EGO_BRIDGE_API_KEY",
        raising=False,
    )

    client = TestClient(module.app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["api_key_configured"] is False


def test_ego_bridge_health_reports_browser_not_found(
    monkeypatch,
):
    from fastapi.testclient import TestClient

    import src.ego_bridge_server as module

    monkeypatch.setenv(
        "EGO_BRIDGE_API_KEY",
        "test-api-key",
    )

    monkeypatch.setattr(
        module,
        "ego_browser_is_available",
        lambda: False,
        raising=False,
    )

    client = TestClient(module.app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "ego_browser_found": False,
        "api_key_configured": True,
    }


def test_ego_bridge_read_rejects_missing_api_key(
    monkeypatch,
):
    from fastapi.testclient import TestClient

    import src.ego_bridge_server as module

    monkeypatch.setenv(
        "EGO_BRIDGE_API_KEY",
        "test-api-key",
    )

    client = TestClient(module.app)

    response = client.post(
        "/v1/read",
        json={
            "url": "https://example.com",
            "full_page": False,
            "task_name": "Test read",
        },
    )

    assert response.status_code == 401


def test_ego_bridge_read_rejects_invalid_api_key(
    monkeypatch,
):
    from fastapi.testclient import TestClient

    import src.ego_bridge_server as module

    monkeypatch.setenv(
        "EGO_BRIDGE_API_KEY",
        "correct-test-api-key",
    )

    client = TestClient(module.app)

    response = client.post(
        "/v1/read",
        headers={
            "X-API-Key": "wrong-test-api-key",
        },
        json={
            "url": "https://example.com",
            "full_page": False,
            "task_name": "Test read",
        },
    )

    assert response.status_code == 401
    assert response.json() == {
        "detail": "Invalid API key.",
    }


def test_ego_bridge_read_returns_browser_result(
    monkeypatch,
):
    from fastapi.testclient import TestClient

    import src.ego_bridge_server as module

    monkeypatch.setenv(
        "EGO_BRIDGE_API_KEY",
        "test-api-key",
    )

    observed = {}

    class FakeBrowserReader:
        async def read(
            self,
            *,
            url,
            full_page,
            task_name,
        ):
            observed["url"] = url
            observed["full_page"] = full_page
            observed["task_name"] = task_name

            return {
                "task_space_id": 42,
                "page": "page-1",
                "title": "Example page",
                "url": url,
                "snapshot": "Example page content",
            }

    monkeypatch.setattr(
        module,
        "browser_reader",
        FakeBrowserReader(),
    )

    client = TestClient(module.app)

    response = client.post(
        "/v1/read",
        headers={
            "X-API-Key": "test-api-key",
        },
        json={
            "url": "https://example.com",
            "full_page": False,
            "task_name": "Daily JobAgent read",
        },
    )

    assert response.status_code == 200

    assert observed == {
        "url": "https://example.com",
        "full_page": False,
        "task_name": "Daily JobAgent read",
    }

    assert response.json() == {
        "task_space_id": 42,
        "page": "page-1",
        "title": "Example page",
        "url": "https://example.com",
        "snapshot": "Example page content",
    }


def test_ego_bridge_read_rejects_non_http_url(
    monkeypatch,
):
    from fastapi.testclient import TestClient

    import src.ego_bridge_server as module

    monkeypatch.setenv(
        "EGO_BRIDGE_API_KEY",
        "test-api-key",
    )

    called = []

    class FakeBrowserReader:
        async def read(self, **kwargs):
            called.append(kwargs)
            return {}

    monkeypatch.setattr(
        module,
        "browser_reader",
        FakeBrowserReader(),
    )

    client = TestClient(module.app)

    response = client.post(
        "/v1/read",
        headers={
            "X-API-Key": "test-api-key",
        },
        json={
            "url": "file:///C:/Users/example/secret.txt",
            "full_page": False,
            "task_name": "Invalid read",
        },
    )

    assert response.status_code == 422
    assert called == []


def test_ego_bridge_read_rejects_empty_task_name(
    monkeypatch,
):
    from fastapi.testclient import TestClient

    import src.ego_bridge_server as module

    monkeypatch.setenv(
        "EGO_BRIDGE_API_KEY",
        "test-api-key",
    )

    called = []

    class FakeBrowserReader:
        async def read(self, **kwargs):
            called.append(kwargs)
            return {}

    monkeypatch.setattr(
        module,
        "browser_reader",
        FakeBrowserReader(),
    )

    client = TestClient(module.app)

    response = client.post(
        "/v1/read",
        headers={
            "X-API-Key": "test-api-key",
        },
        json={
            "url": "https://example.com",
            "full_page": False,
            "task_name": "   ",
        },
    )

    assert response.status_code == 422
    assert called == []


def test_ego_bridge_read_uses_configured_browser_reader(
    monkeypatch,
):
    from fastapi.testclient import TestClient

    import src.ego_bridge_server as module

    monkeypatch.setenv(
        "EGO_BRIDGE_API_KEY",
        "test-api-key",
    )

    observed = {}

    class FakeBrowserReader:
        async def read(
            self,
            *,
            url,
            full_page,
            task_name,
        ):
            observed["url"] = url
            observed["full_page"] = full_page
            observed["task_name"] = task_name

            return {
                "task_space_id": 7,
                "page": "page-7",
                "title": "Systemforvalter",
                "url": url,
                "snapshot": "Job advertisement content",
            }

    monkeypatch.setattr(
        module,
        "browser_reader",
        FakeBrowserReader(),
        raising=False,
    )

    client = TestClient(module.app)

    response = client.post(
        "/v1/read",
        headers={
            "X-API-Key": "test-api-key",
        },
        json={
            "url": "https://example.com/jobs/123",
            "full_page": False,
            "task_name": "Daily JobAgent read",
        },
    )

    assert response.status_code == 200

    assert observed == {
        "url": "https://example.com/jobs/123",
        "full_page": False,
        "task_name": "Daily JobAgent read",
    }

    assert response.json() == {
        "task_space_id": 7,
        "page": "page-7",
        "title": "Systemforvalter",
        "url": "https://example.com/jobs/123",
        "snapshot": "Job advertisement content",
    }


@pytest.mark.anyio
async def test_ego_bridge_startup_creates_browser_reader(
    monkeypatch,
):
    import src.ego_bridge_server as module

    created_reader = object()
    calls = []

    async def fake_create_windows_browser_reader():
        calls.append("create")
        return created_reader

    monkeypatch.setattr(
        module,
        "create_windows_browser_reader",
        fake_create_windows_browser_reader,
        raising=False,
    )

    module.browser_reader = None

    await module.startup_browser_reader()

    assert calls == ["create"]
    assert module.browser_reader is created_reader


@pytest.mark.anyio
async def test_ego_bridge_shutdown_closes_browser_reader():
    import src.ego_bridge_server as module

    observed = {
        "closed": 0,
    }

    class FakeBrowserReader:
        async def close(self):
            observed["closed"] += 1

    reader = FakeBrowserReader()
    module.browser_reader = reader

    await module.shutdown_browser_reader()

    assert observed["closed"] == 1
    assert module.browser_reader is None


def test_ego_bridge_fastapi_lifecycle_starts_and_stops_browser_reader(
    monkeypatch,
):
    from fastapi.testclient import TestClient

    import src.ego_bridge_server as module

    observed = {
        "startup": 0,
        "shutdown": 0,
    }

    async def fake_startup_browser_reader():
        observed["startup"] += 1

    async def fake_shutdown_browser_reader():
        observed["shutdown"] += 1

    monkeypatch.setattr(
        module,
        "startup_browser_reader",
        fake_startup_browser_reader,
    )

    monkeypatch.setattr(
        module,
        "shutdown_browser_reader",
        fake_shutdown_browser_reader,
    )

    with TestClient(module.app) as client:
        response = client.get("/health")

        assert response.status_code == 200
        assert observed["startup"] == 1
        assert observed["shutdown"] == 0

    assert observed["startup"] == 1
    assert observed["shutdown"] == 1


@pytest.mark.anyio
async def test_ego_bridge_lifespan_awaits_browser_lifecycle(
    monkeypatch,
):
    import src.ego_bridge_server as module

    observed = []

    async def fake_startup_browser_reader():
        observed.append("startup")

    async def fake_shutdown_browser_reader():
        observed.append("shutdown")

    monkeypatch.setattr(
        module,
        "startup_browser_reader",
        fake_startup_browser_reader,
    )
    monkeypatch.setattr(
        module,
        "shutdown_browser_reader",
        fake_shutdown_browser_reader,
    )

    async with module.lifespan(module.app):
        assert observed == ["startup"]

    assert observed == [
        "startup",
        "shutdown",
    ]


@pytest.mark.anyio
async def test_ego_bridge_read_awaits_async_browser_reader(
    monkeypatch,
):
    import src.ego_bridge_server as module

    monkeypatch.setenv(
        "EGO_BRIDGE_API_KEY",
        "test-api-key",
    )

    observed = {}

    class FakeBrowserReader:
        async def read(
            self,
            *,
            url,
            full_page,
            task_name,
        ):
            observed["url"] = url
            observed["full_page"] = full_page
            observed["task_name"] = task_name

            return {
                "task_space_id": 1,
                "page": "page-1",
                "title": "Example Domain",
                "url": url,
                "snapshot": "<html>Example</html>",
            }

    monkeypatch.setattr(
        module,
        "browser_reader",
        FakeBrowserReader(),
    )

    request = module.ReadPageRequest(
        url="https://example.com",
        full_page=False,
        task_name="Async smoke test",
    )

    result = await module.read_page_endpoint(
        request,
        x_api_key="test-api-key",
    )

    assert observed == {
        "url": "https://example.com",
        "full_page": False,
        "task_name": "Async smoke test",
    }

    assert result["title"] == "Example Domain"
    assert result["task_space_id"] == 1
