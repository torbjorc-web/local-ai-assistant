# Gateway runtime validation plan

This procedure is a plan only. Do not execute it until separately approved.
It assumes Docker Compose runs on the Linux host where the broker socket is
`/run/aigw-gateway-broker/broker.sock`, Local AI listens on
`127.0.0.1:8000`, and the existing authentication session is configured.

## 1. Preflight and build

```sh
test -S /run/aigw-gateway-broker/broker.sock
docker compose config --quiet
docker compose build assistant
```

Expected: the socket exists; Compose validates; the assistant image builds.
The resolved configuration must show the exact socket file source and target,
only on `assistant`, `read_only: false`, `create_host_path: false`, and
supplementary group `12003`. The broker directory itself must not be mounted.
The feature flag must resolve to `false` unless step 3 is explicitly
authorized.

Stop if the socket is missing, Compose reports an unexpected mount/group or
cannot resolve required configuration, or the build requires unapproved
package/network changes. No broker or gateway service is restarted here.

## 2. Start Local AI with the feature disabled

```sh
docker compose up -d --no-deps assistant
docker compose ps assistant
docker compose logs --tail=50 assistant
```

Expected: only the assistant container is started/recreated; it becomes
healthy/responds as it did before, and the gateway feature remains disabled.
Do not continue if existing Local AI behavior regresses or startup logs expose
credentials. Do not print or share environment values containing secrets.

Check the socket from inside the container:

```sh
docker compose exec -T assistant python -c \
  'import os,stat; p="/run/aigw-gateway-broker/broker.sock"; s=os.stat(p); assert stat.S_ISSOCK(s.st_mode); assert os.access(p,os.W_OK); print("socket present and connect permission available")'
```

Expected: the command succeeds and reports the socket is present and
connectable by the assistant's effective identity. The broker still enforces
the peer UID/GID; group access alone does not grant broker authorization.

## 3. Enable and verify the authenticated route

Only after explicit approval to enable the broker feature:

```sh
LOCAL_AI_GATEWAY_BROKER_ENABLED=true docker compose up -d --no-deps assistant
docker compose exec -T assistant python -c \
  'import os; assert os.environ.get("LOCAL_AI_GATEWAY_BROKER_ENABLED") == "true"; print("feature enabled")'
```

Expected: the running assistant has the flag set to `true`. Obtain the existing
Local AI session cookie through the normal login flow; do not create a new
authentication mechanism or put the password/cookie in shell history. Use the
exact trusted Origin already configured for this Local AI instance:

```sh
curl --fail-with-body --silent --show-error \
  -X POST 'http://127.0.0.1:8000/gateway-broker/github/public-search' \
  -H 'Content-Type: application/json' \
  -H 'Origin: <EXACT_CONFIGURED_TRUSTED_ORIGIN>' \
  -b '<PATH_TO_EXISTING_COOKIE_JAR>' \
  --data '{"query":"language:python is:issue"}'
```

The cookie jar must be a protected Netscape-format file (mode `0600`); do not
put a session token in the command line. Replace both placeholders before
running. Expected: HTTP 200 with `operation_id` equal to
`github.public_search`, a nonnegative `total_count`, and at most five validated
items. An unauthenticated request must return HTTP 401 and make no broker
request.

The single live request contacts GitHub through the gateway and sends the
search text externally. Do not use private or sensitive search terms.

## Stop criteria and recovery

Stop immediately on any unexpected host/socket path, permission error,
unauthenticated success, unbounded/unexpected response, API 5xx, or sign of
direct networking. Do not retry the live search. Record only the non-secret
error code and relevant status.

After separate approval to change the running container, disable the feature
and recreate only the assistant:

```sh
LOCAL_AI_GATEWAY_BROKER_ENABLED=false docker compose up -d --no-deps assistant
docker compose ps assistant
```

Expected: the existing API returns HTTP 503 with `feature_disabled` for the
gateway route; the broker and gateway remain untouched. If the socket mount or
container configuration itself is incorrect, stop the assistant container
using an explicitly approved runtime action and restore the previous Compose
configuration before any restart. Do not run `docker compose down`, remove
volumes, change firewall/network rules, or restart gateway services as part
of this plan.
