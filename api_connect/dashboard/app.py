"""Loopback-only single-operator dashboard. Not a public/multi-tenant gateway."""
import json
from contextlib import asynccontextmanager
import re
import secrets
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from jsonschema.exceptions import SchemaError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..bridge import Bridge, discover
from .security import COOKIE, SESSION_SECONDS, OperatorSecurity
from .store import WorkspaceStore
from ..spec import MAX_BYTES, load_spec, parse_spec, resolve_object

ASSETS = Path(__file__).with_name("static")
MAX_OPERATIONS = 200
METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


def catalog(spec):
    version = str(spec.get("openapi", ""))
    if not re.fullmatch(r"3\.[01]\.[0-9]+", version):
        raise ValueError("Only OpenAPI 3.0.x and 3.1.x are supported")
    paths = spec.get("paths")
    if not isinstance(paths, dict) or len(paths) > MAX_OPERATIONS:
        raise ValueError("Expected paths object containing at most 200 paths")
    rows = []
    for path, item in paths.items():
        if not path.startswith("/"):
            continue
        item = resolve_object(spec, item, "Path item")
        for method, value in item.items():
            if method not in METHODS:
                continue
            if len(rows) >= MAX_OPERATIONS:
                raise ValueError("Dashboard supports at most 200 operations")
            op = resolve_object(spec, value, "Operation")
            name = op.get("operationId")
            row = {"name": name if isinstance(name, str) else "",
                   "path": path, "method": method.upper(),
                   "description": str(op.get("summary") or name or path)[:300],
                   "supported": False}
            if method != "get":
                row["reason"] = "Read-only GET operations only"
            elif not row["name"]:
                row["reason"] = "Missing operationId"
            else:
                try:
                    tool = discover(spec, {name})[name]
                    row["supported"] = True
                    row["inputSchema"] = tool.schema
                except (ValueError, TypeError, KeyError, SchemaError) as exc:
                    row["reason"] = str(exc).splitlines()[0][:200] or "Unsupported operation"
            rows.append(row)
    return rows


async def bounded_body(request, limit):
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise HTTPException(413, "Request exceeds size limit")
    return bytes(body)


async def json_body(request):
    try:
        obj = json.loads(await bounded_body(request, 64_000))
        if not isinstance(obj, dict):
            raise ValueError()
        return obj
    except (ValueError, RecursionError):
        raise HTTPException(400, "Expected a JSON object") from None


def create_app(spec_path: Path, base_url: str, token=None, proxy_from_env=False, transport=None,
               *, password, database=":memory:", execute_limit=30, login_limit=5, clock=time.monotonic):
    bridge_config = Bridge({}, base_url, token, transport, proxy_from_env)
    auth = OperatorSecurity(password, execute_limit, login_limit, clock)
    store = WorkspaceStore(database, bridge_config.base_url)
    secret = secrets.token_urlsafe(32)
    try:
        state = store.load()
        if state is None:
            state = {"spec": load_spec(spec_path), "revision": 1,
                     "selected": set(), "filename": spec_path.name}
            state["rows"] = catalog(state["spec"])
            store.initialize(state)
        else:
            state["rows"] = catalog(state["spec"])
            if not state["selected"] <= {r["name"] for r in state["rows"] if r["supported"]}:
                raise ValueError("Stored selection is invalid")
    except Exception:
        store.close()
        raise
    active = 0

    @asynccontextmanager
    async def lifespan(app):
        yield
        store.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    app.mount("/static", StaticFiles(directory=ASSETS), name="static")

    @app.middleware("http")
    async def security(request, call_next):
        response = None
        path = request.url.path
        if path.startswith("/api/"):
            origin = request.headers.get("origin")
            if origin and origin != f"http://{request.headers.get('host')}":
                response = JSONResponse({"detail": "Cross-origin requests blocked"}, 403)
            elif not secrets.compare_digest(request.headers.get("x-workspace-token", "").encode(), secret.encode()):
                response = JSONResponse({"detail": "Invalid workspace token"}, 403)
            elif path != "/api/login" and not auth.valid(request.cookies.get(COOKIE)):
                response = JSONResponse({"detail": "Sign in required"}, 401)
            elif not auth.permit("api"):
                response = JSONResponse({"detail": "Too many requests"}, 429, headers={"Retry-After": "60"})
        if response is None:
            response = await call_next(request)
        # Rejected authenticated mutations are recorded without attacker-supplied fields.
        if path in {"/api/import", "/api/selection", "/api/execute"} and response.status_code in {400, 403, 409, 413} and auth.valid(request.cookies.get(COOKIE)) and not getattr(request.state, "execution_logged", False):
            store.event(path.rsplit("/", 1)[1], "rejected")
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'none'")
        return response

    def workspace():
        info = state["spec"].get("info", {})
        if not isinstance(info, dict):
            info = {}
        return {"title": str(info.get("title", "Imported API"))[:200],
                "version": str(info.get("version", ""))[:100],
                "openapi": state["spec"].get("openapi"),
                "filename": state["filename"], "baseUrl": bridge_config.base_url, "proxyFromEnv": proxy_from_env,
                "credentialConfigured": bool(token), "revision": state["revision"], "operations": state["rows"],
                "selected": sorted(state["selected"])}

    def check_revision(data):
        if type(data.get("revision")) is not int or data["revision"] != state["revision"]:
            raise HTTPException(409, "Workspace changed; refresh before continuing")

    @app.get("/", response_class=HTMLResponse)
    async def index():
        return (ASSETS / "index.html").read_text().replace("__WORKSPACE_TOKEN__", secret)

    @app.post("/api/login")
    async def login(request: Request):
        if not auth.permit("login"):
            store.event("login", "rate_limited")
            raise HTTPException(429, "Too many sign-in attempts; retry later", headers={"Retry-After": "60"})
        data = await json_body(request)
        session = auth.login(data.get("password"))
        if session is None:
            store.event("login", "denied")
            raise HTTPException(401, "Invalid operator password")
        auth.logout(request.cookies.get(COOKIE))
        store.event("login", "success")
        response = JSONResponse({"authenticated": True})
        # HTTP loopback only; use Secure cookies when TLS is introduced.
        response.set_cookie(COOKIE, session, httponly=True, samesite="strict",
                            max_age=SESSION_SECONDS, path="/", secure=False)
        return response

    @app.post("/api/logout")
    async def logout(request: Request):
        auth.logout(request.cookies.get(COOKIE))
        store.event("logout", "success")
        response = JSONResponse({"authenticated": False})
        response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict")
        return response

    @app.get("/api/audit")
    async def audit():
        return {"events": store.events()}

    def save(new_state, action):
        try:
            store.save(new_state, state["revision"], action)
        except RuntimeError:
            raise HTTPException(409, "Stored workspace changed; restart the dashboard") from None
        state.update(new_state)

    @app.get("/api/workspace")
    async def get_workspace():
        return workspace()

    @app.post("/api/import")
    async def import_spec(request: Request):
        suffix = request.headers.get("x-spec-suffix", "")
        filename = Path(request.headers.get("x-spec-name", "uploaded" + suffix)).name[:200]
        try:
            new_spec = parse_spec(await bounded_body(request, MAX_BYTES), suffix)
            rows = catalog(new_spec)
        except (ValueError, TypeError, KeyError, SchemaError) as exc:
            raise HTTPException(400, str(exc).splitlines()[0][:200] or "Invalid specification") from None
        save(dict(spec=new_spec, rows=rows, selected=set(),
                  revision=state["revision"] + 1, filename=filename), "import")
        return workspace()

    @app.post("/api/selection")
    async def set_selection(request: Request):
        data = await json_body(request)
        check_revision(data)
        names = data.get("selected")
        if not isinstance(names, list) or len(names) > MAX_OPERATIONS or not all(isinstance(n, str) for n in names):
            raise HTTPException(400, "Invalid selection")
        allowed = {r["name"] for r in state["rows"] if r["supported"]}
        if not set(names) <= allowed:
            raise HTTPException(400, "Only supported GET tools may be selected")
        save({**state, "selected": set(names), "revision": state["revision"] + 1}, "selection")
        return workspace()

    @app.post("/api/execute")
    async def execute(request: Request):
        nonlocal active
        if not auth.permit("execute"):
            store.event("execute", "rate_limited")
            raise HTTPException(429, "Execution rate limit reached", headers={"Retry-After": "60"})
        data = await json_body(request)
        check_revision(data)
        name, arguments = data.get("name"), data.get("arguments")
        if not isinstance(name, str) or name not in state["selected"]:
            raise HTTPException(403, "Select and approve this tool first")
        if not isinstance(arguments, dict):
            raise HTTPException(400, "Arguments must be a JSON object")
        ops = discover(state["spec"], {name})
        bridge = Bridge(ops, base_url, token, transport, proxy_from_env)
        if active >= 4:
            store.event("execute", "busy", name)
            raise HTTPException(429, "Too many active executions", headers={"Retry-After": "1"})
        store.event("execute", "started", name)
        request.state.execution_logged = True
        start = time.perf_counter()
        active += 1
        outcome = "failed"
        try:
            result = await bridge.execute(name, arguments)
            outcome = "success"
        except (ValueError, TypeError):
            # Keep upstream secrets and arbitrary error payloads out of the UI.
            raise HTTPException(400, "Request rejected or upstream call failed; check arguments and upstream connectivity") from None
        finally:
            active -= 1
            elapsed = round((time.perf_counter() - start) * 1000)
            store.event("execute", outcome, name, elapsed)
        return {"result": result, "elapsedMs": elapsed}

    return app
