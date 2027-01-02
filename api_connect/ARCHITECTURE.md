# PSStack API Connect — developer guide (v0.6)

## Problem

Existing business applications already expose APIs and enforce their business logic. Custom AI integration commonly requires hand-writing one tool adapter per operation. API Connect generates native MCP tool definitions from an explicitly approved subset of a trusted OpenAPI specification and dispatches validated calls to the existing API. The product is a developer preview with a local dashboard and separately configured remote MCP transport; it is not a multi-tenant gateway or OAuth authorization service.

## Component architecture

```mermaid
flowchart TD
  A[Existing OpenAPI JSON or YAML] --> B[Bounded spec loader]
  B --> C[Local JSON Pointer resolver]
  C --> D[Explicit GET operation allowlist]
  D --> E[Tool registry and JSON Schema]
  E --> F[Native MCP stdio server]
  G[MCP-compatible AI client] <-->|tools/list and tools/call| F
  F --> H[Argument validation and URL builder]
  H --> I[HTTPX executor]
  J[Operator-configured base URL and scoped token] --> I
  I <-->|HTTPS or loopback HTTP| K[Existing business API]
  I --> L[Bounded JSON response]
  L --> F
```

## Request sequence

```mermaid
sequenceDiagram
  participant U as User
  participant A as AI/MCP client
  participant M as API Connect
  participant B as Existing business API
  U->>A: How many P-100 keyboards are available?
  A->>M: tools/list
  M-->>A: get_product + input schema
  A->>M: tools/call get_product(product_id=P-100)
  M->>M: Check allowlist, schema, path parameter
  M->>B: GET /products/P-100
  B-->>M: JSON with stock=18
  M-->>A: Structured result
  A-->>U: 18 keyboards are in stock (example)
```

The bridge does not interpret natural language. An MCP client/LLM chooses the tool, but the actual execution is deterministic Python. The example AI wording is illustrative; the native MCP and HTTP path is tested without an LLM.

## What changed in v0.2

- **spec.py:** local .json/.yaml/.yml, bounded input/node/depth, duplicate-key and unsafe YAML rejection; same-document JSON Pointers, escaped keys, reference-chain limits. No external file/network fetching.
- **bridge.py:** OpenAPI 3.0.x and 3.1.x selection; path item, operation, parameter and scalar schema reference resolution; operation-level parameter overrides; basic OpenAPI 3.0 exclusive-bound conversion. Unsupported schema keywords fail rather than being silently stripped.
- **__main__.py:** `--preview` prints selected tool schemas without contacting an API. Native stdio remains the execution transport.
- **example.yaml:** realistic reusable components, not hardcoded MCP definitions.
- **test_spec.py / test_stdio.py:** compatibility, rejection tests, and live HTTP + native stdio verification with YAML.

## Reproduce on Windows PowerShell

```powershell
git clone https://github.com/pkthakur01/mcp-tool-server.git
cd mcp-tool-server
git switch feat/api-connect-v0-6
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r api_connect/requirements.txt
python -m unittest -v api_connect.test_bridge api_connect.test_spec api_connect.test_stdio api_connect.test_frankfurter
python -m api_connect --spec api_connect/example.yaml --allow get_product list_products --preview
python -m api_connect.demo_api
```

The last command launches the synthetic inventory API on loopback. Use the MCP client configuration in the README from a separate terminal/client to connect.

## v0.3: independent upstream integration

Frankfurter's public OpenAPI specification is imported unchanged; nine operation IDs
are discovered by the same engine. Six operations were exercised from a native MCP
client against its public HTTP API. Generic improvements preserve OpenAPI example
annotations and parameter descriptions, validate date formats, and allow operator
opt-in HTTP(S) proxy routing with TLS verification. See the
[Frankfurter guide](integrations/frankfurter/README.md) for evidence and commands.

## v0.4: local visual workspace

```mermaid
flowchart LR
  UI[Browser dashboard] -->|local JSON requests + workspace token| W[FastAPI local server]
  W --> S[Bounded spec loader and operation catalog]
  W --> A[In-memory approved tool selection]
  A --> B[Existing API Connect bridge]
  B <-->|GET only| U[Operator-configured upstream API]
  A --> E[MCP client configuration export]
  E -.-> M[Separate native MCP stdio process]
```

The dashboard itself is not a remote MCP transport. Its test operation calls the
same bridge directly; the exported config starts a separate native MCP server.
The app never trusts upstream server URLs declared in uploaded files. A loopback
listener, Host check, same-origin check and random per-process workspace token
limit browser access. This remains a single trusted local operator preview, not
a production authentication or authorization system.

## Business scenarios to validate

| Example | Existing endpoint (illustrative) | AI outcome |
|---|---|---|
| Inventory and purchasing | GET /products/{product_id} | Retrieve stock before ordering |
| Customer support | GET /tickets/{ticket_id} | Inspect a ticket without switching apps |
| E-commerce operations | GET /orders/{order_id} | Check order state |
| SaaS operations | GET /usage | Retrieve authorized usage data |

Inventory is synthetic; Frankfurter currency reference data was tested live, as documented separately. Other examples are not implemented.

## Boundaries and next decisions

- Only explicitly selected GET operations. GET can still have side effects, so operator review is mandatory. No mutations.
- Only scalar path and query parameters; no arrays, objects, nullable values, request bodies, complex serialization, recursive schemas, external refs or reference siblings. No automatic OAuth or response-schema validation; schema format annotations are not treated as verified identity/format claims.
- No deployed public hosting or user-level authorization. A fixed operator-chosen base URL and optional bearer token are used. Never expose this local bridge as a public multi-tenant gateway.
- Upstream responses are untrusted data, not assistant instructions.
- Next: production authentication and policy layer, then more independently maintained upstreams and broader safe OpenAPI subsets.


## v0.5: persisted and authenticated local workspace

```mermaid
flowchart TD
  B[Local browser] --> A[FastAPI middleware]
  A --> S[Operator password and expiring session]
  A --> L[Sliding-window limits and CSRF]
  A --> W[Workspace routes]
  W --> D[(SQLite: spec, approvals, audit)]
  W --> E[Approved GET execution]
  E --> U[Fixed upstream API]
  E --> D
  C[Operator environment: bearer token] --> E
```

The dashboard password is entered at startup (or supplied by environment), not
stored in SQLite. On successful login a random, HttpOnly, SameSite=Strict
session cookie is issued; session IDs are hashed in memory and expire after
eight hours or restart. The existing workspace token and origin checks remain.
One process uses one fixed target and one SQLite workspace. Successful mutations
and their audit events share a transaction with a revision compare-and-swap.
Calls emit start and completion entries with tool ID and elapsed milliseconds,
not parameters or raw responses. A rate limit and in-flight cap protect the
dashboard's upstream execution route. The credential never appears in UI/export,
but operators can see whether a bearer credential was configured.

This is a local security foundation, not production RBAC or a secret vault.
Sessions and limits reset on restart; the local audit is not tamper-proof.
The exported stdio MCP server runs independently and does not inherit these
dashboard controls; remote production hosting and multi-tenancy remain future work.


## v0.6: remote Streamable HTTP MCP

```mermaid
flowchart LR
  C[Native MCP client] -->|HTTPS + bearer| P[Proposed TLS reverse proxy]
  P --> H[HTTP admission controls]
  H --> M[SDK stateless MCP server]
  M --> B[Approved GET bridge]
  B --> U[Fixed REST API]
  B --> L[Redacted execution logs]
  D[Local v0.5 dashboard] -. independent .-> B
```

The new transport is separately configured at startup and does not read the
dashboard database. The SDK handles native MCP initialization, discovery and
tool calls. The outer HTTP layer checks host, rejects origins, verifies the
shared bearer token, and limits admitted HTTP requests; the execution layer
limits upstream calls and reuses previous validation. Demo mode starts a
synthetic inventory REST server inside the process on a private loopback
port. The Dockerfile packages only the remote runtime and demo, not the
dashboard. Hosting, DNS and TLS remain a deployment step; see the remote guide.
OAuth, per-client identities, multi-tenancy and distributed limits are not yet
implemented. The pre-shared credential is suitable for restricted demos with
compatible header-configurable clients only.
