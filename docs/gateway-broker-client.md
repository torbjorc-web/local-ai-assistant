# Local AI gateway-broker client

`src.gateway_broker_client.GatewayBrokerClient` is a standalone adapter for
the local gateway broker. Its only request method is `synthetic_health()`;
clients cannot provide operation IDs, URLs, addresses, search text, or HTTP
methods.

The adapter connects to
`/run/aigw-gateway-broker/broker.sock` over AF_UNIX and sends exactly:

```json
{"operation_id":"synthetic.health"}
```

The request is newline-terminated. The client accepts only the broker's
newline-terminated `{"ok":true,"result":{"healthy":<bool>}}` response or a
bounded uppercase broker error code. It enforces a two-second default
deadline, a maximum response body of 1024 bytes, strict JSON/schema checks,
and one response per connection. Broker errors, timeouts, unavailable
sockets, and malformed responses raise `GatewayBrokerError`; there is no
fallback to direct networking, SearXNG, Oda, or Ollama.

The authenticated API exposes this operation at
`GET /gateway-broker/synthetic-health`. It is disabled unless
`LOCAL_AI_GATEWAY_BROKER_ENABLED=true` is explicitly set; missing or invalid
values leave it disabled. When disabled, the endpoint returns HTTP 503 with
`status: "disabled"` and does not create a broker client. When enabled, broker
failures return HTTP 503 with `status: "error"` and a bounded error code.
There is no fallback to direct networking, SearXNG, Oda, or Ollama.

This endpoint does not alter or invoke the existing assistant, JobAgent,
search, or Oda flows. Ollama communication remains separate and unchanged.

Before runtime integration, install the broker and socket permissions
separately, then verify the Local AI process's `SO_PEERCRED` UID/GID is
`10001:10001` and that its supplemental group grants access to the socket
(`GID 12003`). Gateway mTLS certificates and the gateway's client/operation
allowlists also remain separate prerequisites. The protocol contract is
documented in the gateway repository's
`docs/gateway-broker-implementation.md`.
