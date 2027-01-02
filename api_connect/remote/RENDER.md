# Optional free Render deployment — restricted synthetic demo

This Blueprint is prepared but is **not a running deployment**. The existing
psstack.dev static website and its Cloudflare deployment are independent.
The Render configuration uses the existing Docker image, which runs only
synthetic inventory mode (no real client data, no operator dashboard, no database).

## Before applying

Review Render's current free plan and workspace usage allowance:
https://render.com/docs/free. Confirm the plan is Free and the deployment
preview creates exactly one web service, no paid resources, databases or disks.
Do not add billing details or upgrade without approval. The free service
can spin down after inactivity, so allow for cold starts and possible
temporary unavailability; do not treat it as a production system.

Generate a new private URL-safe demo token locally:
```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```
Supply it in the Render secret prompt for API_CONNECT_MCP_TOKEN. Never commit
or put a token in the product page, URL, logs or repo. The Blueprint uses
sync:false rather than a literal value. Store access tokens privately.

## Apply

1. Open Render Dashboard. Select New Blueprint and the public
   pkthakur01/mcp-tool-server repository, main branch, root render.yaml.
   Confirm the free plan before applying. The service name is
   psstack-api-connect-demo; if the name changes, the code accepts the actual
   Render-provided RENDER_EXTERNAL_HOSTNAME (validated onrender.com hostname).
2. Check Docker build and the /healthz readiness probe. The Blueprint pins
   PORT=8790 and managed mode binds 0.0.0.0 inside the platform's isolated
   service; Render terminates external HTTPS. Exact approved hostnames:
   the runtime-provided Render hostname, local health probes, and
   mcp.psstack.dev. The managed mode rejects non-demo configuration.
3. Use the actual assigned HTTPS service URL. After a cold start, wait until
   /healthz returns {"status":"ok"}. Unauthenticated /mcp should return 401
   and must not list tools. Run the native MCP client with the same secret
   loaded locally:
```powershell
python -m api_connect.remote.client --url https://YOUR-SERVICE.onrender.com/mcp
```
4. Only after this test passes, add mcp.psstack.dev to the Render service
   Custom Domains settings. In Cloudflare DNS, create only the **mcp** CNAME
   pointing to the actual Render hostname with proxy disabled initially.
   Do not change existing root/portfolio/email DNS records or SSL settings.
   Verify the domain and certificate on Render, then repeat health, unauthorized
   and authorized tests through https://mcp.psstack.dev.
   Official instructions: https://render.com/docs/custom-domains and
   https://render.com/docs/configure-cloudflare-dns.
5. Update the product page to indicate live status only after end-to-end
   verification; share the bearer token privately. Rotate by changing
   the secret and redeploying; suspend service when no longer required.

The service is a single-token preview: no OAuth, per-user RBAC, or distributed
limits. Rate limits reset when the service restarts. Keep the demo synthetic,
review platform abuse controls and usage before public promotion.
