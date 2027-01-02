# PSStack API Connect — v0.6

Turn selected operations from an existing OpenAPI 3.0/3.1 JSON or YAML specification into discoverable MCP tools without changing the upstream API. This is a local developer preview, not a hosted multi-tenant gateway.

## Quickstart

Python 3.12:

```bash
pip install -r api_connect/requirements.txt
python -m unittest -v api_connect.test_bridge api_connect.test_spec api_connect.test_stdio api_connect.test_frankfurter api_connect.test_dashboard api_connect.test_dashboard_security api_connect.test_remote
```

From the repository root, start the independent sample API in one terminal:

```bash
python -m api_connect.demo_api
```

Configure a compatible MCP client to launch the bridge in a second process:

```json
{
  "mcpServers": {
    "psstack-api-connect": {
      "command": "/absolute/path/to/python",
      "args": ["-m", "api_connect", "--spec", "/absolute/path/to/api_connect/example.yaml", "--base-url", "http://127.0.0.1:8765", "--allow", "get_product", "list_products"]
    }
  }
}
```

Run the client with the repository root as its working directory (or install the package once packaging is available). On Windows use the virtual environment's Scripts/python.exe. The server uses stdio, not an HTTP listener.

Try calling `get_product` with `{"product_id":"P-100"}`. Expected result: synthetic inventory for a keyboard, stock 18. `list_products` accepts optional `in_stock` boolean. The POST operation in the sample is not exposed.

## Preview before connecting

```bash
python -m api_connect --spec api_connect/example.yaml --allow get_product list_products --preview
```

This prints exactly the selected tools (names, method, path, input schemas) and makes no upstream request. No API token or base URL is needed for the preview.

## Integrate another API

1. Obtain an authorized, trusted local OpenAPI 3.0/3.1 JSON or YAML document.
2. Choose safe GET operations by their exact operationId; trust and review API semantics (GET may still have side effects).
3. Configure the base URL independently of the specification. HTTPS is mandatory except for loopback. The spec's server URLs are ignored.
4. If the API accepts a bearer token, supply API_CONNECT_BEARER_TOKEN via the MCP client's secret/environment mechanism. Use a scoped read-only token. Never commit it.
5. Launch the MCP server using the same command with your spec, base URL and operation allowlist.

## Visual dashboard (v0.5)

Use the existing engine from a local browser workspace: import JSON/YAML,
inspect supported and unsupported operations, approve tools, preview MCP schemas,
test upstream requests, and copy an MCP client configuration.

Start the synthetic inventory API in terminal 1:

```bash
python -m api_connect.demo_api
```

Start the dashboard in terminal 2:

```bash
python -m api_connect.dashboard --spec api_connect/example.yaml --base-url http://127.0.0.1:8765
```

Set a 12+ character local operator password when prompted, or supply it via
`API_CONNECT_DASHBOARD_PASSWORD`. Open http://127.0.0.1:8780 and sign in.
The spec, approvals and recent audit events are persisted to SQLite by default.
Use a separate `--database` path for each upstream; the database rejects target
changes. The dashboard uses a process-wide execution limit (30/minute by default),
login throttling and a maximum of four concurrent requests. For Frankfurter or a
different authorized API, restart with its local spec, target and new database.
Read [the dashboard guide](dashboard/README.md) before use.

## Remote MCP preview (v0.6)

The independent, stateless Streamable HTTP server exposes explicitly configured
GET tools to native MCP clients with a mandatory pre-shared bearer token.
A self-contained synthetic inventory demo, Dockerfile, native client smoke,
rate limits and deployment guide are available in [remote/README.md](remote/README.md).
The service is not publicly deployed; the proposed HTTPS hostname is
mcp.psstack.dev. It never exposes the local dashboard.

## Real-world integration — Frankfurter (v0.3)

See the [Frankfurter integration guide](integrations/frankfurter/README.md). The pinned,
unmodified upstream OpenAPI specification discovers nine GET operations; six were
verified using a live external HTTP API through a native MCP stdio client. Live
network checks are opt-in and are not required for normal CI.

## Architecture and use cases

See [Architecture and learning guide](ARCHITECTURE.md) for the components, sequence diagram, business scenarios and reproduction instructions.

## Design

OpenAPI JSON/YAML → bounded local reference resolution → explicit allowlist → scalar parameter schemas → native MCP discovery → validated dispatch → HTTPX → bounded JSON result.

The upstream API performs actual authentication and authorization. No LLM API, external account, or paid hosting is needed for the bridge itself. The MCP client may have its own cost.

## Safety and limitations

- YAML accepts a bounded JSON-compatible subset: no aliases/anchors, duplicate keys, custom object tags, or unquoted numeric mapping keys (quote response codes). Local references are resolved only for relevant path items/operations/parameters and scalar parameter schemas. Nonlocal references, cycles and ref siblings fail closed.
- Local stdio and independent authenticated Streamable HTTP preview; assumes the operator and local spec are trusted. Never offer arbitrary URL/spec onboarding to remote users.
- GET only; explicit allowlist, no redirects, no tool-controlled host/headers, no automatic proxies from environment (explicit operator opt-in only), request timeout and bounded JSON responses.
- Supports scalar path/query parameters and simple relative paths; no external refs, recursive schemas, ref siblings, complex serialization, mutations, OAuth flows, automatic security scheme resolution, OpenAPI 2.0 or response schema validation yet. It is not a full OpenAPI validator.
- A single operator-configured bearer token is shared only with the fixed upstream service. The dashboard has local operator authentication, bounded audit and rate limits; the separate stdio MCP process does not inherit these controls. The independent v0.6 remote transport has shared bearer authentication and its own limits; no multi-user authorization, secret vault or deployed public endpoint yet.
- Upstream output is untrusted data. Clients must not follow instructions contained in results. Use only APIs/data the operator is authorized to expose.
- The inventory demo is synthetic; Frankfurter is independently maintained and was verified live. This is one integration, not evidence of universal compatibility.

## Roadmap

1. Done in v0.2: local reference resolution, YAML import, preview and compatibility tests.
2. Policy configuration, scoped auth, redaction, audit logs and operation discovery UX.
3. Done in v0.3: integrate Frankfurter using its official OpenAPI specification and verify six live operations; document observed request latency.
4. Done in v0.4–v0.6: visual dashboard, local authentication/persistence and authenticated remote transport preview.
5. Host the restricted demo behind HTTPS; add OAuth, scoped client identities and reviewed write-action confirmation.
