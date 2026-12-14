from __future__ import annotations

from contextlib import AsyncExitStack

from src.oda_mcp import (
    ODA_READ_ONLY_TOOLS,
    ODA_TOOL_READ_ONLY,
    ODA_WRITE_TOOLS,
    classify_oda_tool,
    execute_oda_tool,
)
from src.tools.registry import ToolArgumentsError, ToolDefinition, ToolRegistry


class _ActiveOdaClient:
    def __init__(self, *, runtime: OdaToolRuntime):
        self.runtime = runtime

    async def call_tool(self, name, arguments):
        if (
            not self.runtime._active
            or self.runtime._active_client is not self
            or self.runtime._connected_client is None
        ):
            raise RuntimeError("Oda tool runtime is not active")

        return await self.runtime._connected_client.call_tool(name, arguments)


class OdaToolRuntime:
    def __init__(self, *, callback_server, oauth_client, requested_products=None):
        self.callback_server = callback_server
        self.oauth_client = oauth_client
        self.requested_products = requested_products
        self._registry: ToolRegistry | None = None
        self._connected_client = None
        self._active_client: _ActiveOdaClient | None = None
        self._exit_stack: AsyncExitStack | None = None
        self._active = False
        self._entering = False

    @property
    def registry(self) -> ToolRegistry:
        if self._registry is None:
            raise RuntimeError("Oda tool runtime is not active")
        return self._registry

    async def __aenter__(self):
        if self._entering or self._exit_stack is not None:
            raise RuntimeError("Oda tool runtime is already active")

        self._entering = True
        stack = AsyncExitStack()
        try:
            await self.callback_server.start()
            stack.push_async_callback(self.callback_server.stop)
            self._connected_client = await stack.enter_async_context(self.oauth_client)
            tool_definitions = await self._connected_client.list_tool_definitions()
            self._active_client = _ActiveOdaClient(runtime=self)
            self._active = True
            self._registry = create_oda_tool_registry(
                client=self._active_client,
                tool_definitions=tool_definitions,
                requested_products=self.requested_products,
            )
            self._exit_stack = stack.pop_all()
            return self
        except BaseException as exc:
            self._active = False
            self._active_client = None
            self._connected_client = None
            self._registry = None
            await stack.__aexit__(type(exc), exc, exc.__traceback__)
            raise
        finally:
            self._entering = False

    async def __aexit__(self, exc_type, exc_value, traceback):
        if self._exit_stack is None:
            raise RuntimeError("Oda tool runtime is not active")

        self._active = False
        self._active_client = None
        self._registry = None
        try:
            return await self._exit_stack.__aexit__(exc_type, exc_value, traceback)
        finally:
            self._connected_client = None
            self._exit_stack = None


def create_live_oda_tool_runtime(
    *, flow_factory=None, requested_products=None,
) -> OdaToolRuntime:
    if flow_factory is None:
        from src.oda_mcp import create_oda_read_only_oauth_flow

        flow_factory = create_oda_read_only_oauth_flow

    flow = flow_factory()
    return OdaToolRuntime(
        callback_server=flow["callback_server"],
        oauth_client=flow["oauth_client"],
        requested_products=requested_products,
    )


def create_oda_tool_registry(
    *,
    client,
    tool_definitions,
    requested_products=None,
) -> ToolRegistry:
    registry = ToolRegistry()
    definitions_by_name = {
        definition["name"]: definition
        for definition in tool_definitions
    }

    def create_handler(tool_name):
        async def handler(**arguments):
            if tool_name == "product_search":
                queries = arguments.get("queries")
                if isinstance(queries, list):
                    filtered_queries = [
                        query
                        for query in queries
                        if str(query).strip().casefold() != "oda"
                    ]
                    if requested_products:
                        filtered_queries = list(requested_products)
                    if queries and not filtered_queries:
                        raise ToolArgumentsError(
                            "product_search requires a product query."
                        )
                    arguments["queries"] = filtered_queries

            return await execute_oda_tool(
                client=client,
                tool_name=tool_name,
                arguments=arguments,
                allow_write=True,
            )

        return handler

    known_tools = ODA_READ_ONLY_TOOLS | ODA_WRITE_TOOLS
    for tool_name in sorted(known_tools):
        definition = definitions_by_name.get(tool_name)
        if definition is None:
            raise ValueError(f"Missing Oda tool definition: {tool_name}")

        classification = classify_oda_tool(tool_name)
        registry.register(
            ToolDefinition(
                name=tool_name,
                description=definition["description"],
                parameters=definition["input_schema"],
                handler=create_handler(tool_name),
                read_only=classification == ODA_TOOL_READ_ONLY,
            )
        )

    return registry
