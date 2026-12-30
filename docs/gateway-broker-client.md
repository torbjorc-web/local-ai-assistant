# Local AI gateway-broker client

`src.gateway_broker_client.GatewayBrokerClient` connects only to the local
Unix socket `/run/aigw-gateway-broker/broker.sock`. Its fixed methods are
`synthetic_health()` and `public_search(query)`. There is no generic operation,
URL, address, HTTP method, or direct-network interface.

The GitHub method sends
`{"operation_id":"github.public_search","query":"..."}` as one
newline-terminated request. It accepts a query of 1–200 characters, rejects
blank/control-character input, and validates the bounded broker response
including GitHub issue/PR URL shape and response fields. The broker owns
outbound HTTPS, fixed destination/IP policy, redirects policy, and upstream
response validation. Local AI does not make GitHub HTTP requests.

The authenticated API exposes `POST /gateway-broker/github/public-search`
with JSON `{"query":"..."}`. It uses Local AI's existing `session` cookie and
trusted-Origin checks. The route is disabled unless
`LOCAL_AI_GATEWAY_BROKER_ENABLED=true` is explicitly set; missing or invalid
values leave it disabled. Broker errors, timeouts, missing sockets, denied
socket permissions, and invalid responses return controlled HTTP 503 errors.
No failure path falls back to SearXNG, another service, or direct networking.

`compose.yaml` adds only the canonical socket file to the `assistant`
container and the broker-client supplementary group (`12003`). It does not
mount the containing host directory or grant the JobAgent container socket
access. The socket mount remains present when the feature flag is off, but the
API does not instantiate the client in that state.

Tests use local Unix sockets and mocks; they do not contact GitHub. See
[`gateway-runtime-validation.md`](./gateway-runtime-validation.md) for the
separately approved Docker and live-test procedure.
