import asyncio
import json
import math
import os
import time
import webbrowser
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Protocol, runtime_checkable

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from mcp import Client
from mcp.client.auth import AuthorizationCodeResult, OAuthClientProvider
from mcp.client.streamable_http import (
    create_mcp_http_client,
    streamable_http_client,
)
from mcp.shared.auth import (
    OAuthClientInformationFull,
    OAuthClientMetadata,
    OAuthToken,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ODA_OAUTH_STORAGE_PATH = (
    PROJECT_ROOT / "data" / "secrets" / "oda-oauth.json"
)

ODA_OAUTH_CALLBACK_HOST = "127.0.0.1"
ODA_OAUTH_CALLBACK_PORT = 8766
ODA_OAUTH_CALLBACK_PATH = "/callback"
ODA_OAUTH_CALLBACK_URL = (
    f"http://{ODA_OAUTH_CALLBACK_HOST}:"
    f"{ODA_OAUTH_CALLBACK_PORT}"
    f"{ODA_OAUTH_CALLBACK_PATH}"
)
ODA_MCP_SERVER_URL = "https://oda.com/mcp"

ODA_TOOL_READ_ONLY = "read_only"
ODA_TOOL_WRITE_REQUIRES_APPROVAL = "write_requires_approval"

ODA_READ_ONLY_TOOLS = {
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

ODA_WRITE_TOOLS = {
    "manipulate_cart",
    "clear_cart",
    "feedback",
    "select_delivery_slot",
    "create_product_list",
    "manipulate_product_list",
    "delete_product_list",
}


def classify_oda_tool(tool_name: str) -> str:
    if tool_name in ODA_READ_ONLY_TOOLS:
        return ODA_TOOL_READ_ONLY

    if tool_name in ODA_WRITE_TOOLS:
        return ODA_TOOL_WRITE_REQUIRES_APPROVAL

    raise ValueError(f"Unclassified Oda tool: {tool_name}")


async def execute_oda_tool(
    *,
    client,
    tool_name: str,
    arguments: dict,
    allow_write: bool = False,
):
    classification = classify_oda_tool(tool_name)

    if (
        classification == ODA_TOOL_WRITE_REQUIRES_APPROVAL
        and not allow_write
    ):
        raise PermissionError("Oda write tool requires write approval")

    return await client.call_tool(
        tool_name,
        arguments,
    )


def get_oda_oauth_storage_path() -> Path:
    configured_path = os.environ.get(
        "ODA_OAUTH_STORAGE_PATH"
    )

    if configured_path:
        return Path(configured_path)

    return DEFAULT_ODA_OAUTH_STORAGE_PATH


class OdaOAuthRedirectHandler:
    def __init__(
        self,
        *,
        browser_open=webbrowser.open,
    ):
        self.browser_open = browser_open

    async def __call__(
        self,
        authorization_url: str,
    ) -> None:
        opened = self.browser_open(
            authorization_url
        )

        if not opened:
            raise RuntimeError(
                "Could not open OAuth authorization URL "
                "in the default browser"
            )


class OdaOAuthCallbackHandler:
    def __init__(self):
        self._event = asyncio.Event()
        self._result = None
        self._error = None

    def receive(
        self,
        *,
        code: str,
        state: str,
    ) -> None:
        self._result = AuthorizationCodeResult(
            code=code,
            state=state,
        )
        self._event.set()

    def receive_error(
        self,
        *,
        error: str,
    ) -> None:
        self._error = RuntimeError("OAuth authorization failed")
        self._event.set()

    async def __call__(self):
        await self._event.wait()
        if self._error is not None:
            raise self._error
        return self._result


class OdaOAuthCallbackServer:
    def __init__(
        self,
        *,
        server,
    ):
        self.server = server
        self._serve_task = None

    async def start(self) -> None:
        if self._serve_task is not None:
            return

        self._serve_task = asyncio.create_task(
            self.server.serve()
        )

        try:
            while not self.server.started:
                if self._serve_task.done():
                    await self._serve_task
                    raise RuntimeError("Callback server stopped before starting.")

                await asyncio.sleep(0)
        except BaseException:
            self._serve_task.cancel()
            await asyncio.gather(self._serve_task, return_exceptions=True)
            self._serve_task = None
            raise

    async def stop(self) -> None:
        if self._serve_task is None:
            return

        self.server.should_exit = True

        try:
            await self._serve_task
        finally:
            self._serve_task = None


def create_oda_oauth_callback_server(
    *,
    callback_handler,
    server_factory,
    port: int = ODA_OAUTH_CALLBACK_PORT,
    callback_path: str = ODA_OAUTH_CALLBACK_PATH,
):
    return server_factory(
        host=ODA_OAUTH_CALLBACK_HOST,
        port=port,
        callback_path=callback_path,
        callback_handler=callback_handler,
    )


def handle_oda_oauth_callback(
    *,
    query: dict,
    callback_handler,
) -> dict:
    if "error" in query:
        callback_handler.receive_error(error=query["error"])
        return {
            "status": 400,
            "message": "Authorization failed.",
        }

    code = query.get("code")
    state = query.get("state")

    if not code:
        return {
            "status": 400,
            "message": "Authorization code is missing.",
        }

    if not state:
        return {
            "status": 400,
            "message": "Authorization state is missing.",
        }

    callback_handler.receive(
        code=code,
        state=state,
    )

    return {
        "status": 200,
        "message": (
            "Authorization completed. "
            "You can close this window."
        ),
    }


def create_oda_oauth_callback_app(
    *,
    callback_handler,
) -> FastAPI:
    app = FastAPI()

    @app.get(ODA_OAUTH_CALLBACK_PATH)
    async def oauth_callback(
        request: Request,
    ):
        result = handle_oda_oauth_callback(
            query=dict(request.query_params),
            callback_handler=callback_handler,
        )

        return PlainTextResponse(
            result["message"],
            status_code=result["status"],
        )

    return app


def create_oda_oauth_uvicorn_server(
    *,
    callback_handler,
    config_factory=uvicorn.Config,
    server_factory=uvicorn.Server,
):
    app = create_oda_oauth_callback_app(
        callback_handler=callback_handler,
    )

    config = config_factory(
        app,
        host=ODA_OAUTH_CALLBACK_HOST,
        port=ODA_OAUTH_CALLBACK_PORT,
        access_log=False,
    )

    return server_factory(
        config
    )


class FileTokenStorage:
    def __init__(
        self,
        *,
        path: Path,
    ):
        self.path = Path(path)

    def _read_data(self) -> dict:
        if not self.path.exists():
            return {}

        with self.path.open(
            "r",
            encoding="utf-8",
        ) as file:
            return json.load(file)

    def _write_data(self, data: dict) -> None:
        self.path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        with self.path.open(
            "w",
            encoding="utf-8",
        ) as file:
            json.dump(
                data,
                file,
                ensure_ascii=False,
                indent=2,
            )

    async def get_tokens(self):
        data = self._read_data()
        tokens = data.get("tokens")

        if tokens is None:
            return None

        return OAuthToken.model_validate(
            tokens
        )

    async def set_tokens(self, tokens):
        data = self._read_data()

        data["tokens"] = tokens.model_dump(
            mode="json",
            exclude_none=True,
        )
        data["token_expires_at"] = (
            time.time() + tokens.expires_in
            if tokens.expires_in is not None
            else None
        )

        self._write_data(data)

    async def get_token_expiry(self):
        expiry = self._read_data().get("token_expires_at")
        if expiry is None:
            return None
        if (
            isinstance(expiry, bool)
            or not isinstance(expiry, (int, float))
            or not math.isfinite(expiry)
            or expiry <= 0
        ):
            raise ValueError("Invalid stored OAuth token expiry")
        return expiry

    async def get_client_info(self):
        data = self._read_data()
        client_info = data.get("client_info")

        if client_info is None:
            return None

        return OAuthClientInformationFull.model_validate(
            client_info
        )

    async def set_client_info(
        self,
        client_info,
    ):
        data = self._read_data()

        data["client_info"] = client_info.model_dump(
            mode="json",
            exclude_none=True,
        )

        self._write_data(data)


class OdaMcpClient:
    def __init__(
        self,
        *,
        client,
        http_client=None,
    ):
        self.client = client
        self._http_client = http_client

    async def __aenter__(self):
        async with AsyncExitStack() as stack:
            if self._http_client is not None:
                await stack.enter_async_context(self._http_client)
            await stack.enter_async_context(self.client)
            self._exit_stack = stack.pop_all()
        return self

    async def __aexit__(
        self,
        exc_type,
        exc_value,
        traceback,
    ):
        return await self._exit_stack.__aexit__(
            exc_type,
            exc_value,
            traceback,
        )

    async def list_tools(self) -> list[str]:
        result = await self.client.list_tools()

        return [
            tool.name
            for tool in result.tools
        ]

    async def list_tool_definitions(self) -> list[dict]:
        result = await self.client.list_tools()

        return [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.input_schema,
            }
            for tool in result.tools
        ]

    async def call_tool(
        self,
        name: str,
        arguments: dict,
    ) -> dict:
        result = await self.client.call_tool(
            name,
            arguments,
        )

        return result.structured_content


def create_oda_mcp_client(
    *,
    server_url: str = "https://oda.com/mcp",
    client_factory=None,
) -> OdaMcpClient:
    if client_factory is None:
        client_factory = Client

    client = client_factory(
        server_url
    )

    return OdaMcpClient(
        client=client,
    )


@runtime_checkable
class _TokenExpiryStorage(Protocol):
    async def get_token_expiry(self) -> float | None: ...


class OdaOAuthClientProvider(OAuthClientProvider):
    async def _initialize(self) -> None:
        self.context.current_tokens = await self.context.storage.get_tokens()
        self.context.client_info = await self.context.storage.get_client_info()
        if self.context.current_tokens is not None:
            storage = self.context.storage
            expiry = (
                await storage.get_token_expiry()
                if isinstance(storage, _TokenExpiryStorage)
                else None
            )
            # Unknown expiry must not make an old access token appear valid.
            self.context.token_expiry_time = expiry if expiry is not None else 1.0
        else:
            self.context.token_expiry_time = None
        self._initialized = True

    async def _refresh_token(self):
        request = await super()._refresh_token()
        if self.context.server_url == ODA_MCP_SERVER_URL and self.context.oauth_metadata is None:
            # Oda's published token endpoint differs from the SDK's /token fallback.
            request.url = request.url.copy_with(path="/o/token/")
        return request


def create_oda_oauth_provider(
    *,
    storage,
    callback_url: str,
    redirect_handler,
    callback_handler,
    server_url: str = ODA_MCP_SERVER_URL,
    provider_factory=OdaOAuthClientProvider,
):
    client_metadata = OAuthClientMetadata(
        redirect_uris=[
            callback_url,
        ],
        scope="mcp",
    )

    return provider_factory(
        server_url,
        client_metadata,
        storage,
        redirect_handler=redirect_handler,
        callback_handler=callback_handler,
    )


def create_oda_authenticated_client(
    *,
    oauth_provider,
    server_url: str = "https://oda.com/mcp",
    http_client_factory=create_mcp_http_client,
    transport_factory=streamable_http_client,
    mcp_client_factory=Client,
) -> OdaMcpClient:
    http_client = http_client_factory(
        auth=oauth_provider,
    )

    transport = transport_factory(
        server_url,
        http_client=http_client,
    )

    client = mcp_client_factory(
        transport,
    )

    return OdaMcpClient(
        client=client,
        http_client=http_client,
    )


async def list_oda_tools_with_oauth(
    *,
    callback_server,
    oauth_client,
) -> list[str]:
    await callback_server.start()

    try:
        async with oauth_client as connected_client:
            return await connected_client.list_tools()
    finally:
        await callback_server.stop()


def create_oda_read_only_oauth_flow(
    *,
    storage_path=None,
):
    if storage_path is None:
        storage_path = get_oda_oauth_storage_path()

    storage = FileTokenStorage(path=storage_path)
    callback_handler = OdaOAuthCallbackHandler()
    redirect_handler = OdaOAuthRedirectHandler()
    oauth_provider = create_oda_oauth_provider(
        storage=storage,
        callback_url=ODA_OAUTH_CALLBACK_URL,
        redirect_handler=redirect_handler,
        callback_handler=callback_handler,
    )
    oauth_client = create_oda_authenticated_client(
        oauth_provider=oauth_provider,
    )
    uvicorn_server = create_oda_oauth_uvicorn_server(
        callback_handler=callback_handler,
    )
    callback_server = OdaOAuthCallbackServer(
        server=uvicorn_server,
    )

    return {
        "callback_server": callback_server,
        "oauth_client": oauth_client,
    }


async def list_oda_tools() -> list[str]:
    flow = create_oda_read_only_oauth_flow()
    return await list_oda_tools_with_oauth(
        callback_server=flow["callback_server"],
        oauth_client=flow["oauth_client"],
    )


async def list_oda_tool_definitions() -> list[dict]:
    flow = create_oda_read_only_oauth_flow()
    await flow["callback_server"].start()

    try:
        async with flow["oauth_client"] as client:
            return await client.list_tool_definitions()
    finally:
        await flow["callback_server"].stop()
