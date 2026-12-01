import httpx
import pytest

from src.services.ego_browser import (
    EgoBrowserConfigurationError,
    EgoBrowserResponseError,
    EgoBrowserService,
)


@pytest.mark.anyio
async def test_health():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "status": "ok",
            "ego_browser_found": True,
            "api_key_configured": True,
        })

    client = httpx.AsyncClient(
        base_url="http://ego.test",
        transport=httpx.MockTransport(handler),
    )
    service = EgoBrowserService(base_url="http://ego.test", api_key="secret", client=client)
    result = await service.health()
    assert result.status == "ok"
    assert result.ego_browser_found is True
    await client.aclose()


@pytest.mark.anyio
async def test_read_page_sends_api_key_and_payload():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-API-Key"] == "secret"
        assert b"https://example.com" in request.content
        return httpx.Response(200, json={
            "task_space_id": 9,
            "page": "p1",
            "title": "Example Domain",
            "url": "https://example.com/",
            "snapshot": "root",
        })

    client = httpx.AsyncClient(
        base_url="http://ego.test",
        headers={"X-API-Key": "secret"},
        transport=httpx.MockTransport(handler),
    )
    service = EgoBrowserService(base_url="http://ego.test", api_key="secret", client=client)
    result = await service.read_page("https://example.com")
    assert result.task_space_id == 9
    assert result.snapshot == "root"
    await client.aclose()


def test_missing_configuration():
    with pytest.raises(EgoBrowserConfigurationError):
        EgoBrowserService(base_url="", api_key="")


@pytest.mark.anyio
async def test_http_error_is_wrapped():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "Invalid API key."}, request=request)

    client = httpx.AsyncClient(
        base_url="http://ego.test",
        transport=httpx.MockTransport(handler),
    )
    service = EgoBrowserService(base_url="http://ego.test", api_key="bad", client=client)
    with pytest.raises(EgoBrowserResponseError, match="Invalid API key"):
        await service.read_page("https://example.com")
    await client.aclose()

@pytest.fixture
def anyio_backend():
    return "asyncio"
