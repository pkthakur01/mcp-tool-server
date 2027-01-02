"""Loopback-only single-operator dashboard. Not a public/multi-tenant gateway."""
import json
import re
import secrets
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from jsonschema.exceptions import SchemaError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..bridge import Bridge, discover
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


def create_app(spec_path: Path, base_url: str, token=None, proxy_from_env=False, transport=None):
    bridge_config = Bridge({}, base_url, token, transport, proxy_from_env)
    spec = load_spec(spec_path)
    secret = secrets.token_urlsafe(32)
    state = {"spec": spec, "rows": catalog(spec), "revision": 1,
             "selected": set(), "filename": spec_path.name}
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    app.mount("/static", StaticFiles(directory=ASSETS), name="static")

    @app.middleware("http")
    async def security(request, call_next):
        if request.url.path.startswith("/api/"):
            if not secrets.compare_digest(request.headers.get("x-workspace-token", "").encode(), secret.encode()):
                return HTMLResponse("Unauthorized workspace request", status_code=403)
            origin = request.headers.get("origin")
            if origin and origin != f"http://{request.headers.get('host')}":
                return HTMLResponse("Cross-origin requests blocked", status_code=403)
        response = await call_next(request)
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
                "revision": state["revision"], "operations": state["rows"],
                "selected": sorted(state["selected"])}

    def check_revision(data):
        if type(data.get("revision")) is not int or data["revision"] != state["revision"]:
            raise HTTPException(409, "Workspace changed; refresh before continuing")

    @app.get("/", response_class=HTMLResponse)
    async def index():
        return (ASSETS / "index.html").read_text().replace("__WORKSPACE_TOKEN__", secret)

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
        state.update(spec=new_spec, rows=rows, selected=set(),
                     revision=state["revision"] + 1, filename=filename)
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
        state["selected"] = set(names)
        state["revision"] += 1
        return workspace()

    @app.post("/api/execute")
    async def execute(request: Request):
        data = await json_body(request)
        check_revision(data)
        name, arguments = data.get("name"), data.get("arguments")
        if not isinstance(name, str) or name not in state["selected"]:
            raise HTTPException(403, "Select and approve this tool first")
        if not isinstance(arguments, dict):
            raise HTTPException(400, "Arguments must be a JSON object")
        ops = discover(state["spec"], {name})
        bridge = Bridge(ops, base_url, token, transport, proxy_from_env)
        start = time.perf_counter()
        try:
            result = await bridge.execute(name, arguments)
        except (ValueError, TypeError):
            # Keep upstream secrets and arbitrary error payloads out of the UI.
            raise HTTPException(400, "Request rejected or upstream call failed; check arguments and upstream connectivity") from None
        return {"result": result, "elapsedMs": round((time.perf_counter() - start) * 1000)}

    return app
