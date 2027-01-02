# Frankfurter — real-world integration (v0.3)

Frankfurter is an independent open-source exchange-rate reference API. This integration is not affiliated with Frankfurter. Use cases include informational multi-currency invoice estimates, ERP reference-data lookup and historical currency comparisons. These are published reference rates, not live execution prices or a substitute for official compliance rates.

## Provenance

- Upstream: https://github.com/lineofflight/frankfurter
- Documentation: https://frankfurter.dev/
- Official OpenAPI: https://api.frankfurter.dev/v2/openapi.json
- Snapshot: January 2, 2027, OpenAPI 3.1.2, API description version 2.1.1.
- Unmodified SHA-256: `c05ec04aa9c62c49939f471f7e8fbcaae92265dd3c7e75b8a70af84c1ce95204`.
- Upstream MIT license: [LICENSE](LICENSE); the upstream document is not PSStack-authored.

## Why this validates API Connect

The upstream application was not modified, and no per-endpoint Python adapter was written.
The same bridge parses reusable parameters and generates tools from the actual upstream document.
The importer needed generic support for OpenAPI example annotations and parameter descriptions.
Dates are now validated before execution. A fixed operator-selected upstream URL and an
explicit allowlist are still required.

```mermaid
flowchart LR
  S[Official Frankfurter OpenAPI] --> B[API Connect importer]
  B --> T[Allowlisted MCP tools]
  C[MCP client] <-->|stdio| T
  T <-->|HTTPS JSON| F[Frankfurter public API]
```

## Six operations verified live

| Tool | GET endpoint | Observed seconds (one run) |
|---|---|---:|
| getRate | /rate/{base}/{quote} | 3.735 |
| getRates | /rates | 3.370 |
| getCurrency | /currency/{code} | 2.893 |
| getCurrencies | /currencies | 3.159 |
| getCoverage | /coverage | 3.561 |
| getProvider | /providers/{provider} | 1.440 |

These measurements were captured on Jan 2 2027 in one live native MCP stdio run, through an operator-configured HTTPS proxy, with TLS verification enabled. They include client/bridge/network/upstream latency. They are not a benchmark, guarantee or provider SLA. All nine documented GET operation IDs passed discovery; getProviders, getProviderRates and getProviderRate were not called live.

The live test checks response shape and relevant fields, not current rate accuracy. Historical date queries and a narrow currency/provider filter keep requests modest. No private data, credentials or writes are required.

## Run on your computer

From repository root with dependencies installed:

```powershell
python -m api_connect --spec api_connect/integrations/frankfurter/openapi.json --allow getRate getRates getCurrency getCurrencies getCoverage getProvider --preview
$env:API_CONNECT_LIVE_TEST="1"
python -m unittest -v api_connect.test_frankfurter
Remove-Item Env:API_CONNECT_LIVE_TEST
```

For an MCP client, use the standard stdio configuration in [the API Connect README](../../README.md),
point the --spec argument to this snapshot, set --base-url to https://api.frankfurter.dev/v2,
and choose the same allowlist. No LLM is required for automated testing.

If the operator's network requires a proxy, add --proxy-from-env and arrange for the MCP client to
pass HTTPS_PROXY (or HTTP_PROXY for loopback HTTP) and SSL_CERT_FILE, if needed. This
explicit mode does not disable TLS validation. Do not pass proxy secrets in command line or commit them.
Normal connections ignore proxy environment variables.

The offline contract suite runs in CI and the live smoke is intentionally opt-in to avoid
routine external traffic or intermittent failures. Do not use this example as a public shared proxy.
