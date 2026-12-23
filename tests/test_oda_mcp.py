import pytest


@pytest.fixture(autouse=True)
def enable_oda_for_mcp_tests(monkeypatch):
    monkeypatch.setenv("ODA_ENABLED", "true")


@pytest.mark.anyio
async def test_oda_mcp_client_lists_tools_from_injected_client():
    from src.oda_mcp import OdaMcpClient

    class FakeTool:
        def __init__(self, name):
            self.name = name

    class FakeListToolsResult:
        def __init__(self):
            self.tools = [
                FakeTool("product_search"),
                FakeTool("get_cart"),
                FakeTool("likely_to_buy"),
            ]

    class FakeMcpClient:
        async def list_tools(self):
            return FakeListToolsResult()

    client = OdaMcpClient(
        client=FakeMcpClient(),
    )

    result = await client.list_tools()

    assert result == [
        "product_search",
        "get_cart",
        "likely_to_buy",
    ]


@pytest.mark.anyio
async def test_oda_mcp_client_lists_tool_definitions_with_input_schema():
    from src.oda_mcp import OdaMcpClient

    class FakeTool:
        def __init__(
            self,
            *,
            name,
            description,
            input_schema,
        ):
            self.name = name
            self.description = description
            self.input_schema = input_schema

    class FakeListToolsResult:
        def __init__(self):
            self.tools = [
                FakeTool(
                    name="product_search",
                    description="Search for products.",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                            },
                        },
                        "required": [
                            "query",
                        ],
                    },
                ),
            ]

    class FakeMcpClient:
        async def list_tools(self):
            return FakeListToolsResult()

    client = OdaMcpClient(
        client=FakeMcpClient(),
    )

    result = await client.list_tool_definitions()

    assert result == [
        {
            "name": "product_search",
            "description": "Search for products.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                    },
                },
                "required": [
                    "query",
                ],
            },
        },
    ]


@pytest.mark.anyio
async def test_oda_mcp_client_lists_sdk_tool_input_schema():
    from types import SimpleNamespace

    from mcp.types import Tool

    from src.oda_mcp import OdaMcpClient

    schema = {"type": "object", "properties": {"query": {"type": "string"}}}
    tool = Tool.model_validate({
        "name": "product_search",
        "description": "Search for products.",
        "inputSchema": schema,
    })

    class FakeMcpClient:
        async def list_tools(self):
            return SimpleNamespace(tools=[tool])

    result = await OdaMcpClient(client=FakeMcpClient()).list_tool_definitions()

    assert result == [{
        "name": "product_search",
        "description": "Search for products.",
        "input_schema": schema,
    }]


@pytest.mark.anyio
async def test_oda_mcp_client_calls_tool_with_arguments():
    from src.oda_mcp import OdaMcpClient

    calls = []

    class FakeCallToolResult:
        def __init__(self):
            self.structured_content = {
                "products": [
                    {
                        "name": "Lettmelk",
                    }
                ]
            }

    class FakeMcpClient:
        async def call_tool(
            self,
            name,
            arguments,
        ):
            calls.append(
                (
                    name,
                    arguments,
                )
            )

            return FakeCallToolResult()

    client = OdaMcpClient(
        client=FakeMcpClient(),
    )

    result = await client.call_tool(
        "product_search",
        {
            "query": "melk",
        },
    )

    assert calls == [
        (
            "product_search",
            {
                "query": "melk",
            },
        )
    ]

    assert result == {
        "products": [
            {
                "name": "Lettmelk",
            }
        ]
    }


def test_create_oda_mcp_client_uses_configured_server_url():
    from src.oda_mcp import (
        OdaMcpClient,
        create_oda_mcp_client,
    )

    created_urls = []

    class FakeMcpClient:
        pass

    def fake_client_factory(server_url):
        created_urls.append(server_url)
        return FakeMcpClient()

    result = create_oda_mcp_client(
        server_url="https://oda.com/mcp",
        client_factory=fake_client_factory,
    )

    assert created_urls == [
        "https://oda.com/mcp",
    ]

    assert isinstance(
        result,
        OdaMcpClient,
    )

    assert isinstance(
        result.client,
        FakeMcpClient,
    )


def test_create_oda_mcp_client_uses_mcp_client_by_default():
    from mcp import Client

    from src.oda_mcp import (
        OdaMcpClient,
        create_oda_mcp_client,
    )

    result = create_oda_mcp_client()

    assert isinstance(
        result,
        OdaMcpClient,
    )

    assert isinstance(
        result.client,
        Client,
    )


@pytest.mark.anyio
async def test_oda_mcp_client_manages_client_lifecycle():
    from src.oda_mcp import OdaMcpClient

    events = []

    class FakeMcpClient:
        async def __aenter__(self):
            events.append("enter")
            return self

        async def __aexit__(
            self,
            exc_type,
            exc_value,
            traceback,
        ):
            events.append("exit")

    client = OdaMcpClient(
        client=FakeMcpClient(),
    )

    async with client as connected:
        assert connected is client
        assert events == ["enter"]

    assert events == [
        "enter",
        "exit",
    ]


@pytest.mark.anyio
@pytest.mark.parametrize("suppress", [False, True])
async def test_oda_mcp_client_forwards_context_exception(suppress):
    from src.oda_mcp import OdaMcpClient

    received = []
    error = ValueError("test error")

    class FakeMcpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            received.append((exc_type, exc_value, traceback))
            return suppress

    caught = None
    try:
        async with OdaMcpClient(client=FakeMcpClient()):
            raise error
    except ValueError as exc:
        caught = exc

    assert caught is (None if suppress else error)
    assert len(received) == 1
    assert received[0][0] is ValueError
    assert received[0][1] is error
    assert received[0][2] is not None


def test_create_oda_authenticated_client_wires_oauth_transport():
    from src.oda_mcp import (
        OdaMcpClient,
        create_oda_authenticated_client,
    )

    events = []

    oauth_provider = object()
    http_client = object()
    transport = object()
    mcp_client = object()

    def fake_http_client_factory(*, auth):
        events.append(("http_client", auth))
        return http_client

    def fake_transport_factory(
        url,
        *,
        http_client,
    ):
        events.append(
            (
                "transport",
                url,
                http_client,
            )
        )
        return transport

    def fake_mcp_client_factory(value):
        events.append(
            (
                "mcp_client",
                value,
            )
        )
        return mcp_client

    result = create_oda_authenticated_client(
        oauth_provider=oauth_provider,
        http_client_factory=fake_http_client_factory,
        transport_factory=fake_transport_factory,
        mcp_client_factory=fake_mcp_client_factory,
    )

    assert events == [
        (
            "http_client",
            oauth_provider,
        ),
        (
            "transport",
            "https://oda.com/mcp",
            http_client,
        ),
        (
            "mcp_client",
            transport,
        ),
    ]

    assert isinstance(
        result,
        OdaMcpClient,
    )

    assert result.client is mcp_client


@pytest.mark.anyio
@pytest.mark.parametrize("fail_enter", [False, True])
async def test_authenticated_client_closes_owned_http_client(fail_enter):
    from mcp.client.streamable_http import create_mcp_http_client

    from src.oda_mcp import create_oda_authenticated_client

    http_client = create_mcp_http_client()

    class FakeMcpClient:
        async def __aenter__(self):
            if fail_enter:
                raise RuntimeError("connection failed")
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    client = create_oda_authenticated_client(
        oauth_provider=None,
        http_client_factory=lambda **kwargs: http_client,
        transport_factory=lambda url, **kwargs: object(),
        mcp_client_factory=lambda transport: FakeMcpClient(),
    )

    if fail_enter:
        with pytest.raises(RuntimeError, match="connection failed"):
            async with client:
                pytest.fail("connection should not succeed")
    else:
        async with client:
            assert not http_client.is_closed

    assert http_client.is_closed


@pytest.mark.anyio
async def test_file_token_storage_returns_none_when_file_is_missing(
    tmp_path,
):
    from src.oda_mcp import FileTokenStorage

    storage = FileTokenStorage(
        path=tmp_path / "oda-oauth.json",
    )

    assert await storage.get_tokens() is None
    assert await storage.get_client_info() is None


@pytest.mark.anyio
async def test_file_token_storage_round_trips_tokens(
    tmp_path,
):
    from mcp.shared.auth import OAuthToken

    from src.oda_mcp import FileTokenStorage

    path = tmp_path / "oda-oauth.json"

    tokens = OAuthToken(
        access_token="test-access-token",
        token_type="Bearer",
        expires_in=3600,
        refresh_token="test-refresh-token",
        scope="mcp",
    )

    storage = FileTokenStorage(
        path=path,
    )

    await storage.set_tokens(tokens)

    assert path.exists()

    reloaded_storage = FileTokenStorage(
        path=path,
    )

    reloaded = await reloaded_storage.get_tokens()

    assert reloaded == tokens
    assert isinstance(
        reloaded,
        OAuthToken,
    )


@pytest.mark.anyio
async def test_file_token_storage_preserves_existing_data(tmp_path):
    import json

    from mcp.shared.auth import OAuthToken
    from src.oda_mcp import FileTokenStorage

    path = tmp_path / "oda-oauth.json"
    path.write_text(
        json.dumps({"client_info": {"client_id": "test-client"}}),
        encoding="utf-8",
    )
    storage = FileTokenStorage(path=path)

    assert await storage.get_tokens() is None
    await storage.set_tokens(
        OAuthToken(access_token="test-token", token_type="Bearer")
    )

    assert json.loads(path.read_text(encoding="utf-8"))["client_info"] == {
        "client_id": "test-client",
    }


@pytest.mark.anyio
async def test_file_token_storage_reports_invalid_json(tmp_path):
    import json

    from src.oda_mcp import FileTokenStorage

    path = tmp_path / "oda-oauth.json"
    path.write_text("{", encoding="utf-8")

    with pytest.raises(json.JSONDecodeError):
        await FileTokenStorage(path=path).get_tokens()


@pytest.mark.anyio
async def test_file_token_storage_round_trips_client_info(
    tmp_path,
):
    from mcp.shared.auth import OAuthClientInformationFull

    from src.oda_mcp import FileTokenStorage

    path = tmp_path / "oda-oauth.json"

    client_info = OAuthClientInformationFull(
        client_id="test-client-id",
        client_secret="test-client-secret",
        client_id_issued_at=1234567890,
        client_secret_expires_at=0,
        redirect_uris=[
            "http://127.0.0.1:8765/callback",
        ],
    )

    storage = FileTokenStorage(
        path=path,
    )

    await storage.set_client_info(
        client_info
    )

    assert path.exists()

    reloaded_storage = FileTokenStorage(
        path=path,
    )

    reloaded = await reloaded_storage.get_client_info()

    assert reloaded == client_info
    assert isinstance(
        reloaded,
        OAuthClientInformationFull,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("tokens_first", [True, False])
async def test_file_token_storage_preserves_both_records(tmp_path, tokens_first):
    from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

    from src.oda_mcp import FileTokenStorage

    path = tmp_path / "oda-oauth.json"
    storage = FileTokenStorage(path=path)
    tokens = OAuthToken(
        access_token="test-access",
        refresh_token="test-refresh",
        token_type="Bearer",
    )
    client_info = OAuthClientInformationFull(
        client_id="test-client",
        client_secret="test-secret",
        redirect_uris=["http://127.0.0.1:8765/callback"],
    )

    if tokens_first:
        await storage.set_tokens(tokens)
        await storage.set_client_info(client_info)
    else:
        await storage.set_client_info(client_info)
        await storage.set_tokens(tokens)

    reloaded = FileTokenStorage(path=path)
    assert await reloaded.get_tokens() == tokens
    assert await reloaded.get_client_info() == client_info

    refreshed_tokens = tokens.model_copy(update={"access_token": "refreshed"})
    await reloaded.set_tokens(refreshed_tokens)
    assert await reloaded.get_tokens() == refreshed_tokens
    assert await reloaded.get_client_info() == client_info

    updated_client_info = client_info.model_copy(update={"client_id": "updated"})
    await reloaded.set_client_info(updated_client_info)
    assert await reloaded.get_tokens() == refreshed_tokens
    assert await reloaded.get_client_info() == updated_client_info


def test_get_oda_oauth_storage_path_uses_environment(
    monkeypatch,
    tmp_path,
):
    from src.oda_mcp import get_oda_oauth_storage_path

    expected = tmp_path / "oda-oauth.json"

    monkeypatch.setenv(
        "ODA_OAUTH_STORAGE_PATH",
        str(expected),
    )

    result = get_oda_oauth_storage_path()

    assert result == expected


def test_get_oda_oauth_storage_path_defaults_to_repository_secrets(
    monkeypatch,
    tmp_path,
):
    from pathlib import Path

    import src.oda_mcp as oda_mcp

    monkeypatch.delenv(
        "ODA_OAUTH_STORAGE_PATH",
        raising=False,
    )
    monkeypatch.chdir(tmp_path)

    expected = (
        Path(oda_mcp.__file__).resolve().parents[1]
        / "data"
        / "secrets"
        / "oda-oauth.json"
    )

    assert oda_mcp.get_oda_oauth_storage_path() == expected


def test_create_oda_oauth_provider_uses_callback_url(
    tmp_path,
):
    from src.oda_mcp import (
        FileTokenStorage,
        create_oda_oauth_provider,
    )

    captured = {}

    class FakeOAuthProvider:
        pass

    def fake_provider_factory(
        server_url,
        client_metadata,
        storage,
        redirect_handler=None,
        callback_handler=None,
        **kwargs,
    ):
        captured["server_url"] = server_url
        captured["client_metadata"] = client_metadata
        captured["storage"] = storage
        captured["redirect_handler"] = redirect_handler
        captured["callback_handler"] = callback_handler

        return FakeOAuthProvider()

    async def fake_redirect_handler(url):
        pass

    async def fake_callback_handler():
        pass

    storage = FileTokenStorage(
        path=tmp_path / "oda-oauth.json",
    )

    callback_url = (
        "http://127.0.0.1:8766/callback"
    )

    result = create_oda_oauth_provider(
        storage=storage,
        callback_url=callback_url,
        redirect_handler=fake_redirect_handler,
        callback_handler=fake_callback_handler,
        provider_factory=fake_provider_factory,
    )

    assert isinstance(
        result,
        FakeOAuthProvider,
    )

    assert captured["server_url"] == (
        "https://oda.com/mcp"
    )

    metadata = captured["client_metadata"]

    assert metadata.scope == "mcp"

    assert [
        str(uri)
        for uri in metadata.redirect_uris
    ] == [
        callback_url,
    ]

    assert captured["storage"] is storage

    assert (
        captured["redirect_handler"]
        is fake_redirect_handler
    )

    assert (
        captured["callback_handler"]
        is fake_callback_handler
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("expires_in", "elapsed", "expected_valid"),
    [(3600, 120, True), (3600, 3700, False), (None, 120, False)],
)
async def test_oda_oauth_provider_restores_persisted_expiry(
    monkeypatch, tmp_path, expires_in, elapsed, expected_valid
):
    import time
    from types import SimpleNamespace

    from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
    import src.oda_mcp as module

    now = time.time()
    monkeypatch.setattr(module, "time", SimpleNamespace(time=lambda: now - elapsed))
    storage = module.FileTokenStorage(path=tmp_path / "oda-oauth.json")
    tokens = OAuthToken(
        access_token="test-access",
        refresh_token="test-refresh",
        token_type="Bearer",
        expires_in=expires_in,
    )
    client_info = OAuthClientInformationFull(client_id="test-client")
    await storage.set_tokens(tokens)
    await storage.set_client_info(client_info)

    provider = module.create_oda_oauth_provider(
        storage=module.FileTokenStorage(path=storage.path),
        callback_url="http://127.0.0.1:8766/callback",
        redirect_handler=None,
        callback_handler=None,
    )
    await provider._initialize()

    assert provider.context.current_tokens == tokens
    assert provider.context.client_info == client_info
    assert provider._initialized is True
    assert provider.context.is_token_valid() is expected_valid
    if expires_in is not None:
        assert provider.context.token_expiry_time == now - elapsed + expires_in


@pytest.mark.anyio
async def test_oda_oauth_provider_refreshes_legacy_token_before_resource_request(tmp_path):
    import json
    from urllib.parse import parse_qs

    import httpx2
    from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
    from src.oda_mcp import FileTokenStorage, create_oda_oauth_provider

    path = tmp_path / "oda-oauth.json"
    tokens = OAuthToken(
        access_token="old-test-access",
        refresh_token="test-refresh",
        token_type="Bearer",
        expires_in=3600,
    )
    client_info = OAuthClientInformationFull(client_id="test-client")
    path.write_text(
        json.dumps({
            "tokens": tokens.model_dump(mode="json", exclude_none=True),
            "client_info": client_info.model_dump(mode="json", exclude_none=True),
        }),
        encoding="utf-8",
    )
    storage = FileTokenStorage(path=path)
    provider = create_oda_oauth_provider(
        storage=storage,
        callback_url="http://127.0.0.1:8766/callback",
        redirect_handler=None,
        callback_handler=None,
    )

    flow = provider.async_auth_flow(httpx2.Request("GET", "https://oda.com/mcp"))
    try:
        refresh_request = await anext(flow)
        assert refresh_request.method == "POST"
        assert str(refresh_request.url) == "https://oda.com/o/token/"
        assert parse_qs(refresh_request.content.decode())["grant_type"] == ["refresh_token"]
        response = httpx2.Response(
            200,
            json={"access_token": "new-test-access", "token_type": "Bearer", "expires_in": 600},
            request=refresh_request,
        )
        request = await flow.asend(response)
        assert request.headers["Authorization"] == "Bearer new-test-access"
        assert (await storage.get_tokens()).refresh_token == "test-refresh"
        assert await storage.get_token_expiry() is not None
    finally:
        await flow.aclose()


@pytest.mark.anyio
async def test_oda_oauth_provider_uses_discovered_refresh_endpoint(tmp_path):
    from mcp.shared.auth import OAuthClientInformationFull, OAuthMetadata, OAuthToken
    from src.oda_mcp import FileTokenStorage, create_oda_oauth_provider

    provider = create_oda_oauth_provider(
        storage=FileTokenStorage(path=tmp_path / "oda-oauth.json"),
        callback_url="http://127.0.0.1:8766/callback",
        redirect_handler=None,
        callback_handler=None,
    )
    provider.context.current_tokens = OAuthToken(
        access_token="test-access", refresh_token="test-refresh", token_type="Bearer"
    )
    provider.context.client_info = OAuthClientInformationFull(client_id="test-client")
    provider.context.oauth_metadata = OAuthMetadata(
        issuer="https://oda.com/o",
        authorization_endpoint="https://oda.com/o/authorize/",
        token_endpoint="https://oda.com/o/other-token/",
    )

    request = await provider._refresh_token()

    assert str(request.url) == "https://oda.com/o/other-token/"


@pytest.mark.anyio
async def test_oda_oauth_provider_rejects_invalid_persisted_expiry(tmp_path):
    import json
    from src.oda_mcp import FileTokenStorage, create_oda_oauth_provider

    path = tmp_path / "oda-oauth.json"
    path.write_text(
        json.dumps({
            "tokens": {"access_token": "test", "token_type": "Bearer"},
            "token_expires_at": "invalid",
        }),
        encoding="utf-8",
    )
    provider = create_oda_oauth_provider(
        storage=FileTokenStorage(path=path),
        callback_url="http://127.0.0.1:8766/callback",
        redirect_handler=None,
        callback_handler=None,
    )

    with pytest.raises(ValueError, match="Invalid stored OAuth token expiry"):
        await provider._initialize()
    assert not provider._initialized


@pytest.mark.anyio
async def test_oda_oauth_provider_treats_standard_storage_expiry_as_unknown():
    from mcp.shared.auth import OAuthToken
    from src.oda_mcp import create_oda_oauth_provider

    class StandardStorage:
        async def get_tokens(self):
            return OAuthToken(access_token="test", token_type="Bearer")

        async def get_client_info(self):
            return None

    provider = create_oda_oauth_provider(
        storage=StandardStorage(),
        callback_url="http://127.0.0.1:8766/callback",
        redirect_handler=None,
        callback_handler=None,
    )
    await provider._initialize()

    assert provider._initialized
    assert not provider.context.is_token_valid()


def test_create_oda_oauth_provider_uses_sdk_by_default(tmp_path):
    from mcp.client.auth import OAuthClientProvider

    from src.oda_mcp import (
        FileTokenStorage,
        OdaOAuthClientProvider,
        create_oda_oauth_provider,
    )

    async def redirect_handler(url):
        pass

    async def callback_handler():
        pass

    provider = create_oda_oauth_provider(
        storage=FileTokenStorage(path=tmp_path / "oda-oauth.json"),
        callback_url="http://127.0.0.1:8766/callback",
        redirect_handler=redirect_handler,
        callback_handler=callback_handler,
    )

    assert isinstance(provider, OAuthClientProvider)
    assert isinstance(provider, OdaOAuthClientProvider)


@pytest.mark.anyio
async def test_oda_oauth_callback_handler_returns_authorization_result():
    from mcp.client.auth import AuthorizationCodeResult

    from src.oda_mcp import OdaOAuthCallbackHandler

    callback = OdaOAuthCallbackHandler()

    callback.receive(
        code="test-authorization-code",
        state="test-state",
    )

    result = await callback()

    assert isinstance(
        result,
        AuthorizationCodeResult,
    )

    assert result.code == "test-authorization-code"
    assert result.state == "test-state"


@pytest.mark.anyio
async def test_oda_oauth_http_callback_passes_code_and_state():
    from src.oda_mcp import handle_oda_oauth_callback

    received = {}

    class FakeCallbackHandler:
        def receive(
            self,
            *,
            code,
            state,
        ):
            received["code"] = code
            received["state"] = state

    result = handle_oda_oauth_callback(
        query={
            "code": "test-authorization-code",
            "state": "test-state",
        },
        callback_handler=FakeCallbackHandler(),
    )

    assert received == {
        "code": "test-authorization-code",
        "state": "test-state",
    }

    assert result == {
        "status": 200,
        "message": "Authorization completed. You can close this window.",
    }


@pytest.mark.parametrize(
    "query",
    [
        {"state": "test-state"},
        {"code": "test-code"},
        {"error": "access_denied"},
        {"error": "access_denied", "code": "test-code", "state": "test-state"},
    ],
)
def test_oda_oauth_http_callback_rejects_invalid_requests(query):
    from src.oda_mcp import handle_oda_oauth_callback

    calls = []
    errors = []

    class FakeCallbackHandler:
        def receive(self, **kwargs):
            calls.append(kwargs)

        def receive_error(self, *, error):
            errors.append(error)

    result = handle_oda_oauth_callback(
        query=query,
        callback_handler=FakeCallbackHandler(),
    )

    assert result["status"] == 400
    assert calls == []
    assert errors == ([query["error"]] if "error" in query else [])
    assert "test-code" not in result["message"]


@pytest.mark.anyio
async def test_oda_oauth_callback_handler_waits_until_received():
    import asyncio

    from mcp.client.auth import AuthorizationCodeResult

    from src.oda_mcp import OdaOAuthCallbackHandler

    callback = OdaOAuthCallbackHandler()
    task = asyncio.create_task(callback())
    await asyncio.sleep(0)

    assert not task.done()

    callback.receive(
        code="test-authorization-code",
        state="test-state",
    )
    result = await asyncio.wait_for(task, timeout=1)

    assert isinstance(result, AuthorizationCodeResult)
    assert result.code == "test-authorization-code"
    assert result.state == "test-state"


def test_create_oda_oauth_callback_server_uses_localhost_only():
    from src.oda_mcp import (
        OdaOAuthCallbackHandler,
        create_oda_oauth_callback_server,
    )

    captured = {}

    class FakeServer:
        pass

    def fake_server_factory(
        *,
        host,
        port,
        callback_path,
        callback_handler,
    ):
        captured["host"] = host
        captured["port"] = port
        captured["callback_path"] = callback_path
        captured["callback_handler"] = callback_handler

        return FakeServer()

    callback_handler = OdaOAuthCallbackHandler()

    result = create_oda_oauth_callback_server(
        callback_handler=callback_handler,
        server_factory=fake_server_factory,
    )

    assert isinstance(
        result,
        FakeServer,
    )

    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 8766
    assert captured["callback_path"] == "/callback"

    assert (
        captured["callback_handler"]
        is callback_handler
    )


def test_create_oda_oauth_callback_server_does_not_allow_host_override():
    import pytest

    from src.oda_mcp import (
        OdaOAuthCallbackHandler,
        create_oda_oauth_callback_server,
    )

    def fake_server_factory(**kwargs):
        raise AssertionError(
            "server_factory must not be called"
        )

    with pytest.raises(TypeError):
        create_oda_oauth_callback_server(
            callback_handler=OdaOAuthCallbackHandler(),
            server_factory=fake_server_factory,
            host="0.0.0.0",
        )


def test_oda_oauth_callback_app_handles_get_callback():
    from fastapi.testclient import TestClient

    from src.oda_mcp import create_oda_oauth_callback_app

    received = {}

    class FakeCallbackHandler:
        def receive(
            self,
            *,
            code,
            state,
        ):
            received["code"] = code
            received["state"] = state

    app = create_oda_oauth_callback_app(
        callback_handler=FakeCallbackHandler(),
    )

    client = TestClient(app)

    response = client.get(
        "/callback",
        params={
            "code": "test-authorization-code",
            "state": "test-state",
        },
    )

    assert response.status_code == 200

    assert received == {
        "code": "test-authorization-code",
        "state": "test-state",
    }

    assert (
        "test-authorization-code"
        not in response.text
    )

    assert (
        "test-state"
        not in response.text
    )


def test_oda_oauth_callback_app_rejects_missing_code():
    from fastapi.testclient import TestClient

    from src.oda_mcp import create_oda_oauth_callback_app

    received = []

    class FakeCallbackHandler:
        def receive(
            self,
            *,
            code,
            state,
        ):
            received.append(
                {
                    "code": code,
                    "state": state,
                }
            )

    app = create_oda_oauth_callback_app(
        callback_handler=FakeCallbackHandler(),
    )

    client = TestClient(app)

    response = client.get(
        "/callback",
        params={
            "state": "test-state",
        },
    )

    assert response.status_code == 400
    assert received == []

    assert "test-state" not in response.text


def test_create_oda_oauth_uvicorn_server_uses_local_callback_config():
    from src.oda_mcp import (
        OdaOAuthCallbackHandler,
        create_oda_oauth_uvicorn_server,
    )

    captured = {}

    class FakeConfig:
        def __init__(
            self,
            app,
            *,
            host,
            port,
            **kwargs,
        ):
            captured["app"] = app
            captured["host"] = host
            captured["port"] = port
            captured["config_kwargs"] = kwargs

    class FakeServer:
        def __init__(self, config):
            captured["config"] = config

    callback_handler = OdaOAuthCallbackHandler()

    server = create_oda_oauth_uvicorn_server(
        callback_handler=callback_handler,
        config_factory=FakeConfig,
        server_factory=FakeServer,
    )

    assert isinstance(server, FakeServer)
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 8766
    assert captured["app"] is not None
    assert captured["config_kwargs"]["access_log"] is False


@pytest.mark.anyio
async def test_oda_oauth_callback_server_starts_and_stops():
    import asyncio

    from src.oda_mcp import OdaOAuthCallbackServer

    events = []

    class FakeUvicornServer:
        def __init__(self):
            self.started = False
            self.should_exit = False

        async def serve(self):
            events.append("serve")

            self.started = True

            while not self.should_exit:
                await asyncio.sleep(0)

            events.append("stopped")

    uvicorn_server = FakeUvicornServer()

    server = OdaOAuthCallbackServer(
        server=uvicorn_server,
    )

    await server.start()

    assert uvicorn_server.started is True
    assert uvicorn_server.should_exit is False
    assert events == ["serve"]

    await server.stop()

    assert uvicorn_server.should_exit is True

    assert events == [
        "serve",
        "stopped",
    ]


@pytest.mark.anyio
async def test_oda_oauth_callback_server_rejects_exit_before_start():
    import asyncio

    from src.oda_mcp import OdaOAuthCallbackServer

    class FakeUvicornServer:
        started = False

        async def serve(self):
            return

    server = OdaOAuthCallbackServer(server=FakeUvicornServer())

    with pytest.raises(RuntimeError, match="stopped before starting"):
        await asyncio.wait_for(server.start(), timeout=1)


@pytest.mark.anyio
async def test_oda_oauth_callback_server_cleans_up_cancelled_start():
    import asyncio

    from src.oda_mcp import OdaOAuthCallbackServer

    serving = asyncio.Event()
    stopped = asyncio.Event()

    class FakeUvicornServer:
        started = False

        async def serve(self):
            serving.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

    server = OdaOAuthCallbackServer(server=FakeUvicornServer())
    task = asyncio.create_task(server.start())
    await asyncio.wait_for(serving.wait(), timeout=1)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=1)

    assert stopped.is_set()


@pytest.mark.anyio
async def test_oda_oauth_callback_server_propagates_startup_error():
    import pytest

    from src.oda_mcp import OdaOAuthCallbackServer

    class FakeUvicornServer:
        def __init__(self):
            self.started = False
            self.should_exit = False

        async def serve(self):
            raise RuntimeError(
                "callback server failed"
            )

    server = OdaOAuthCallbackServer(
        server=FakeUvicornServer(),
    )

    with pytest.raises(
        RuntimeError,
        match="callback server failed",
    ):
        await server.start()


@pytest.mark.anyio
async def test_oda_oauth_redirect_handler_opens_authorization_url():
    from src.oda_mcp import OdaOAuthRedirectHandler

    opened_urls = []

    def fake_browser_open(url):
        opened_urls.append(url)
        return True

    handler = OdaOAuthRedirectHandler(
        browser_open=fake_browser_open,
    )

    authorization_url = (
        "https://oda.com/o/authorize/"
        "?response_type=code"
        "&client_id=test-client"
        "&state=test-state"
    )

    await handler(authorization_url)

    assert opened_urls == [
        authorization_url,
    ]


@pytest.mark.anyio
async def test_oda_oauth_redirect_handler_raises_when_browser_does_not_open():
    import pytest

    from src.oda_mcp import OdaOAuthRedirectHandler

    def fake_browser_open(url):
        return False

    handler = OdaOAuthRedirectHandler(
        browser_open=fake_browser_open,
    )

    with pytest.raises(
        RuntimeError,
        match="Could not open OAuth authorization URL",
    ):
        await handler(
            "https://oda.com/o/authorize/?test=1"
        )


@pytest.mark.anyio
async def test_list_oda_tools_with_oauth_is_read_only():
    from src.oda_mcp import list_oda_tools_with_oauth

    events = []

    class FakeCallbackServer:
        async def start(self):
            events.append("server.start")

        async def stop(self):
            events.append("server.stop")

    class FakeOAuthClient:
        async def __aenter__(self):
            events.append("client.enter")
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            events.append("client.exit")

        async def list_tools(self):
            events.append("client.list_tools")
            return ["product_search", "get_cart"]

        async def call_tool(self, name, arguments):
            raise AssertionError("Read-only OAuth flow must not call tools")

    result = await list_oda_tools_with_oauth(
        callback_server=FakeCallbackServer(),
        oauth_client=FakeOAuthClient(),
    )

    assert result == ["product_search", "get_cart"]
    assert events == [
        "server.start",
        "client.enter",
        "client.list_tools",
        "client.exit",
        "server.stop",
    ]


@pytest.mark.anyio
async def test_list_oda_tools_with_oauth_stops_server_on_failure():
    from src.oda_mcp import list_oda_tools_with_oauth

    events = []

    class FakeCallbackServer:
        async def start(self):
            events.append("server.start")

        async def stop(self):
            events.append("server.stop")

    class FailingOAuthClient:
        async def __aenter__(self):
            events.append("client.enter")
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            events.append("client.exit")

        async def list_tools(self):
            events.append("client.list_tools")
            raise RuntimeError("tool discovery failed")

    with pytest.raises(RuntimeError, match="tool discovery failed"):
        await list_oda_tools_with_oauth(
            callback_server=FakeCallbackServer(),
            oauth_client=FailingOAuthClient(),
        )

    assert events == [
        "server.start",
        "client.enter",
        "client.list_tools",
        "client.exit",
        "server.stop",
    ]


def test_create_oda_read_only_oauth_flow_wires_shared_callback(monkeypatch, tmp_path):
    import src.oda_mcp as module

    captured = {}
    provider = object()
    client = object()
    uvicorn_server = object()
    storage_path = tmp_path / "oda-oauth.json"

    def fake_provider(**kwargs):
        captured.update(kwargs)
        return provider

    def fake_client(*, oauth_provider):
        assert oauth_provider is provider
        return client

    def fake_server(*, callback_handler):
        assert callback_handler is captured["callback_handler"]
        return uvicorn_server

    monkeypatch.setattr(module, "create_oda_oauth_provider", fake_provider)
    monkeypatch.setattr(module, "create_oda_authenticated_client", fake_client)
    monkeypatch.setattr(module, "create_oda_oauth_uvicorn_server", fake_server)
    monkeypatch.setenv("ODA_OAUTH_STORAGE_PATH", str(storage_path))

    flow = module.create_oda_read_only_oauth_flow()

    assert captured["storage"].path == storage_path
    assert captured["callback_url"] == "http://127.0.0.1:8766/callback"
    assert isinstance(captured["redirect_handler"], module.OdaOAuthRedirectHandler)
    assert isinstance(captured["callback_handler"], module.OdaOAuthCallbackHandler)
    assert flow["callback_server"].server is uvicorn_server
    assert flow["oauth_client"] is client


@pytest.mark.anyio
async def test_list_oda_tools_uses_read_only_flow(monkeypatch):
    import src.oda_mcp as module

    callback_server = object()
    oauth_client = object()
    monkeypatch.setattr(
        module,
        "create_oda_read_only_oauth_flow",
        lambda: {"callback_server": callback_server, "oauth_client": oauth_client},
    )

    async def fake_list(*, callback_server: object, oauth_client: object):
        assert callback_server is flow_server
        assert oauth_client is flow_client
        return ["product_search"]

    flow_server, flow_client = callback_server, oauth_client
    monkeypatch.setattr(module, "list_oda_tools_with_oauth", fake_list)

    assert await module.list_oda_tools() == ["product_search"]


@pytest.mark.anyio
@pytest.mark.parametrize("fail", [False, True])
async def test_list_oda_tool_definitions_is_read_only_and_stops_server(monkeypatch, fail):
    import src.oda_mcp as module

    events = []
    definitions = [{
        "name": "manipulate_cart",
        "description": "Modify the cart.",
        "input_schema": {"type": "object"},
    }]

    class FakeCallbackServer:
        async def start(self):
            events.append("server.start")

        async def stop(self):
            events.append("server.stop")

    class FakeOAuthClient:
        async def __aenter__(self):
            events.append("client.enter")
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            events.append("client.exit")

        async def list_tool_definitions(self):
            events.append("client.list_tool_definitions")
            if fail:
                raise RuntimeError("metadata discovery failed")
            return definitions

        async def call_tool(self, name, arguments):
            raise AssertionError("Metadata discovery must not call tools")

    monkeypatch.setattr(
        module,
        "create_oda_read_only_oauth_flow",
        lambda: {
            "callback_server": FakeCallbackServer(),
            "oauth_client": FakeOAuthClient(),
        },
    )

    if fail:
        with pytest.raises(RuntimeError, match="metadata discovery failed"):
            await module.list_oda_tool_definitions()
    else:
        assert await module.list_oda_tool_definitions() == definitions

    assert events == [
        "server.start",
        "client.enter",
        "client.list_tool_definitions",
        "client.exit",
        "server.stop",
    ]


@pytest.mark.anyio
async def test_oauth_error_unblocks_callback_waiter():
    import asyncio

    from src.oda_mcp import OdaOAuthCallbackHandler

    callback_handler = OdaOAuthCallbackHandler()
    waiting = asyncio.create_task(callback_handler())
    try:
        await asyncio.sleep(0)
        assert waiting.done() is False

        callback_handler.receive_error(error="access_denied")

        with pytest.raises(RuntimeError, match="OAuth authorization failed"):
            await asyncio.wait_for(waiting, timeout=1)
    finally:
        if not waiting.done():
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)


@pytest.mark.anyio
async def test_oauth_error_callback_unblocks_waiter_without_exposing_details():
    import asyncio

    from src.oda_mcp import OdaOAuthCallbackHandler, handle_oda_oauth_callback

    handler = OdaOAuthCallbackHandler()
    waiting = asyncio.create_task(handler())
    try:
        await asyncio.sleep(0)
        result = handle_oda_oauth_callback(
            query={
                "error": "access_denied",
                "error_description": "private-detail",
                "code": "private-code",
                "state": "private-state",
            },
            callback_handler=handler,
        )

        assert result["status"] == 400
        with pytest.raises(RuntimeError, match="^OAuth authorization failed$"):
            await asyncio.wait_for(waiting, timeout=1)
        assert all(
            value not in result["message"]
            for value in ("access_denied", "private-detail", "private-code", "private-state")
        )
    finally:
        if not waiting.done():
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)


def test_oda_oauth_callback_url_matches_fixed_server():
    from src.oda_mcp import ODA_OAUTH_CALLBACK_URL

    assert ODA_OAUTH_CALLBACK_URL == "http://127.0.0.1:8766/callback"


def test_oda_oauth_callback_app_reports_error_without_exposing_details():
    from fastapi.testclient import TestClient

    from src.oda_mcp import create_oda_oauth_callback_app

    errors = []

    class FakeCallbackHandler:
        def receive_error(self, *, error):
            errors.append(error)

    with TestClient(create_oda_oauth_callback_app(callback_handler=FakeCallbackHandler())) as client:
        response = client.get(
            "/callback",
            params={
                "error": "access_denied",
                "error_description": "private-detail",
                "code": "private-code",
                "state": "private-state",
            },
        )

    assert response.status_code == 400
    assert errors == ["access_denied"]
    assert all(
        value not in response.text
        for value in ("access_denied", "private-detail", "private-code", "private-state")
    )


def test_oda_read_only_oauth_flow_does_not_allow_callback_url_override():
    from src.oda_mcp import create_oda_read_only_oauth_flow

    with pytest.raises(TypeError):
        create_oda_read_only_oauth_flow(callback_url="http://127.0.0.1:8765/callback")


def test_classify_oda_tool_marks_product_search_read_only():
    from src.oda_mcp import (
        ODA_TOOL_READ_ONLY,
        classify_oda_tool,
    )

    result = classify_oda_tool(
        "product_search"
    )

    assert result == ODA_TOOL_READ_ONLY


def test_classify_oda_tool_marks_manipulate_cart_as_write():
    from src.oda_mcp import (
        ODA_TOOL_WRITE_REQUIRES_APPROVAL,
        classify_oda_tool,
    )

    result = classify_oda_tool(
        "manipulate_cart"
    )

    assert (
        result
        == ODA_TOOL_WRITE_REQUIRES_APPROVAL
    )


def test_classify_oda_tool_rejects_unknown_tool():
    from src.oda_mcp import classify_oda_tool

    with pytest.raises(
        ValueError,
        match="Unclassified Oda tool",
    ):
        classify_oda_tool(
            "unknown_future_oda_tool"
        )


def test_all_known_oda_tools_are_explicitly_classified():
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS

    read_only_tools = {
        "product_search",
        "recipe_search",
        "get_category",
        "get_brand",
        "likely_to_buy",
        "unique_for_you",
        "similar_and_related_products",
        "get_cart",
        "order_tracking",
        "get_orders",
        "get_delivery_addresses",
        "get_delivery_slots",
        "get_order",
        "get_product_lists",
        "get_dinner_lists",
        "get_product_list",
        "get_liked_recipes",
        "get_purchased_recipes",
    }
    write_tools = {
        "manipulate_cart",
        "clear_cart",
        "feedback",
        "select_delivery_slot",
        "create_product_list",
        "manipulate_product_list",
        "delete_product_list",
    }

    assert ODA_READ_ONLY_TOOLS == read_only_tools
    assert ODA_WRITE_TOOLS == write_tools


def test_oda_read_and_write_tool_sets_do_not_overlap():
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS

    assert ODA_READ_ONLY_TOOLS & ODA_WRITE_TOOLS == set()


@pytest.mark.anyio
async def test_execute_oda_tool_blocks_write_without_approval():
    from src.oda_mcp import execute_oda_tool

    class FakeClient:
        async def call_tool(self, name, arguments):
            raise AssertionError(
                "Write tool must not execute"
            )

    with pytest.raises(
        PermissionError,
        match="write approval",
    ):
        await execute_oda_tool(
            client=FakeClient(),
            tool_name="manipulate_cart",
            arguments={
                "product_id": "test-product",
            },
            allow_write=False,
        )


@pytest.mark.anyio
async def test_execute_oda_tool_allows_read_only_without_approval():
    from src.oda_mcp import execute_oda_tool

    calls = []

    class FakeClient:
        async def call_tool(self, name, arguments):
            calls.append((name, arguments))
            return {"products": [{"name": "Test milk"}]}

    result = await execute_oda_tool(
        client=FakeClient(),
        tool_name="product_search",
        arguments={"query": "milk"},
        allow_write=False,
    )

    assert calls == [("product_search", {"query": "milk"})]
    assert result == {"products": [{"name": "Test milk"}]}


@pytest.mark.anyio
async def test_execute_oda_tool_allows_write_with_approval():
    from src.oda_mcp import execute_oda_tool

    calls = []

    class FakeClient:
        async def call_tool(self, name, arguments):
            calls.append((name, arguments))
            return {"updated": True}

    result = await execute_oda_tool(
        client=FakeClient(),
        tool_name="manipulate_cart",
        arguments={"product_id": "test-product"},
        allow_write=True,
    )

    assert calls == [("manipulate_cart", {"product_id": "test-product"})]
    assert result == {"updated": True}


@pytest.mark.anyio
@pytest.mark.parametrize("allow_write", [False, True])
async def test_execute_oda_tool_blocks_unknown_tool(allow_write):
    from src.oda_mcp import execute_oda_tool

    class FakeClient:
        async def call_tool(self, name, arguments):
            raise AssertionError("Unknown tool must not execute")

    with pytest.raises(ValueError, match="Unclassified Oda tool"):
        await execute_oda_tool(
            client=FakeClient(),
            tool_name="unknown_future_oda_tool",
            arguments={},
            allow_write=allow_write,
        )


@pytest.fixture
def oda_tool_definitions():
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS

    definitions = [
        {
            "name": name,
            "description": f"Synthetic definition for {name}.",
            "input_schema": {"type": "object", "properties": {}},
        }
        for name in sorted(ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS)
    ]
    for definition in definitions:
        if definition["name"] == "product_search":
            definition["input_schema"] = {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "queries": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                        "maxItems": 10,
                    },
                },
                "required": ["queries"],
            }
    return definitions


@pytest.fixture
def oda_request_interpreter():
    class FakeInterpreter:
        async def interpret(self, original_text):
            return {
                "original_text": original_text,
                "intent": "product_search",
                "items": [
                    {"text": item, "constraints": []}
                    for item in ("melk", "egg", "brød")
                ],
            }

    return FakeInterpreter()


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_oda_agent_searches_each_explicit_product_before_related_tools(
    oda_tool_definitions,
    oda_request_interpreter,
    anyio_backend,
):
    import json

    from src.agent_loop import AgentLoop
    from src.chatbot import Chatbot
    from src.oda_tools import create_oda_tool_registry

    user_message = (
        "Jeg trenger melk, egg og brød. "
        "Finn passende alternativer på Oda med pris, "
        "og foreslå ett alternativ for hver vare."
    )
    products = {
        "melk": {"name": "Test Lettmelk", "price": 20.0},
        "egg": {"name": "Test Egg 12 stk", "price": 45.0},
        "brød": {"name": "Test Grovbrød", "price": 35.0},
    }
    tool_calls = []

    class FakeOdaClient:
        async def call_tool(self, name, arguments):
            tool_calls.append((name, arguments))
            if name == "product_search":
                return {"products": [products[query] for query in arguments["queries"]]}

            searches = [call for call in tool_calls if call[0] == "product_search"]
            if len(searches) < len(products):
                pytest.fail(
                    f"Agent used {name!r} before completing explicit product searches"
                )
            return {}

    registry = create_oda_tool_registry(
        client=FakeOdaClient(),
        tool_definitions=oda_tool_definitions,
    )

    class FakeOdaRuntime:
        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            pass

    class FakeModel:
        def chat(self, *, model, messages, tools):
            search_results = [
                json.loads(message["content"])["products"][0]
                for message in messages
                if message.get("role") == "tool"
                and message.get("tool_name") == "product_search"
            ]
            available_tools = {
                tool["function"]["name"]
                for tool in tools
            }
            assert "product_search" in available_tools
            assert "similar_and_related_products" not in available_tools
            if len(search_results) == len(products):
                content = ", ".join(
                    f'{product["name"]}: {product["price"]}'
                    for product in search_results
                )
                return {"message": {"role": "assistant", "content": content}}

            if search_results and "likely_to_buy" in available_tools:
                name = "likely_to_buy"
                arguments = {}
            else:
                name = "product_search"
                arguments = {"queries": [list(products)[len(search_results)]]}

            return {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"function": {"name": name, "arguments": arguments}}],
                }
            }

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = oda_request_interpreter
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(user_message, agent_id="oda")

    product_search_queries = [
        query
        for name, arguments in tool_calls
        if name == "product_search"
        for query in arguments["queries"]
    ]
    assert product_search_queries == ["melk", "egg", "brød"]
    assert "Test Lettmelk" in result.content
    assert "20" in result.content
    assert "Test Egg 12 stk" in result.content
    assert "45" in result.content
    assert "Test Grovbrød" in result.content
    assert "35" in result.content


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_oda_explicit_list_does_not_finish_with_unsearched_products(
    oda_tool_definitions,
    oda_request_interpreter,
    anyio_backend,
):
    import json

    from src.agent_loop import AgentLoop
    from src.chatbot import Chatbot
    from src.oda_tools import create_oda_tool_registry

    user_message = (
        "Jeg trenger melk, egg og brød. "
        "Finn passende alternativer på Oda med pris, "
        "og foreslå ett alternativ for hver vare."
    )
    products = {
        "melk": {"name": "Test Lettmelk", "price": 20.0},
        "egg": {"name": "Test Egg 12 stk", "price": 45.0},
        "brød": {"name": "Test Grovbrød", "price": 35.0},
    }
    product_search_queries = []

    class FakeOdaClient:
        async def call_tool(self, name, arguments):
            assert name == "product_search"
            assert "queries" in arguments
            assert "query" not in arguments
            assert isinstance(arguments["queries"], list)
            assert len(arguments["queries"]) == 1
            query = arguments["queries"][0]
            product_search_queries.append(query)
            return {"products": [products[query]]}

    registry = create_oda_tool_registry(
        client=FakeOdaClient(),
        tool_definitions=oda_tool_definitions,
    )

    class FakeOdaRuntime:
        async def __aenter__(self):
            self.registry = registry
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            pass

    class FakeModel:
        def chat(self, *, model, messages, tools):
            search_results = [
                json.loads(message["content"])["products"][0]
                for message in messages
                if message.get("role") == "tool"
                and message.get("tool_name") == "product_search"
            ]
            if not search_results:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "function": {
                                "name": "product_search",
                                "arguments": {"queries": ["brød"]},
                            },
                        }],
                    }
                }

            if len(search_results) == len(products):
                content = ", ".join(product["name"] for product in search_results)
            else:
                content = f'Her er et passende brød: {search_results[0]["name"]}.'
            return {
                "message": {
                    "role": "assistant",
                    "content": content,
                }
            }

    chatbot = object.__new__(Chatbot)
    chatbot.oda_request_interpreter = oda_request_interpreter
    chatbot.oda_runtime_factory = FakeOdaRuntime
    chatbot.oda_loop_factory = lambda oda_registry: AgentLoop(
        model="test-model",
        registry=oda_registry,
        chat_model=FakeModel(),
    )
    chatbot._begin_chat_turn = lambda user_input, *, agent_id=None: [
        {"role": "user", "content": user_input}
    ]
    chatbot._apply_temporal_consistency = lambda content: content
    chatbot._save_assistant_message = lambda content: None

    result = await chatbot.agent_chat(user_message, agent_id="oda")

    assert set(product_search_queries) == {"melk", "egg", "brød"}
    assert [
        execution.arguments
        for execution in result.tool_executions
    ] == [
        {"queries": ["brød"]},
        {"queries": ["melk"]},
        {"queries": ["egg"]},
    ]
    assert "Test Lettmelk" in result.content
    assert "Test Egg 12 stk" in result.content
    assert "Test Grovbrød" in result.content


def test_oda_tool_registry_marks_product_search_read_only(oda_tool_definitions):
    from src.oda_tools import create_oda_tool_registry

    class FakeOdaClient:
        async def call_tool(
            self,
            name,
            arguments,
        ):
            return {}

    registry = create_oda_tool_registry(
        client=FakeOdaClient(),
        tool_definitions=oda_tool_definitions,
    )

    tool = registry.get(
        "product_search"
    )

    assert tool.read_only is True


def test_oda_tool_registry_marks_manipulate_cart_as_write(oda_tool_definitions):
    from src.oda_tools import create_oda_tool_registry

    class FakeOdaClient:
        async def call_tool(
            self,
            name,
            arguments,
        ):
            return {}

    registry = create_oda_tool_registry(
        client=FakeOdaClient(),
        tool_definitions=oda_tool_definitions,
    )

    tool = registry.get(
        "manipulate_cart"
    )

    assert tool.read_only is False


def test_oda_tool_registry_rejects_missing_known_definition(oda_tool_definitions):
    from src.oda_tools import create_oda_tool_registry

    definitions = [
        definition
        for definition in oda_tool_definitions
        if definition["name"] != "manipulate_cart"
    ]

    with pytest.raises(ValueError, match="Missing Oda tool definition: manipulate_cart"):
        create_oda_tool_registry(client=object(), tool_definitions=definitions)


def test_oda_tool_registry_ignores_unknown_definitions(oda_tool_definitions):
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS
    from src.oda_tools import create_oda_tool_registry

    definitions = oda_tool_definitions + [{
        "name": "unknown_future_oda_tool",
        "description": "Unclassified.",
        "input_schema": {"type": "object", "properties": {}},
    }]
    registry = create_oda_tool_registry(client=object(), tool_definitions=definitions)

    assert set(registry.names()) == ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_oda_registry_preserves_norwegian_characters(
    oda_tool_definitions,
    anyio_backend,
):
    from src.oda_tools import create_oda_tool_registry

    calls = []

    class FakeOdaClient:
        async def call_tool(self, name, arguments):
            calls.append((name, arguments))
            return {"result": []}

    product_search = next(
        definition for definition in oda_tool_definitions
        if definition["name"] == "product_search"
    )
    product_search["input_schema"]["properties"].update({
        "page": {"type": "integer"},
        "size": {"type": "integer"},
    })
    registry = create_oda_tool_registry(
        client=FakeOdaClient(),
        tool_definitions=oda_tool_definitions,
    )

    await registry.execute(
        "product_search",
        {"queries": ["brød"], "page": 1, "size": 3},
    )

    assert calls == [
        ("product_search", {"queries": ["brød"], "page": 1, "size": 3})
    ]


@pytest.mark.anyio
async def test_oda_tool_registry_executes_read_only_through_policy(monkeypatch, oda_tool_definitions):
    import src.oda_tools as module

    calls = []
    client = object()

    async def fake_execute(**kwargs):
        calls.append(kwargs)
        return {"products": []}

    monkeypatch.setattr(module, "execute_oda_tool", fake_execute)
    registry = module.create_oda_tool_registry(client=client, tool_definitions=oda_tool_definitions)

    assert await registry.execute("product_search", {"queries": ["milk"]}) == {"products": []}
    assert calls == [{
        "client": client,
        "tool_name": "product_search",
        "arguments": {"queries": ["milk"]},
        "allow_write": True,
    }]


@pytest.mark.anyio
async def test_oda_tool_registry_arguments_cannot_override_handler_tool(monkeypatch, oda_tool_definitions):
    import src.oda_tools as module

    calls = []

    async def fake_execute(**kwargs):
        calls.append(kwargs)
        return {}

    product = next(item for item in oda_tool_definitions if item["name"] == "product_search")
    product["input_schema"]["properties"]["_tool_name"] = {"type": "string"}
    monkeypatch.setattr(module, "execute_oda_tool", fake_execute)
    registry = module.create_oda_tool_registry(client=object(), tool_definitions=oda_tool_definitions)

    await registry.execute(
        "product_search",
        {"queries": ["milk"], "_tool_name": "manipulate_cart"},
    )

    assert calls[0]["tool_name"] == "product_search"
    assert calls[0]["arguments"]["_tool_name"] == "manipulate_cart"


@pytest.mark.anyio
async def test_oda_tool_registry_requires_write_approval_before_policy(monkeypatch, oda_tool_definitions):
    import src.oda_tools as module
    from src.tools.registry import ToolRegistryError

    calls = []
    client = object()

    async def fake_execute(**kwargs):
        calls.append(kwargs)
        return {"updated": True}

    monkeypatch.setattr(module, "execute_oda_tool", fake_execute)
    registry = module.create_oda_tool_registry(client=client, tool_definitions=oda_tool_definitions)

    with pytest.raises(ToolRegistryError, match="write approval"):
        await registry.execute("manipulate_cart", {})
    assert calls == []

    assert await registry.execute("manipulate_cart", {}, allow_write=True) == {"updated": True}
    assert calls == [{
        "client": client,
        "tool_name": "manipulate_cart",
        "arguments": {},
        "allow_write": True,
    }]


@pytest.mark.anyio
async def test_oda_tool_registry_blocks_cart_with_schema_without_approval():
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS
    from src.oda_tools import create_oda_tool_registry
    from src.tools.registry import ToolRegistryError

    cart_schema = {
        "type": "object",
        "properties": {
            "operations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "productId": {"type": "string"},
                        "quantity": {"type": "integer"},
                    },
                    "required": ["quantity"],
                },
            },
        },
        "required": ["operations"],
        "additionalProperties": False,
    }

    class FakeOdaClient:
        async def call_tool(self, name, arguments):
            raise AssertionError("Write tool must not execute without approval")

    definitions = [
        {
            "name": name,
            "description": "Synthetic test definition.",
            "input_schema": cart_schema if name == "manipulate_cart" else {
                "type": "object",
                "properties": {},
            },
        }
        for name in sorted(ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS)
    ]
    registry = create_oda_tool_registry(
        client=FakeOdaClient(),
        tool_definitions=definitions,
    )

    cart = registry.get("manipulate_cart")
    assert cart.read_only is False
    assert cart.parameters == cart_schema

    with pytest.raises(ToolRegistryError, match="write approval"):
        await registry.execute(
            "manipulate_cart",
            {"operations": [{"productId": "test-product", "quantity": 1}]},
            allow_write=False,
        )


@pytest.mark.anyio
async def test_oda_registry_blocks_cart_write_before_client_call():
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS
    from src.oda_tools import create_oda_tool_registry
    from src.tools.registry import ToolRegistryError

    calls = []

    class FakeOdaClient:
        async def call_tool(self, name, arguments):
            calls.append((name, arguments))
            return {"cart": {}}

    tool_definitions = [{
        "name": "manipulate_cart",
        "description": "Modify the Oda shopping cart.",
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "operations": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "quantity": {"type": "integer"},
                            "productId": {
                                "anyOf": [{"type": "integer"}, {"type": "null"}],
                            },
                        },
                        "required": ["quantity"],
                    },
                },
            },
            "required": ["operations"],
        },
    }]

    supplied_names = {definition["name"] for definition in tool_definitions}
    for tool_name in sorted(ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS):
        if tool_name in supplied_names:
            continue
        tool_definitions.append({
            "name": tool_name,
            "description": f"Fake definition for {tool_name}.",
            "input_schema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {},
            },
        })

    registry = create_oda_tool_registry(
        client=FakeOdaClient(),
        tool_definitions=tool_definitions,
    )

    with pytest.raises(ToolRegistryError, match="write approval"):
        await registry.execute(
            "manipulate_cart",
            {"operations": [{"quantity": 1, "productId": 123}]},
            allow_write=False,
        )

    assert calls == []


@pytest.mark.anyio
async def test_oda_registry_allows_cart_write_with_approval():
    from src.oda_mcp import ODA_READ_ONLY_TOOLS, ODA_WRITE_TOOLS
    from src.oda_tools import create_oda_tool_registry

    calls = []

    class FakeOdaClient:
        async def call_tool(self, name, arguments):
            calls.append((name, arguments))
            return {"cart": {"updated": True}}

    manipulate_cart_schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "operations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "quantity": {"type": "integer"},
                        "productId": {
                            "anyOf": [{"type": "integer"}, {"type": "null"}],
                        },
                    },
                    "required": ["quantity"],
                },
            },
            "intent": {"type": "string", "maxLength": 300},
        },
        "required": ["operations"],
    }

    tool_definitions = []
    for tool_name in sorted(ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS):
        schema = (
            manipulate_cart_schema
            if tool_name == "manipulate_cart"
            else {
                "type": "object",
                "additionalProperties": False,
                "properties": {},
            }
        )
        tool_definitions.append({
            "name": tool_name,
            "description": f"Fake definition for {tool_name}.",
            "input_schema": schema,
        })

    registry = create_oda_tool_registry(
        client=FakeOdaClient(),
        tool_definitions=tool_definitions,
    )
    arguments = {
        "operations": [{"quantity": 1, "productId": 123}],
        "intent": "wants to add a test product",
    }

    result = await registry.execute(
        "manipulate_cart",
        arguments,
        allow_write=True,
    )

    assert calls == [("manipulate_cart", arguments)]
    assert result == {"cart": {"updated": True}}


@pytest.mark.anyio
async def test_oda_tool_runtime_builds_registry_and_closes_resources(oda_tool_definitions):
    from src.oda_tools import OdaToolRuntime

    events = []

    class FakeCallbackServer:
        async def start(self):
            events.append("server.start")

        async def stop(self):
            events.append("server.stop")

    class FakeOdaClient:
        async def __aenter__(self):
            events.append("client.enter")
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            events.append("client.exit")

        async def list_tool_definitions(self):
            events.append("client.list_tool_definitions")
            return oda_tool_definitions

        async def call_tool(self, name, arguments):
            raise AssertionError("Registry construction must not execute tools")

    runtime = OdaToolRuntime(
        callback_server=FakeCallbackServer(),
        oauth_client=FakeOdaClient(),
    )

    async with runtime as active:
        assert len(active.registry.names()) == 25
        assert sum(active.registry.get(name).read_only for name in active.registry.names()) == 18
        assert events == [
            "server.start",
            "client.enter",
            "client.list_tool_definitions",
        ]

    assert events == [
        "server.start",
        "client.enter",
        "client.list_tool_definitions",
        "client.exit",
        "server.stop",
    ]


@pytest.mark.anyio
async def test_oda_tool_runtime_passes_requested_products_to_registry(oda_tool_definitions):
    from src.oda_tools import create_live_oda_tool_runtime

    calls = []

    class FakeCallbackServer:
        async def start(self):
            pass

        async def stop(self):
            pass

    class FakeOdaClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            pass

        async def list_tool_definitions(self):
            return oda_tool_definitions

        async def call_tool(self, name, arguments):
            calls.append((name, arguments))
            return {"products": []}

    runtime = create_live_oda_tool_runtime(
        flow_factory=lambda: {
            "callback_server": FakeCallbackServer(),
            "oauth_client": FakeOdaClient(),
        },
        requested_products=["melk"],
    )

    async with runtime as active:
        await active.registry.execute("product_search", {"queries": ["milk"]})

    assert calls == [("product_search", {"queries": ["melk"]})]


@pytest.mark.anyio
async def test_oda_tool_runtime_registry_cannot_execute_after_exit(oda_tool_definitions):
    from src.oda_tools import OdaToolRuntime

    calls = []

    class FakeCallbackServer:
        async def start(self):
            pass

        async def stop(self):
            pass

    class FakeOdaClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            pass

        async def list_tool_definitions(self):
            return oda_tool_definitions

        async def call_tool(self, name, arguments):
            calls.append((name, arguments))
            return {"products": []}

    runtime = OdaToolRuntime(
        callback_server=FakeCallbackServer(),
        oauth_client=FakeOdaClient(),
    )

    async with runtime:
        registry = runtime.registry

    with pytest.raises(RuntimeError, match="not active"):
        await registry.execute("product_search", {"queries": ["milk"]})
    assert calls == []

    async with runtime:
        with pytest.raises(RuntimeError, match="not active"):
            await registry.execute("product_search", {"queries": ["milk"]})
        assert await runtime.registry.execute(
            "product_search", {"queries": ["milk"]}
        ) == {"products": []}

    assert calls == [("product_search", {"queries": ["milk"]})]


@pytest.mark.anyio
@pytest.mark.parametrize("fail_metadata", [False, True])
async def test_oda_tool_runtime_cleans_up_failed_start(oda_tool_definitions, fail_metadata):
    from src.oda_tools import OdaToolRuntime

    events = []

    class FakeCallbackServer:
        async def start(self):
            events.append("server.start")

        async def stop(self):
            events.append("server.stop")

    class FakeOdaClient:
        async def __aenter__(self):
            events.append("client.enter")
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            events.append("client.exit")
            return True

        async def list_tool_definitions(self):
            if fail_metadata:
                raise RuntimeError("metadata failed")
            return [
                definition
                for definition in oda_tool_definitions
                if definition["name"] != "manipulate_cart"
            ]

    runtime = OdaToolRuntime(
        callback_server=FakeCallbackServer(),
        oauth_client=FakeOdaClient(),
    )

    expected_error = RuntimeError if fail_metadata else ValueError
    with pytest.raises(expected_error):
        async with runtime:
            pytest.fail("Startup should fail")

    assert events == ["server.start", "client.enter", "client.exit", "server.stop"]


@pytest.mark.anyio
async def test_oda_tool_runtime_stops_server_if_client_connect_fails():
    from src.oda_tools import OdaToolRuntime

    events = []

    class FakeCallbackServer:
        async def start(self):
            events.append("server.start")

        async def stop(self):
            events.append("server.stop")

    class FakeOdaClient:
        async def __aenter__(self):
            events.append("client.enter")
            raise RuntimeError("connection failed")

        async def __aexit__(self, exc_type, exc_value, traceback):
            events.append("client.exit")

    runtime = OdaToolRuntime(
        callback_server=FakeCallbackServer(),
        oauth_client=FakeOdaClient(),
    )

    with pytest.raises(RuntimeError, match="connection failed"):
        async with runtime:
            pytest.fail("Connection should fail")

    assert events == ["server.start", "client.enter", "server.stop"]


@pytest.mark.anyio
async def test_oda_tool_runtime_stops_server_if_client_close_fails(oda_tool_definitions):
    from src.oda_tools import OdaToolRuntime

    events = []

    class FakeCallbackServer:
        async def start(self):
            events.append("server.start")

        async def stop(self):
            events.append("server.stop")

    class FakeOdaClient:
        async def __aenter__(self):
            events.append("client.enter")
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            events.append("client.exit")
            raise RuntimeError("close failed")

        async def list_tool_definitions(self):
            return oda_tool_definitions

        async def call_tool(self, name, arguments):
            pytest.fail("Closed client must not be called")

    runtime = OdaToolRuntime(
        callback_server=FakeCallbackServer(),
        oauth_client=FakeOdaClient(),
    )

    with pytest.raises(RuntimeError, match="close failed"):
        async with runtime:
            registry = runtime.registry

    assert events == ["server.start", "client.enter", "client.exit", "server.stop"]
    with pytest.raises(RuntimeError, match="not active"):
        await registry.execute("product_search", {"queries": ["milk"]})


def test_create_live_oda_tool_runtime_uses_injected_flow():
    from src.oda_tools import OdaToolRuntime, create_live_oda_tool_runtime

    callback_server = object()
    oauth_client = object()
    calls = []

    def fake_flow_factory():
        calls.append("create")
        return {
            "callback_server": callback_server,
            "oauth_client": oauth_client,
        }

    runtime = create_live_oda_tool_runtime(flow_factory=fake_flow_factory)

    assert isinstance(runtime, OdaToolRuntime)
    assert runtime.callback_server is callback_server
    assert runtime.oauth_client is oauth_client
    assert calls == ["create"]


def test_create_live_oda_tool_runtime_uses_default_flow(monkeypatch):
    import src.oda_mcp as module
    from src.oda_tools import create_live_oda_tool_runtime

    callback_server = object()
    oauth_client = object()
    monkeypatch.setattr(
        module,
        "create_oda_read_only_oauth_flow",
        lambda: {"callback_server": callback_server, "oauth_client": oauth_client},
    )

    runtime = create_live_oda_tool_runtime()

    assert runtime.callback_server is callback_server
    assert runtime.oauth_client is oauth_client
