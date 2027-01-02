# API Connect dashboard — v0.4

A local developer workspace for the existing integration engine. No separate frontend
build or Node installation is required. FastAPI serves HTML, CSS and JavaScript,
and the browser calls same-origin Python endpoints.

## Run

In the repository root, install the pinned dependencies:

```powershell
pip install -r api_connect/requirements.txt
```

Terminal 1 (synthetic inventory API):

```powershell
python -m api_connect.demo_api
```

Terminal 2 (dashboard):

```powershell
python -m api_connect.dashboard --spec api_connect/example.yaml --base-url http://127.0.0.1:8765
```

Open http://127.0.0.1:8780. Approve get_product, enter
`{"product_id":"P-100"}`, and run. The response should include stock 18.
Inspect the MCP schema and copy the generated client config. Replace the
placeholder executable and spec path with actual absolute paths.

For the independent integration, restart the dashboard with:

```powershell
python -m api_connect.dashboard --spec api_connect/integrations/frankfurter/openapi.json --base-url https://api.frankfurter.dev/v2
```

Approve getRate, use example or explicit arguments, and execute a read-only
query. If your network requires a proxy, add --proxy-from-env with the relevant
HTTP(S)_PROXY and SSL_CERT_FILE environment variables. Bearer credentials, if
needed, are supplied as API_CONNECT_BEARER_TOKEN in the local server's environment,
not the browser or generated config.

## Architecture

Browser → local FastAPI server → bounded spec parser and supported-operation
catalog → explicit in-memory GET allowlist → existing Bridge.execute → fixed
upstream REST API. The MCP config export is a separate path: the client's
native stdio process runs the same existing MCP implementation.

JSON/YAML upload resets approvals; the upstream target remains fixed. Unsupported
operations are listed with reasons. The schema tab shows generated MCP input
definitions; the test tab invokes the actual REST path using the existing
validation and response-size controls. The dashboard does not host MCP over HTTP.

## Security boundaries

- Loopback-only launcher, restrictive hosts and CSP, per-process workspace token,
  origin checks, input size/operation count bounds and stale revision checks.
- Only explicitly approved GET operations; operator must review GET semantics and
  use a scoped read-only upstream token. Credentials never appear in previews.
- No arbitrary browser-supplied target URLs, remote reference fetching or redirect
  following. Uploaded specs are trusted-operator inputs, not anonymous submissions.
- In-memory single workspace; no persistence, user accounts or production RBAC.
  Do not bind to a public interface or expose via tunnel/reverse proxy.
- Upstream responses are untrusted data, rendered as text.

## Verification

```powershell
python -m unittest -v api_connect.test_dashboard
```

For a browser smoke test, install Playwright and its Chromium runtime:

```powershell
pip install playwright==1.62.0
python -m playwright install chromium --only-shell
python -m api_connect.dashboard.browser_smoke
```

The browser test checks import, selection, test execution against a running sample
API, schema preview, config output and mobile viewport overflow. GitHub Actions
runs the browser smoke separately. If using a system Chromium, set
API_CONNECT_CHROMIUM to its executable path. The API tests include a real local
HTTP request as well as rejection cases and use no paid APIs.
