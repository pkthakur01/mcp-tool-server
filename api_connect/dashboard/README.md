# API Connect dashboard — v0.5

Local authenticated integration workspace. FastAPI serves HTML/CSS/JS and
uses SQLite (Python standard library). No additional paid service.

## Run (from repository root)

```powershell
pip install -r api_connect/requirements.txt
python -m api_connect.demo_api
```

In terminal 2:

```powershell
python -m api_connect.dashboard --spec api_connect/example.yaml --base-url http://127.0.0.1:8765
```

Enter a strong password of at least 12 characters at the hidden terminal prompt
(or use the `API_CONNECT_DASHBOARD_PASSWORD` environment variable from a local
secret mechanism for unattended startup). Open http://127.0.0.1:8780 and sign in.
Approve get_product, enter `{"product_id":"P-100"}`, and execute.
The stock should be 18. The activity log records the execution. Restart with
the same database to restore approvals, imported specification and audit history.
A fresh sign-in is required.

### Persistent state and credential handling

Default database: `~/.psstack/api-connect.db`. A new database is seeded from
--spec; an existing database restores its saved specification, so --spec does not
overwrite existing state. Import a new specification explicitly to reset
approvals. Use one process per database and a separate database per target.
For Frankfurter:

```powershell
python -m api_connect.dashboard --spec api_connect/integrations/frankfurter/openapi.json --base-url https://api.frankfurter.dev/v2 --database frankfurter-workspace.db
```

Set `API_CONNECT_BEARER_TOKEN` through the local environment/secret mechanism
before launch if the upstream requires it. The dashboard displays only whether
a bearer credential is configured. Rotate by updating the environment and
restarting. Neither the operator password nor upstream bearer token, session
token, arguments or response payloads are written to the database or exported
MCP config. Do not embed credentials or sensitive example data in imported
specifications; specifications themselves are persisted unencrypted. On POSIX
the database is created with mode 0600; on Windows protect the containing folder
with OS ACLs. Keep databases out of Git and treat backups as confidential.
The MCP client needs its own trusted local spec path and environment credential.

## Security and audit scope

- Loopback-only HTTP launcher, one local operator, one target and one workspace.
- Explicit GET approval and validated bounded request execution, fixed target,
  no redirects; trusted local specs only. Use a read-only upstream credential.
- Login rate limit: 5 attempts/minute. Session: random token, HttpOnly,
  SameSite=Strict cookie, eight-hour absolute expiry, logout revocation,
  all sessions invalidated by restart. The cookie is not Secure because the
  dashboard is loopback HTTP; do not expose this service via a proxy or tunnel.
- Origin, host and workspace token checks remain; process-wide 180 API calls/min,
  default 30 execution attempts/min (override with --execute-limit), maximum 4
  concurrent executions. Limits are in-memory and reset on restart.
- SQLite preserves revision and approvals; mutation and audit commit together.
  The latest 1,000 audit events are retained, newest 100 displayed. Safe metadata:
  UTC time, action, outcome, approved tool ID, elapsed milliseconds.
  Local log is not immutable or suitable for regulated compliance.
- Independent stdio MCP clients do NOT inherit dashboard login, audit or rate
  limits. Public HTTPS MCP transport, multi-tenant isolation, per-user RBAC,
  distributed limits and credential vault are future work.

## Tests

```powershell
python -m unittest -v api_connect.test_dashboard api_connect.test_dashboard_security
```

Browser smoke (optional locally, included in CI):

```powershell
pip install playwright==1.62.0
python -m playwright install chromium --only-shell
python -m api_connect.dashboard.browser_smoke
```

Checks login, import, approval, actual local HTTP execution, schema/config,
audit display, logout and mobile layout. No paid LLM API calls.
