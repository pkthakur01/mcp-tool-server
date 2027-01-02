"""A fixed-target MCP service, separate from the local operator dashboard."""
import hashlib
import logging
import re
import secrets
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path

from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..bridge import Bridge, discover
from ..spec import load_spec

LOG = logging.getLogger("api_connect.remote.audit")
DEFAULT_HOSTS = ("127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*")
MAX_BODY = 64_000


class SlidingLimit:
    def __init__(self, limit, clock=time.monotonic):
        if not 1 <= limit <= 1000:
            raise ValueError("rate limit must be 1–1000 per minute")
        self.limit, self.clock, self.hits = limit, clock, deque()

    def permit(self):
        now = self.clock()
        while self.hits and self.hits[0] <= now - 60:
            self.hits.popleft()
        if len(self.hits) >= self.limit:
            return False
        self.hits.append(now)
        return True


def audit(action, outcome, tool=None, elapsed=None):
    # Only fixed fields and validated tool names; never request bodies or credentials.
    LOG.info("action=%s outcome=%s tool=%s elapsed_ms=%s", action, outcome, tool or "-", elapsed if elapsed is not None else "-")


class RemoteBridge(Bridge):
    def __init__(self, *args, execute_limit=30, clock=time.monotonic, **kwargs):
        super().__init__(*args, **kwargs)
        self.limit = SlidingLimit(execute_limit, clock)
        self.active = 0

    async def execute(self, name, arguments):
        approved = name if isinstance(name, str) and name in self.operations else None
        if not self.limit.permit():
            audit("tool_call", "rate_limited", approved)
            raise ValueError("Tool execution rate limit reached")
        if not approved:
            audit("tool_call", "denied")
            raise ValueError("Tool is not allowlisted")
        if self.active >= 4:
            audit("tool_call", "busy", approved)
            raise ValueError("Too many active tool executions")
        self.active += 1
        start = time.perf_counter()
        outcome = "failed"
        audit("tool_call", "started", approved)
        try:
            result = await super().execute(name, arguments)
            outcome = "success"
            return result
        except Exception:
            raise ValueError("Tool request rejected or upstream unavailable") from None
        finally:
            self.active -= 1
            audit("tool_call", outcome, approved, round((time.perf_counter() - start)*1000))


def validate_hosts(hosts):
    if not hosts or any(not re.fullmatch(r"[A-Za-z0-9.-]+(?::(?:[0-9]{1,5}|\*))?", host) for host in hosts):
        raise ValueError("Explicit allowed hostnames required; wildcard hostnames are not allowed")
    return tuple(hosts)


class Endpoint:
    """Outer HTTP admission control; SDK handles MCP protocol negotiation/dispatch."""
    def __init__(self, manager, token, hosts, request_limit, clock):
        self.manager = manager
        self.token_digest = hashlib.sha256(token.encode("ascii")).digest()
        self.hosts = hosts
        self.limit = SlidingLimit(request_limit, clock)
        self.active = 0

    def authorized(self, request):
        values = request.headers.getlist("authorization")
        if len(values) != 1:
            return False
        scheme, sep, value = values[0].partition(" ")
        if not sep or scheme.lower() != "bearer" or not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", value):
            return False
        return secrets.compare_digest(hashlib.sha256(value.encode("ascii")).digest(), self.token_digest)

    def host_ok(self, request):
        values = request.headers.getlist("host")
        if len(values) != 1:
            return False
        host = values[0]
        return host in self.hosts or any(
            allowed.endswith(":*") and re.fullmatch(re.escape(allowed[:-2])+r":[0-9]{1,5}",host)
            for allowed in self.hosts)

    async def __call__(self, scope, receive, send):
        request = Request(scope, receive)
        if not self.host_ok(request):
            response = JSONResponse({"error":"Invalid host"},421)
        elif request.headers.getlist("origin"):
            response = JSONResponse({"error":"Browser origins are not supported"},403)
        elif not self.authorized(request):
            response = JSONResponse({"error":"Authentication required"},401,headers={"WWW-Authenticate":'Bearer realm="psstack-api-connect"'})
        elif not self.limit.permit():
            response = JSONResponse({"error":"Request rate limit reached"},429,headers={"Retry-After":"60"})
        elif self.active >= 8:
            response = JSONResponse({"error":"Too many active requests"},429,headers={"Retry-After":"1"})
        else:
            response = None
        if response is not None:
            response.headers["Cache-Control"] = "no-store"
            return await response(scope, receive, send)
        self.active += 1
        try:
            # SDK enforces an independent body limit, validates protocol headers,
            # handles JSON-RPC, and rejects unsupported stream/session methods.
            async def safe_send(message):
                if message["type"] == "http.response.start":
                    message = {**message, "headers":[*message.get("headers",[]),
                                (b"cache-control",b"no-store"),(b"x-content-type-options",b"nosniff")]}
                await send(message)
            await self.manager.handle_request(scope, receive, safe_send)
        finally:
            self.active -= 1


def create_app(spec_path: Path, base_url, allowed, *, client_token, upstream_token=None,
               allowed_hosts=DEFAULT_HOSTS, request_limit=120, execute_limit=30,
               transport=None, proxy_from_env=False, clock=time.monotonic):
    if not isinstance(client_token,str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,256}",client_token):
        raise ValueError("Set a random 32–256 character URL-safe MCP client token")
    if upstream_token and secrets.compare_digest(client_token.encode(), upstream_token.encode()):
        raise ValueError("MCP client token and upstream credential must differ")
    hosts = validate_hosts(allowed_hosts)
    ops = discover(load_spec(spec_path),set(allowed))
    bridge = RemoteBridge(ops,base_url,upstream_token,transport,proxy_from_env,
                          execute_limit=execute_limit,clock=clock)
    manager = StreamableHTTPSessionManager(app=bridge.server(),stateless=True,json_response=True,
        max_request_body_size=MAX_BODY,security_settings=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,allowed_hosts=list(hosts),allowed_origins=[]))
    endpoint = Endpoint(manager,client_token,hosts,request_limit,clock)

    @asynccontextmanager
    async def lifespan(app):
        async with manager.run():
            yield

    async def health(request):
        if not endpoint.host_ok(request):
            return JSONResponse({"error":"Invalid host"},421)
        return JSONResponse({"status":"ok"},headers={"Cache-Control":"no-store"})

    # No dashboard, arbitrary upstream configuration, or browser CORS.
    return Starlette(routes=[Route("/mcp",endpoint=endpoint,methods=["POST","GET","DELETE","OPTIONS","PUT","PATCH","HEAD"]),
                             Route("/healthz",endpoint=health,methods=["GET"])],
                     lifespan=lifespan)
