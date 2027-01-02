"""Local, operator-configured read-only OpenAPI-to-MCP bridge."""
import asyncio
import json
import os
import ssl
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from jsonschema import Draft202012Validator, FormatChecker
from mcp import types
from mcp.server import Server

from .spec import load_spec, resolve_object

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,63}")
PART = re.compile(r"[A-Za-z0-9._~-]+")
PARAM = re.compile(r"\{([A-Za-z_][A-Za-z0-9_-]*)\}")
MAX_RESPONSE = 256_000
FORMATS = FormatChecker(formats=["date"])


@dataclass(frozen=True)
class Operation:
    name: str
    description: str
    path: str
    schema: dict
    locations: dict


def discover(spec: dict, allowed: set[str]) -> dict[str, Operation]:
    if not re.fullmatch(r"3\.[01]\.[0-9]+", str(spec.get("openapi", ""))):
        raise ValueError("Only OpenAPI 3.0.x and 3.1.x are supported")
    if not allowed:
        raise ValueError("Explicit operation allowlist required")
    operations = {}
    paths = spec.get("paths", {})
    if not isinstance(paths, dict):
        raise ValueError("Expected paths object")
    for path, item in paths.items():
        if not isinstance(path, str) or not path.startswith("/"):
            continue
        item = resolve_object(spec, item, "Path item")
        if "get" not in item:
            continue
        op = resolve_object(spec, item["get"], "Operation")
        name = op.get("operationId")
        if not isinstance(name, str) or name not in allowed:
            continue
        if not NAME.fullmatch(name) or name in operations:
            raise ValueError("Invalid or duplicate operationId")
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError("Expected a relative API path")
        for segment in path[1:].split("/"):
            if not segment or segment in {".", ".."} or not (
                PART.fullmatch(segment) or PARAM.fullmatch(segment)
            ):
                raise ValueError("Unsupported path segment")
        if "requestBody" in op:
            raise ValueError("Unsupported operation: GET request body")
        props, locations, required = {}, {}, []
        # Operation-level parameters override identical path-level parameters.
        merged = {}
        for raw in [*item.get("parameters", []), *op.get("parameters", [])]:
            p = resolve_object(spec, raw, "Parameter")
            if "content" in p:
                raise ValueError("Content parameters unsupported")
            if p.get("style", "simple" if p.get("in") == "path" else "form") != (
                "simple" if p.get("in") == "path" else "form"
            ):
                raise ValueError("Unsupported parameter style")
            merged[(p.get("in"), p.get("name"))] = p
        for (location, key), p in merged.items():
            if location not in {"path", "query"} or not isinstance(key, str) or not NAME.fullmatch(key) or key in props:
                raise ValueError("Only unique named path/query parameters are supported")
            schema = dict(resolve_object(spec, p.get("schema", {}), "Parameter schema"))
            if spec["openapi"].startswith("3.0."):
                for exclusive, bound in (("exclusiveMinimum", "minimum"), ("exclusiveMaximum", "maximum")):
                    if exclusive in schema:
                        flag = schema.pop(exclusive)
                        if type(flag) is not bool or (flag and bound not in schema):
                            raise ValueError("Invalid OpenAPI 3.0 exclusive bound")
                        if flag:
                            schema[exclusive] = schema.pop(bound)
                if schema.pop("nullable", False) is not False:
                    raise ValueError("Nullable parameter schema unsupported")
            if schema.get("type") not in ("string", "integer", "number", "boolean"):
                raise ValueError("Only scalar parameter schemas are supported")
            # OpenAPI example is an annotation, not a validation constraint.
            # Preserve it in the JSON Schema standard examples array.
            if "example" in schema:
                example = schema.pop("example")
                examples = schema.get("examples", [])
                if not isinstance(examples, list):
                    raise ValueError("Expected schema examples array")
                schema["examples"] = [*examples, example]
            if isinstance(p.get("description"), str) and "description" not in schema:
                schema["description"] = p["description"]
            keys = {"type", "enum", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
                    "minLength", "maxLength", "pattern", "description", "default", "format",
                    "multipleOf", "examples", "title", "deprecated"}
            if set(schema) - keys:
                raise ValueError("Unsupported schema keyword")
            Draft202012Validator.check_schema(schema)
            props[key] = schema
            locations[key] = location
            if location == "path" or p.get("required"):
                required.append(key)
        if set(PARAM.findall(path)) != {k for k, v in locations.items() if v == "path"}:
            raise ValueError("Path parameter mismatch")
        schema = {"type": "object", "properties": props, "required": required,
                  "additionalProperties": False}
        operations[name] = Operation(name, str(op.get("summary") or name)[:300],
                                     path, schema, locations)
    if set(operations) != allowed:
        raise ValueError("Some allowed operation IDs are missing or not GET operations")
    return operations


def validate_base(base: str) -> str:
    url = urlsplit(base)
    if (not url.hostname or url.username or url.password or url.query or url.fragment
            or url.scheme not in {"http", "https"}):
        raise ValueError("Base URL must be an operator-configured HTTP(S) URL")
    if url.scheme == "http" and url.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("HTTPS required except for local development")
    if url.path and any(s in {".", ".."} or not PART.fullmatch(s)
                        for s in url.path.strip("/").split("/") if s):
        raise ValueError("Unsupported base path")
    return base.rstrip("/")


class UpstreamError(ValueError):
    def __init__(self, message, retryable=False):
        super().__init__(message)
        self.retryable=retryable


class Bridge:
    def __init__(self, operations, base_url, token=None, transport=None, proxy_from_env=False, auth=None):
        self.operations = operations
        self.base_url = validate_base(base_url)
        self.token = token
        self.auth = auth
        self.transport = transport
        self.proxy = None
        self.verify = True
        # Explicit opt-in by the local operator, never controlled by tool arguments.
        if proxy_from_env:
            env_key = "HTTPS_PROXY" if urlsplit(self.base_url).scheme == "https" else "HTTP_PROXY"
            self.proxy = os.getenv(env_key)
            if not self.proxy or urlsplit(self.proxy).scheme not in {"http", "https"}:
                raise ValueError(f"{env_key} must contain an HTTP(S) proxy URL")
            self.verify = ssl.create_default_context(cafile=os.getenv("SSL_CERT_FILE") or None)

    async def execute(self, name, arguments):
        op = self.operations.get(name)
        if op is None:
            raise ValueError("Operation is not allowlisted")
        if not Draft202012Validator(op.schema, format_checker=FORMATS).is_valid(arguments):
            raise ValueError("Invalid tool arguments")
        query = {}
        path = op.path
        for key, value in arguments.items():
            text = str(value).lower() if isinstance(value, bool) else str(value)
            if op.locations[key] == "path":
                # No encoded delimiters, traversal, slashes, or arbitrary URL injection.
                if not PART.fullmatch(text) or text in {".", ".."}:
                    raise ValueError("Invalid path parameter")
                path = path.replace("{" + key + "}", text)
            else:
                query[key] = text
        headers = {"Accept": "application/json"}
        if self.auth:
            headers.update(await self.auth.headers())
        elif self.token:
            headers["Authorization"] = "Bearer " + self.token
        try:
            async with asyncio.timeout(15):
                async with httpx.AsyncClient(transport=self.transport, timeout=10,
                                             follow_redirects=False, trust_env=False,
                                             proxy=self.proxy, verify=self.verify) as client:
                    async with client.stream("GET", self.base_url + path,
                                             params=query, headers=headers) as response:
                        if not 200 <= response.status_code < 300:
                            raise UpstreamError(f"Upstream HTTP {response.status_code}", response.status_code in {429, 502, 503, 504})
                        if "json" not in response.headers.get("content-type", "").lower():
                            raise ValueError("Upstream returned non-JSON content")
                        data = bytearray()
                        async for chunk in response.aiter_bytes():
                            data.extend(chunk)
                            if len(data) > MAX_RESPONSE:
                                raise ValueError("Upstream response exceeds limit")
                        return {"data": json.loads(data)}
        except (httpx.TransportError, TimeoutError):
            raise UpstreamError("Upstream request failed or returned invalid JSON", True) from None
        except (httpx.HTTPError, json.JSONDecodeError):
            raise UpstreamError("Upstream request failed or returned invalid JSON") from None

    def server(self):
        server = Server("psstack-api-connect")

        @server.list_tools()
        async def list_tools():
            return [types.Tool(name=op.name, description=op.description,
                               inputSchema=op.schema,
                               annotations=types.ToolAnnotations(readOnlyHint=True))
                    for op in self.operations.values()]

        @server.call_tool()
        async def call_tool(name, arguments):
            return await self.execute(name, arguments)

        return server
