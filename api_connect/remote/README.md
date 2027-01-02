# API Connect v0.6 — remote MCP preview

An independent authenticated Streamable HTTP MCP service, built on the same
read-only OpenAPI bridge. No dashboard, upload, target-selection, SQLite
workspace access or upstream credentials are exposed by this service.

## Local live demo

From the repository root, Python 3.12:

```powershell
pip install -r api_connect/requirements.txt
$env:API_CONNECT_MCP_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
python -m api_connect.remote --demo
```

The server starts an internal synthetic inventory REST API on an ephemeral
loopback port, exposes two tools, and listens at http://127.0.0.1:8790/mcp.
The token is mandatory. Set the **same** token securely in a second terminal
and run the native MCP client:

```powershell
python -m api_connect.remote.client --url http://127.0.0.1:8790/mcp
```

Expected: initialization, tool discovery, get_product (P-100 stock 18) and
list_products (in-stock list) succeed. This is a real HTTP MCP client and an
actual separate HTTP REST server, with synthetic data. No paid model or API.

For clients supporting custom HTTP headers, configure Streamable HTTP with the
URL and `Authorization: Bearer <YOUR_PRIVATE_MCP_TOKEN>`. The included Python
client works. OAuth-only clients are not supported yet. Use a private token,
not a public browser variable or GitHub commit. Rotation requires restart.

## Integrate an existing API (private, operator-reviewed)

```powershell
python -m api_connect.remote --spec api_connect/integrations/frankfurter/openapi.json --base-url https://api.frankfurter.dev/v2 --allow getRate getCurrencies
```

Set a separate scoped read-only `API_CONNECT_BEARER_TOKEN` in the server's
environment only when the upstream needs one. Client and upstream tokens must
differ. Installations using an HTTP(S) proxy must opt in with --proxy-from-env.
The spec file, selected GET operation IDs and target are set at launch.
This example uses Frankfurter; the new remote smoke tests use the local demo,
not an external network connection. Review GET semantics.

## Docker

Build from the repository root, using **api_connect** as the build context:

```powershell
docker build -f api_connect/remote/Dockerfile -t psstack-api-connect:v0.6 api_connect
docker run --rm --name psstack-mcp -p 127.0.0.1:8790:8790 --env API_CONNECT_MCP_TOKEN --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges --pids-limit 64 psstack-api-connect:v0.6
```

The container runs as UID/GID 10001, includes only the runtime modules and the
synthetic demo spec, and has no writable database. Do not publish its port on
an external interface. The Docker command assumes API_CONNECT_MCP_TOKEN is
already in your environment. The internal HTTP port is not a TLS endpoint.
Container health is GET /healthz, which checks service availability only.

## Optional managed hosting

See [RENDER.md](RENDER.md) for a free Render Blueprint and custom-domain verification. No hosting resources are provisioned by the repository itself.

## Proposed public demonstration: mcp.psstack.dev

Not provisioned, not deployed; this hostname is a suggested target. Requires
an approved Docker host, DNS, HTTPS certificate and a configured reverse proxy.
The static website may link to this endpoint's setup guide **after** deployment
and a remote smoke check. Do not embed the bearer credential in psstack.dev.

For a Linux host with Caddy on the same machine:

1. Create the DNS record pointing mcp.psstack.dev to the host, with a domain
   you control. Configure firewall to permit HTTPS (and certificate setup)
   but not port 8790 from outside. Keep SSH access restricted.
2. Load a generated private token into the deployment environment using the
   host's secret mechanism. Run the image on loopback only:

```bash
docker run -d --restart unless-stopped --name psstack-mcp \
  -p 127.0.0.1:8790:8790 --env API_CONNECT_MCP_TOKEN \
  --read-only --tmpfs /tmp --cap-drop ALL \
  --security-opt no-new-privileges --pids-limit 64 \
  --log-opt max-size=10m --log-opt max-file=3 psstack-api-connect:v0.6 \
  --demo --host 0.0.0.0 --behind-tls-proxy \
  --allowed-host mcp.psstack.dev --allowed-host '127.0.0.1:*'
```

3. Example Caddyfile (TLS and DNS must be configured on that host):

```caddyfile
mcp.psstack.dev {
    @mcp path /mcp /healthz
    handle @mcp {
        reverse_proxy 127.0.0.1:8790
    }
    handle {
        respond "Not found" 404
    }
}
```

This is a starting configuration, not a deployed/verified production perimeter.
Add edge request/body/time limits and denial-of-service controls, firewall,
monitoring and secret rotation appropriate to your host. Avoid logging headers,
request bodies or query strings. Limit public demos to synthetic data.
Do not expose the v0.5 dashboard or real client integrations.

4. Verify HTTPS health and authentication; then run the included native client
   against the HTTPS URL with your token. Share temporary access privately.
   Inspect hosting logs and revoke/rotate demo credentials when finished.

## Security and limitations

- Mandatory random shared bearer token, exact allowed hostnames/ports, all
  browser Origin headers rejected, no CORS, no cookies and no OAuth discovery.
  This is custom pre-shared bearer authentication, not an OAuth-compliant
  authorization server; clients must support custom headers.
- SDK manages stateless JSON Streamable HTTP messages; GET streams, resumable
  event history and session-specific features are not offered.
- 64 KB request limit; 120 admitted HTTP requests/minute, 30 tool execution
  attempts/minute, eight in-flight HTTP requests and four in-flight upstream
  executions per process. Limits reset at restart. They can be tuned at launch.
  Invalid/unauthenticated traffic also needs perimeter limits; shared bearer
  token users share budgets. No distributed limits or per-client identities.
- Fixed operator target, explicit GET allowlist, existing schema/path checks,
  timeout, no redirects, bounded JSON response. No dynamic imports or URL
  injection from requests. TLS is mandatory externally; --behind-tls-proxy
  is an explicit acknowledgement, not TLS enforcement. Docker loopback
  mapping and the reverse proxy must actually provide network isolation.
- CLI suppresses SDK/HTTP request logging and emits non-sensitive tool action,
  outcome, approved name and latency only. Logs are not compliance-grade.
  Results can contain sensitive data; use synthetic data for public demos.
- The remote instance does not use dashboard approvals or persisted state.
  Select its spec and allowlist independently and restart to change them.

## Verify

```powershell
python -m unittest -v api_connect.test_remote
```

CI runs these tests plus a Docker build/start/native MCP smoke. Local Docker
is optional. No cloud account, billing or provisioning is performed in CI.
