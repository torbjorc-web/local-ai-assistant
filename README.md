# Local AI Assistant

[![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Ollama](https://img.shields.io/badge/Ollama-Local_AI-black)](https://ollama.com/)
[![LLM](https://img.shields.io/badge/LLM-Gemma_3_4B-4285F4)](https://ollama.com/library/gemma3)
[![RAG](https://img.shields.io/badge/RAG-Document_Retrieval-7A1FA2)](#document-rag)
[![SQLite](https://img.shields.io/badge/SQLite-Persistent_Memory-003B57?logo=sqlite&logoColor=white)](https://sqlite.org/)
[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-111_passing-brightgreen)](#tests-and-ci)

A modular local AI system built with Python, Ollama, Gemma, SQLite, hybrid retrieval, document RAG, and date-aware web search.

It combines local chat, persistent memory, document retrieval, configurable web search, source ranking, and temporal consistency checks in a single application.

## What it includes

- CLI and browser-based chat, backed by FastAPI
- Local and Web chat modes
- Gemma 3 4B for chat and EmbeddingGemma for embeddings
- SQLite conversation history, long-term memory, and document index
- Hybrid semantic and keyword memory retrieval
- RAG for TXT, Markdown, and PDF documents
- PDF text extraction and OCR for scanned pages
- Drag-and-drop document uploads with progress reporting
- SearXNG web search with current-information query handling
- Source ranking by authority, relevance, freshness, and provider metadata
- Temporal grounding and a consistency review for current web answers
- Docker Compose services for the assistant, Ollama, and SearXNG
- 111 automated tests and GitHub Actions CI

## Architecture

```text
                         User
                    /           \
                   v             v
              Python CLI      Web UI
                                  |
                                  v
                               FastAPI
                                  |
                                  v
                               Chatbot
                   +--------------+---------------+
                   |              |               |
                   v              v               v
            Local Ollama    SQLite memory     Document RAG
             Gemma 3 4B     conversations     TXT/MD/PDF
            EmbeddingGemma  long-term memory   PDF + OCR
                   |                              |
                   |                       embeddings/search
                   |                              |
                   +---------------+--------------+
                                   |
                                   v
                             Chat response

       Optional Web mode:
       Query builder -> SearXNG -> source ranker
                                  -> temporal grounding
                                  -> consistency review
```

The application and language models run locally. Web mode additionally sends
the search query to the configured SearXNG instance, which uses its configured
search engines to retrieve results.

## Local and Web modes

### Local mode

Local mode does not run web search. The assistant can use conversation context,
stored memories, and locally indexed documents. Chat responses stream as they
are generated.

### Web mode

Web mode adds a date-aware search and review pipeline:

1. `CurrentInformationDetector` identifies Norwegian and English requests for
   recent or current information.
2. `SearchQueryBuilder` prepares the search query and adds the current year
   where appropriate.
3. Current-information searches request the SearXNG `year` time range.
4. `WebResultRanker` removes invalid and duplicate URLs, then ranks results
   using topic authority, query relevance, freshness, source score, and the
   number of search engines reporting a result.
5. The web context includes the question, search query, sources, and temporal
   grounding based on the current date in `Europe/Oslo`.
6. Current answers with web sources receive an additional local Ollama
   consistency review. In streaming mode, the answer is buffered until review
   completes so the displayed and saved response match.

Default authority rules prioritize official Rockstar Games sources for GTA
topics and Nintendo sources for Zelda topics. `.gov` and `.edu` hosts also
receive an authority score. These rules are configurable through
`AuthorityRule`.

The web-mode toggle is available in the browser interface and through the
`web_enabled` field on chat API requests.

The browser composer also has separate **Vanlig** and **Agent** response modes.
Vanlig mode preserves local/Web streaming. Agent mode uses `POST /agent/chat`,
does not stream, and displays the rounds and friendly labels for tools used.
The agent response does not expose tool arguments or browser snapshots.

The browser UI also supports conversation and memory management, document
upload and indexing, and source links in the shared **Kilder** panel.

## Models and data

| Purpose | Model or location |
| --- | --- |
| Chat | `gemma3:4b` |
| Embeddings | `embeddinggemma` |
| SQLite database | `data/assistant.db` |
| Indexed source documents | `data/documents/` |

Conversation history, long-term memories, and document knowledge are separate
forms of context. Clearing a conversation does not remove stored memories or
the document index.

## Run locally

### Requirements

- Python 3.13
- [Ollama](https://ollama.com/)
- Git
- Optional: Tesseract OCR for scanned PDFs

### Install

```powershell
git clone https://github.com/torbjorc-web/local-ai-assistant.git
cd local-ai-assistant
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
ollama pull gemma3:4b
ollama pull embeddinggemma
```

Ensure Ollama is running, then start the CLI:

```powershell
python -m src.main
```

To run the browser interface locally, make Ollama reachable at
`http://localhost:11434` and start the Compose SearXNG service:

```powershell
docker compose up -d searxng
```

Then run the API and web UI:

```powershell
python -m uvicorn src.api:app --reload
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). FastAPI's interactive
API documentation is available at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs).

When running the app outside Compose, the defaults are `OLLAMA_HOST` at
`http://localhost:11434` and `SEARXNG_URL` at `http://localhost:8080`.
Set either environment variable to use a different service address.

### User sessions

The API requires a session for sensitive endpoints and uses one configured user. Set
`AUTH_USERNAME` and `AUTH_PASSWORD_HASH` in the server environment before
starting the API. Generate a scrypt hash without putting the password in the
command history (PowerShell):

```powershell
$env:AUTH_USERNAME = "your-user"
$env:AUTH_PASSWORD_HASH = python -c "import getpass, hashlib, secrets; s=secrets.token_bytes(16); d=hashlib.scrypt(getpass.getpass().encode(), salt=s, n=16384, r=8, p=1, dklen=32); print('scrypt:16384:8:1:'+s.hex()+':'+d.hex())"
```

Keep the hash and environment configuration private; do not commit them.
Without valid configuration login and sensitive API operations are unavailable.
As an alternative, set `AUTH_USERNAME_FILE` and `AUTH_PASSWORD_HASH_FILE` to
explicit UTF-8 files. A setting and its corresponding `_FILE` variable cannot
both be present, even if one is empty. Missing, unreadable, malformed, or
oversized files fail closed without falling back to environment values. Files
may end with one newline. Do not store the plaintext password in either file.

Set `AUTH_TRUSTED_ORIGINS` to a comma-separated list of exact HTTP(S) origins,
without paths or wildcards. All state-changing requests, including login and
logout, require one matching `Origin` header; non-browser API clients must
send it explicitly. Missing or invalid configuration fails closed. For example,
the direct local-development origin is `http://127.0.0.1:8000`. Configure any
different browser-facing origin explicitly. Origin checks are not client
authentication; do not trust unreviewed proxy headers or assume localhost
binding provides authentication.

The web interface provides a login form. `POST /auth/login` accepts
`username` and `password`, `GET /auth/session` checks the session, and
`POST /auth/logout` revokes it. Sessions last one hour and live only in the
server process: restarting it or using multiple workers invalidates or
separates sessions. Cookies are HttpOnly and SameSite=Strict, with Secure set
for HTTPS requests. Use HTTPS with correctly configured trusted proxies when
accessing the service beyond the local machine.

Login is blocked for 15 minutes after five failed attempts within 15 minutes.
The limit is global within each server process; one client can therefore block
other users, and separate processes do not share the limit. A restart resets it.

The login page, health, login and logout endpoints, and web application
JavaScript and CSS remain public. The session endpoint requires a valid session.
Job approval endpoints additionally require `JOB_APPROVAL_API_KEY`, and are
unavailable when `JOB_AGENT_ENABLED=false`. The session mechanism does not
provide multi-user authorization or production hardening.

The approval API has no built-in user interface. A trusted client must call
`POST /job-approvals/{proposal_id}/confirmation` only after the user explicitly
chooses to confirm that proposal, then use the short-lived token returned by
that endpoint for `POST /job-approvals/{proposal_id}/approve`. The server
validates the session, proposal, expiration, and single-use token, but cannot
independently prove that a human gesture occurred. Approval endpoints are not
available as model tools. Keep the API key out of frontend bundles and model
context; route requests through a trusted client that enforces the user-action
boundary. Confirmation-token issuance does not write to the jobs database.

### OCR on Windows

Install Tesseract and make sure it is available at:

```text
C:\Program Files\Tesseract-OCR\tesseract.exe
```

Configure `TESSERACT_COMMAND` if it is installed elsewhere. OCR languages are
controlled by `OCR_LANGUAGES`; the default is `nor+eng`.

## Docker Compose

`compose.multicom.yaml` is a standalone preparation-only configuration. It
binds the API to the container's own loopback interface and publishes no ports.
Localhost binding is not authentication. The file requires explicit paths in
`MULTICOM_AUTH_USERNAME_SECRET_FILE` and
`MULTICOM_AUTH_PASSWORD_HASH_SECRET_FILE`, and a dedicated supplementary group
ID in `MULTICOM_AUTH_SECRETS_GID`. The paths must point to approved files outside
the repository. Compose mounts the secrets read-only at `/run/secrets`; it does
not put their contents in environment variables. Resolved Compose output still
contains the host file paths.

The image runs as the dedicated non-root UID/GID `10001:10001`; Multicom
Compose uses the same identity and configures the supplied supplementary
secret-reader group. On login, `AUTH_SECRETS_GID` is checked for an actual group
membership; it must be numeric, nonzero, and not `65534`. The writable
`/app/data` and `/tmp` paths are separate tmpfs mounts; the container root
filesystem is read-only. Host file permissions, ownership, user-namespace
mapping, and access through the read-only secret mounts must still be verified
with synthetic files before provisioning real credentials.
File-backed Compose secrets use host bind mounts, so Compose's secret `uid`,
`gid`, and `mode` options must not be relied on to change host file ownership.
Use a private host directory and a dedicated group with no untrusted members.
Do not start this configuration until secure provisioning and the other startup
risks have been reviewed. Its only trusted origin is `http://127.0.0.1:8000`;
any later access through another origin requires an explicitly reviewed change.

The assistant uses the external Docker bridge network `multicom-ai-net`, to
which the existing Ollama container is connected. Ollama retains its existing
`bridge` connection and host loopback binding at `127.0.0.1:11434`. Set
`MULTICOM_OLLAMA_HOST` explicitly to `http://ollama:11434` to use Docker DNS.
No new assistant ports are published, and JobAgent remains disabled. Other
containers attached to either network may reach Ollama, and the dedicated
bridge does not by itself restrict outbound connectivity. Reverify network
membership and the endpoint before use. Assistant data is temporary and stored
in `/app/data` on tmpfs.
JobAgent, project roots, migrated files, and the scheduled runner are not
configured. Approval endpoints are unavailable when JobAgent is disabled.
The build context is limited to the Dockerfile, requirements, source, web and
scripts; it also excludes common credentials, databases, private documents and
local state. Path-based exclusions cannot identify every sensitive file.
Review the context before building.

Compose runs three services on one Docker network:

| Service | Purpose | Host address |
| --- | --- | --- |
| `assistant` | FastAPI application and web UI | `http://127.0.0.1:8000` |
| `ollama` | Local chat and embedding models | `http://127.0.0.1:11434` |
| `searxng` | Web search | `http://127.0.0.1:8080` |

The assistant connects to `http://ollama:11434` and `http://searxng:8080` over
the Compose network. It does not depend on `host.docker.internal`.

Start the services:

```powershell
docker compose up --build -d
```

Download the models into the Compose-managed Ollama service:

```powershell
docker compose exec ollama ollama pull gemma3:4b
docker compose exec ollama ollama pull embeddinggemma
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). SearXNG is available at
[http://127.0.0.1:8080](http://127.0.0.1:8080). The configuration is in
`searxng/settings.yml`.

The Compose file persists Ollama models in a named volume and application data
under `./data`. The assistant image installs Tesseract with Norwegian and
English language data.

Useful commands:

```powershell
docker compose logs -f assistant
docker compose ps
docker compose down
```

## Oda agent

Oda OAuth tokens and their absolute expiry are stored in
`data/secrets/oda-oauth.json`. Tokens saved before expiry tracking, or without
an expiry, are treated as expired after restart and require refresh or a new
authorization. Until OAuth metadata is discovered, refresh uses Oda's
published `/o/token/` endpoint.

Validated product-search requests use `product_search`. For multiple requested
items, the agent can perform follow-up searches for groups not yet searched
and without a matching product with a verified name and price. An exact
previously searched group is not automatically searched again when no match
is found; the missing result is reported instead.

### Known limitations and safety

- Network and DNS failures can interrupt Oda MCP connections. Groups containing
  only connection errors return HTTP 502; mixed groups are not classified as
  connection errors. This does not fix the underlying DNS problem.
- Structured interpretation using local Ollama can be unstable for short or
  ambiguous requests.
- Product relevance can be affected by missing category or product metadata.
- Multi-product search has improved, but is not documented as stable for all
  natural shopping lists. Single-product answers do not receive the same
  verification as multi-product answers.
- Cart-writing operations require explicit approval and are not enabled for
  `AgentLoop`. Autonomous payments are not permitted.

### VPN observation

During live Oda MCP testing, NordVPN was connected to a US server and repeated
requests failed with `Temporary failure in name resolution`. The failures
could result in HTTP 500 and JSON parsing errors, even though direct DNS and
HTTPS tests sometimes succeeded. After NordVPN was disabled, a read-only
search for pizza succeeded and returned Dr. Oetker Rustica Pizza Double
Pepperoni, priced at 94.50 kr with product ID `28891`.

The VPN is a possible contributing factor, not a confirmed root cause. The
product and price are a historical observation, not a guarantee of current
availability or pricing.

### Troubleshooting

- Check Docker service status with `docker compose ps`.
- Check DNS resolution and HTTPS connectivity from the `assistant` container.
- Check the MCP session and authentication state.
- Inspect backend logs when HTTP 502 occurs.
- Check the VPN connection if DNS failures recur.
- Do not log access tokens or other credentials.

## Web search and API

`WebSearchService` uses `SearXNGWebSearchProvider` by default. Search requests
can include a `time_range`; ordinary queries omit it, while current-information
queries use `year`. `OllamaWebSearchProvider` can also be injected as an alternate provider.

The API includes:

- `GET /health`
- `POST /chat`
- `POST /chat/stream`
- `POST /agent/chat`
- Conversation history and message endpoints
- Memory list, create, and delete endpoints
- Document list, upload, index, search, details, and delete endpoints

The browser UI displays clickable web sources and document sources in the
shared **Kilder** panel.

## Memory and retrieval

Long-term memories use EmbeddingGemma embeddings and hybrid retrieval:

```text
70% semantic similarity
30% keyword similarity
```

Documents are split into overlapping chunks before embedding. Defaults are 700
characters per chunk and 100 characters of overlap. Document retrieval returns
up to four relevant chunks by default.

Supported file extensions:

```text
.txt
.md
.pdf
```

PDF text is extracted page by page. If a page contains no extractable text,
Tesseract OCR can be used as a fallback. Uploaded files are limited to 25 MB.

## CLI commands

| Command | Action |
| --- | --- |
| `help` | Show available commands |
| `list` | List conversations |
| `load <id>` | Load a conversation |
| `clear` | Start a new conversation |
| `cleanup` | Remove empty conversations |
| `remember <text>` | Save a long-term memory |
| `memories` | List long-term memories |
| `forget <id>` | Delete a memory |
| `search-memory <query>` | Search memories |
| `reindex-memory` | Add embeddings to older memories |
| `documents` | List indexed documents |
| `index-documents` | Index files in `data/documents/` |
| `search-docs <query>` | Search indexed documents |
| `delete-document <id>` | Remove a document from the RAG index |
| `exit` | Exit the assistant |

## JobAgent discovery

JobAgent is disabled by default. Only an explicit `JOB_AGENT_ENABLED=true`
enables its API, chatbot tools and runtime; missing, empty, false or invalid
values leave it disabled. The scheduled runner additionally requires
`JOB_AGENT_RUNNER_ENABLED=true`; its missing, empty, false or invalid values
leave the runner disabled. Invalid values produce a warning. When enabled, a
database path is also required, and empty paths are rejected.
The readiness endpoint returns 503 when JobAgent is disabled or unconfigured,
and approval endpoints are unavailable when disabled.

The standard Compose configuration forwards `JOB_AGENT_ENABLED` to the
assistant and runner, defaulting to disabled. The runner also receives
`JOB_AGENT_RUNNER_ENABLED`, which defaults to disabled independently. The
standalone Multicom Compose file fixes both flags to disabled and has no
JobAgent runner or database mount. Use that file explicitly rather than
combining it with the standard Compose configuration. Combining them is
rejected because their data mounts conflict.

The Windows scheduled launcher requires both `JOB_AGENT_ENABLED=true` and
`JOB_AGENT_RUNNER_ENABLED=true` in its process environment before invocation
and forwards those opt-ins to Compose. Configure them explicitly only when the
scheduled run is approved; the launcher fails before starting services or
accessing the database otherwise. This change does not update existing Windows
environments or Task Scheduler definitions.

Set `verified_discovery_domains` in `data/job_search.toml` to explicitly allow
employer domains and their subdomains. Without it, unknown domains are rejected;
supported FINN and NAV sources remain available.

JobAgent uses its existing browser, NAV and search clients by default. Set
`JOBAGENT_READONLY_NETWORK_ENABLED=true` explicitly to select the experimental
read-only JobAgent clients described below. The value is case-insensitive and
surrounding whitespace is ignored. An unset, empty or other value leaves the
existing clients in use; unrecognized values produce a warning. The setting
does not affect other agents.

The opt-in advertisement reader fetches static HTML without launching
a browser or executing page scripts. It permits HTTPS GET/HEAD only for FINN
job advertisements, FINN job searches with a single `q` parameter, and NAV job
advertisement UUID paths. Unknown hosts, other paths and advertisement query
strings are rejected, including on redirects. DNS IPv4 answers must all be public;
IPv6 is not used. The connection uses a validated IP address with TLS verification for the
original host. Cookies, credentials, proxy settings and browser storage are not
used. Sites requiring JavaScript and other employer domains cannot currently
be read, even when discovery allows them.

When enabled, the JobAgent tool registry also uses this reader for `ego_read_page`; the
general-purpose Ego Bridge is unchanged and still executes page scripts for
other agents. The opt-in JobAgent NAV feed client permits GET only on the
allowlisted HTTPS feed and public-token endpoints, validates and pins public
IPv4 addresses, and rejects redirects. It does not use a configured private
feed token; if required, it obtains the public feed token anonymously.

The opt-in JobAgent SearXNG client permits only GET `/search` on `localhost:8080`,
`127.0.0.1:8080`, or `searxng:8080`, with the supported search parameters.
The Docker hostname must resolve exclusively to private IPv4 addresses; the
connection uses a validated address. HTTP does not authenticate the service, and
this client policy does not constrain the SearXNG server's own outbound
requests. Optional Entur commuting lookups also use a separate network path.
These restrictions do not establish read-only access for an entire JobAgent run.

### Offline isolation tests

`compose.jobagent-offline.yml` is a test-only setup, not a live dry-run
configuration. SearXNG has `network_mode: none`; the test container shares that
network namespace and can reach only its loopback services. The only configured
search engine returns synthetic results. Entur and email are disabled, the
profile is synthetic, and no production database or secrets are mounted.
SearXNG may try to update its rule lists on startup; the offline network prevents
those attempts from reaching external services.
The test container leaves the runner disabled by default; enabled-behavior
regressions require explicit `JOB_AGENT_ENABLED=true` and
`JOB_AGENT_RUNNER_ENABLED=true` values in the test process.

The Compose file pins two locally available image IDs. It does not pull or
build them; a different machine must first supply and review those exact images.
Before starting the test containers, use a unique Compose project name, create
them with `--pull never`, and inspect their effective network modes, image IDs,
read-only mounts, capabilities, environment and port bindings. Verify that the
test container shares the network namespace of the `network_mode: none`
SearXNG container. Do not execute negative network tests if that check fails.
The tests in `tests/test_jobagent_offline_isolation.py` verify the actual
container namespace and simulated search; the other JobAgent regressions can
run inside the test container with `tests/jobagent_network_guard.py`.

After the inspection, the isolation tests can be run with:

```shell
docker compose -p jobagent-offline-safety-92e89b1d -f compose.jobagent-offline.yml start
docker compose -p jobagent-offline-safety-92e89b1d -f compose.jobagent-offline.yml exec -T tests python -m pytest -p no:cacheprovider --basetemp=/tmp/jobagent-offline-check -q tests/test_jobagent_offline_isolation.py
```

This offline setup does not establish a safe path to real search engines.
A future live dry-run needs a separately enforced and verified outbound policy;
do not attach these containers to a network to bypass the restriction.

Direct FINN searches and discovered FINN result-page fallbacks share a limit of
24 page requests per daily run, with up to four slots reserved for distinct
fallback pages. NAV candidates with unknown commuting suitability proceed to
evaluation rather than being treated as verified commutes. Document and archive
roles require evidence of technical responsibilities before a SØK recommendation;
missing evidence remains subject to further review.

FINN qualification lists and NAV text descriptions are matched against the
configured CV. FINN JSON-LD descriptions with bold paragraph section labels
can also provide tasks and qualifications; SQL database experience explicitly
listed as an advantage is preferred, not mandatory. A recognized mandatory
security-clearance or authorization statement remains unknown until manually assessed.
Each advertisement evaluation parses the snapshot returned by one page read;
separate reads are not merged. Discovery deduplicates candidates by normalized URL,
and job history is checked separately.
Recognized NAV HTML sections and FINN list-based sections retain mandatory and
preferred lists separately, including multiple recognized qualification sections.
Possible security-clearance requirements remain unresolved for manual review.
Technology examples are not treated as mandatory,
and unclassified qualifications remain unknown. Explicit qualification wording
such as "påkrevd" takes precedence over the surrounding list context.
Recognized negated requirements are not treated as mandatory; ambiguous wording
remains unresolved.
When a list item combines a negated statement with a mandatory qualification,
the original text is retained as an unresolved requirement for manual assessment.
Experience requirements in these sections remain unknown for manual
assessment; documenting the corresponding skill alone does not satisfy them.
Extraction is limited to recognized wording and does not establish that every
qualification was found. Nested NAV list items are also assessed separately,
so an explicit mandatory requirement is not satisfied by its parent item.
An unfinished NAV qualification list, paragraph or heading is reported as
unresolved and cannot by itself produce a completed evaluation.
An unrecognized NAV qualification subheading is also reported as unresolved
unless it explicitly states a qualification.
Unknown NAV sections with substantive content leave requirements coverage
unresolved, with the section and its text retained for manual assessment.
Known informational sections do not do so automatically. Empty unknown
sections do not block evaluation unless the heading itself signals a requirement.
The evaluation of identified skills remains separate from coverage uncertainty.
Some explicitly worded education-and-experience requirements are retained as
one OR or AND group, including an explicit statement that relevant work
experience can compensate for an education requirement. Other formulations
remain unparsed and unresolved. Level-specific experience conditions are kept
separate from general mandatory requirements; unclear applicability remains
unknown. The internal CV profile can record degree titles and distinguish
sectioned work and project entries, but does not infer degree equivalence,
relevance, or experience duration from dates. A degree name alone does not
establish completion.

An internal caller may provide requirement-specific `qualification_assessments`
in the candidate profile after reviewing the CV and the advertisement. Each
assessment identifies `job_url`, the group's exact `source_text`,
`alternative_type`, `evidence_id`, an assessment `source`, `status` and
`relevance`; compensating experience, cand.mag., and a non-bachelor degree
assessed against a bachelor requirement additionally need verified `equivalence`.
Use `VERIFIED` only when the reviewer has confirmed that the evidence satisfies
the entire alternative. Evidence IDs change if the CV changes. Missing or
conflicting information remains unknown. These assessments are not persisted
and cannot be supplied through the `job_evaluate` tool. A CV claim or a
reviewer's assessment is not independent credential verification.
A conclusive negative assessment also needs `scope: ENTIRE_ALTERNATIVE` and
the current profile's `qualification_evidence_version`; externally it remains
unknown rather than triggering automatic rejection.
Qualifications that cannot be parsed remain unknown rather than
being treated as satisfied. Evaluation results include explicit reasons for
unknown matches, seniority, commuting and energy suitability; an unknown
commute is not verified. The report's completed count still requires verified
eligibility and does not turn an incomplete evaluation into a recommendation.
An explicit senior job title is classified as senior and not prioritized by
the current filter; mixed adviser-level and senior/junior titles are handled
separately. When seniority is the only exclusion, qualification evidence is
still assessed independently. The job title does not establish that the
candidate lacks experience or that an experience requirement is satisfied.
Explicitly negated or conflicting CV evidence is treated as unknown, not as a
confirmed skill; the text-based matcher cannot resolve every possible phrasing.
The separate professional-completeness count means that at least one identified
mandatory skill or qualification group exists and all identified mandatory skills
and groups are documented, with no unparsed qualifications. It does not certify
experience duration, other
eligibility conditions, or a recommendation to apply. The professional counts
cover evaluated candidates and failed advertisement reads, including candidates
not evaluated further because of history or exclusions. The final-completeness
count repeats the existing completed count; manual review includes further-review
candidates and possible republications without counting the same URL twice.

Job history matching and action-queue lookups open `jobs.db` read-only.
Previously registered positions and possible republications are not treated
as new recommendations; possible republications retain their JobID for manual
review. Incomplete advertisement metadata is not classified as a new job.

The JobAgent runner emits JSON timing events to stderr via the
`jobagent.timing` logger. Events contain phase, duration in milliseconds,
status and, where applicable, a candidate index or exception class; they do not
include URLs or page contents. Library callers can enable this logger at INFO
level. Workflow and candidate-evaluation timings include their nested phases;
report formatting is measured separately. Do not sum overlapping timings.

Analyze a saved log from one run in PowerShell with:

```powershell
python .\scripts\analyze_jobagent_timing.py "$env:TEMP\jobagent-vpn-usa-timing.log"
```

The analyzer supports UTF-8 and BOM-marked UTF-16 logs, including wrapped
PowerShell output. It counts incomplete or invalid timing records without
printing their contents. An `unconfirmed` workflow status means no final
workflow event was found; it does not prove whether the process completed.
Workflow completion does not by itself establish that report delivery succeeded.
An event lost entirely, or truncated before its timing marker, cannot be counted.

## Optional JobAgent Ollama analysis

JobAgent's deterministic evaluation and recommendation remain authoritative.
An optional supplemental model analysis is disabled by default. To enable it,
set `JOB_AGENT_OLLAMA_ENABLED=true`. The default endpoint is
`http://127.0.0.1:11434` and the default model is `qwen3:4b-instruct`;
`JOB_AGENT_OLLAMA_ENDPOINT` and `JOB_AGENT_OLLAMA_MODEL` can override them.
The endpoint must be a numeric loopback HTTP address, without credentials,
path, query or fragment. Proxies and redirects are disabled.

For eligible, verified new candidates, the adapter sends the position and
deterministic requirement-match statuses, not the CV document, to that
endpoint. It limits input, response size, generation tokens and execution
time. The validated result appears under `ollama_analysis` with
`status: success`; errors instead contain `status: error` and a sanitized
code. The daily report adds a separate Qwen3 section. It revalidates the
allowlisted summary, CV-match and uncertainty fields and renders them as
sanitized plain text; disabled or unavailable analysis is labeled explicitly.
Model output is untrusted, does not alter matching or recommendations, and
must not be treated as evidence. No model result is produced when disabled.
Enabling the adapter does not authorize network access, service changes,
model downloads or a live run; isolation and service identity must be reviewed
separately. The prepared Linux runner denies network sockets and cannot reach
Ollama without a separately approved isolation change.

### Bounded NAV test entrypoint

`src.services.job_nav_test.run_nav_test` is a separate, explicitly invoked
async entrypoint, not a setting on the regular runner. It requires both
`JOB_AGENT_ENABLED=true` and the explicit argument `enabled=True`, a canonical
NAV advertisement UUID, and a database path. It constructs one fixed
`https://arbeidsplassen.nav.no/stillinger/stilling/<uuid>` URL, makes at most
one anonymous GET without redirects or retries, and stops on fetch or
advertisement validation failure. Validation requires a position, employer,
and substantive job content recognized by the existing parser; valid but
unrecognized page formats are rejected. It does not use NAV feeds, search, Entur,
the action queue, email or the scheduler. The existing deterministic
evaluation reads the supplied database using its normal read-only logic; the
entrypoint does not persist candidates or generate a daily report.
When `candidate_profile` is omitted, the normal evaluator may read the CV
configured by `JOB_AGENT_CV_PATH`; approve that access separately.

Eligible results can receive at most one optional Ollama analysis under the
existing adapter settings; model errors remain separate from the deterministic
evaluation. Calling this entrypoint is not sufficient network isolation. A
separately approved live test requires an independently enforced egress and
Docker-socket policy, approved read-only data, service identity checks, and
an explicit decision on the Ollama container's outbound-network risk.

## JobAgent email reports

### Prepared native Linux runner

The repository includes an optional Linux entrypoint and systemd service/timer
under `systemd/`. They are preparation files only: they are not installed or
enabled by this project. The timer requires an explicit installation and
enablement step. The service defaults both JobAgent activation flags and email
to `false`; an operator must explicitly enable both runner flags in the
root-owned `/etc/jobagent/jobagent-linux.env` before invoking it.

The runner uses Linux paths under `/opt/jobagent/app`, `/srv/jobagent/input`,
`/var/lib/jobagent-reports`, `/var/lib/jobagent-state`, and
`/run/jobagent-runner`. Report, delivery-state, and execution-lock paths are
separate. A configured report path must remain under the report directory;
systemd grants writes only to the report, state, and runtime directories.
Database, candidate profile, and project paths remain read-only. Email is
rejected by the Linux entrypoint, and the service denies network sockets.

The service expects a separately prepared `/opt/jobagent/venv` and the
`jobagent` user/group. This change does not create either, install units, or
provide production data. Journald is used instead of a `LogsDirectory`.
The minimal runtime version pins for this entrypoint are listed in
[`requirements-linux-runner.lock`](./requirements-linux-runner.lock); they
cover only the runner's direct imports and required transitive dependencies.
The artifact-level lock is
[`requirements-linux-runner-hashed.lock`](./requirements-linux-runner-hashed.lock).
It records one SHA-256-verified PyPI wheel per pin for CPython 3.12 on Ubuntu
24.04 x86_64, including the exact filename and wheel tags. It is not an
approval to install packages; any future installation requires separate
authorization and must enforce hashes and binary-only artifacts.
Neither lock file grants network access. The service keeps its network
isolation, and live SearXNG/Ollama integration requires separate security
approval.

Set `JOB_REPORT_OUTPUT_PATH` in the runner process environment to choose where
the formatted daily report is written. When unset, it retains the default
`data/logs/daily-job-recommendations.txt` path. Empty or whitespace-only values
are rejected before the daily workflow starts. The existing
`run_cli(output_path=...)` argument takes precedence over this environment
variable. This setting does not change `JOB_REPORT_STATE_PATH` or enable email.
Choose a path the runner is authorized to write. The general runner does not
restrict it to the default report directory; the prepared Linux entrypoint
does restrict it to `/var/lib/jobagent-reports`.

The current Compose `jobagent-runner` uses a fixed report-file mount and does
not pass `JOB_REPORT_OUTPUT_PATH` into the container. Supporting a different
path through that service requires a separately reviewed Compose and mount
change.

Set `JOB_REPORT_EMAIL_ENABLED=true` in the runner's environment to email the
daily report. Also configure `JOB_REPORT_EMAIL_TO`, `JOB_REPORT_EMAIL_FROM`,
`JOB_REPORT_SMTP_HOST`, `JOB_REPORT_SMTP_PORT`, and
`JOB_REPORT_SMTP_PASSWORD`. Keep the password out of source control. Email
delivery is disabled by default and is not initialized during `--dry-run`.
These email settings and the SMTP test command below apply to the general
startup runner; the native Linux wrapper rejects email activation and
`--smtp-test` (including abbreviated forms).

Use `python -m src.job_agent_startup_runner --dry-run --preview-report` to print
the full report without sending email or writing a report file. Known sensitive
URL parameters and Basic/Bearer credentials are redacted in reports.

The scheduled script starts a separate one-shot `jobagent-runner` service using
the assistant image. It runs with UID 0 to preserve access to existing delivery
state, but without Linux capabilities or privilege escalation. Its root, device
directory, jobs database, CV, and search configuration are read-only. The null
device is writable; random, urandom, and zero are read-only. It does not mount
the approval queue or receive approval credentials.
Only three host files are writable in the container: `data/logs/daily-job-recommendations.txt`
for the formatted report and `data/job-report-last-sent.json` for duplicate
delivery protection, plus `data/jobagent-execution.lock` for execution locking.
The script creates these files if missing without replacing
existing contents. Dry runs use temporary files instead and remove them afterward.
The host script also writes `data/logs/daily-job-agent.log`. It sanitizes subprocess
output before logging; unrecognized credential formats may not be detected.
Before starting Compose, the script checks that the jobs database is an existing
file. Do not bypass this check: Docker Desktop may create a directory for a
missing bind source even when `create_host_path` is disabled.

Scheduled and direct runner invocations use the same persistent lock file.
On Windows the file is opened exclusively; Linux runners also use a POSIX record
lock. The scheduled launcher releases its preflight lock before starting the
container, whose runner then acquires the lock for the entire workflow and
delivery. Competing runners fail rather than sending overlapping reports.
The lock file is never deleted automatically; an exited process releases its
lock. Do not remove or replace the file while JobAgent may be running. This
cross-platform lock relies on Docker Desktop forwarding Windows file sharing
semantics; verify that behavior when changing the Docker filesystem backend.
When launching Compose directly, the lock file must already exist as a file.
If overriding `JOB_AGENT_EXECUTION_LOCK_PATH`, set the same host path in the
environment of every launcher, not only in Compose's `.env` file.

Use `python -m src.job_agent_startup_runner --smtp-test` to send one synthetic
test email to the configured recipient, without discovery or delivery-state
updates. SMTP uses verified TLS and test failures are not automatically retried.

The scheduled runner does not create or update the approval queue. Reported
registration proposals have no queue ID unless separately queued; approval of
queued proposals remains a separate, explicit workflow.

The report separates new recommendations, further review, job history,
possible republications and exclusions. Counts distinguish received raw results,
unique candidates (including known advertisements filtered before evaluation),
removed duplicates and evaluation results. Completed evaluations have verified
advertisement, qualification, history and eligibility information; failed reads
are included among incomplete evaluations. Unavailable counts are labelled
accordingly. Direct FINN searches skipped by the request budget are reported
separately from SearXNG searches.

Report and dry-run diagnostic output redact sensitive URL parameters and omit
private notes and full candidate content. The original candidate URL remains
available internally for matching and page reads.

## Project structure

```text
local-ai-assistant/
├── src/
│   ├── api.py
│   ├── chatbot.py
│   ├── config.py
│   ├── document_store.py
│   ├── embeddings.py
│   ├── main.py
│   ├── memory.py
│   ├── rag.py
│   ├── search_query.py
│   ├── temporal_consistency.py
│   ├── web_result_ranker.py
│   └── web_search.py
├── web/
│   ├── app.js
│   ├── index.html
│   └── styles.css
├── tests/
├── data/
│   └── documents/
├── searxng/
│   └── settings.yml
├── Dockerfile
├── compose.yaml
└── requirements.txt
```

## Tests and CI

Run the test suite from the repository root in an isolated environment with
synthetic data. Enabled-behavior JobAgent tests require an explicit opt-in:

```powershell
$env:JOB_AGENT_ENABLED = "true"
$env:JOB_AGENT_RUNNER_ENABLED = "true"
python -m pytest -v
```

The current suite contains **111 tests**, covering the API, chatbot, memory,
document RAG, search-query detection, temporal consistency, result ranking,
SearXNG/Ollama providers, and SQLite persistence.

GitHub Actions runs the tests on pushes and pull requests targeting `main`,
using Python 3.13 and the dependencies in `requirements.txt`.

## Privacy and security

- In Local mode, model inference, conversation storage, memory, and document
  retrieval run locally.
- In Web mode, the search query is sent to the configured SearXNG instance.
  SearXNG may forward that query to its configured search engines.
- The project provides single-user session authentication, not multi-user access control.
- Compose publishes its service ports on the host. Do not expose this setup to
  an untrusted network without adding appropriate access controls.
- Do not commit `.env` files, API keys, private documents, local databases, or
  other sensitive data.

## Current limitations and roadmap

Current limitations include SQLite-backed vector storage, in-process vector
comparison, OCR quality variation, and limited extraction for complex PDF
layouts. The application is intended for local development and does not include production hardening.

Completed engineering work includes local LLM inference, persistent memory,
hybrid retrieval, document RAG, OCR fallback, Docker Compose, the pytest suite,
and GitHub Actions.

Potential next steps:

- Evaluate retrieval against a larger regression dataset.
- Improve layout-aware PDF extraction and OCR validation.
- Add automatic memory extraction, categories, and evaluation.
- Add structured logging, configuration validation, and access controls.
- Explore separate future agents for **Timeplan** and
  **Lokal-Booking-Drammen**; these are not part of the current application.

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE).

## Author

**Torbjørn Carlsen** · [torbjorc-web](https://github.com/torbjorc-web)
