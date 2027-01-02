"""Local, operator-configured read-only OpenAPI-to-MCP bridge."""
import asyncio
import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from jsonschema import Draft202012Validator
from mcp import types
from mcp.server import Server

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,63}")
PART = re.compile(r"[A-Za-z0-9._~-]+")
PARAM = re.compile(r"\{([A-Za-z_][A-Za-z0-9_-]*)\}")
MAX_RESPONSE = 256_000


@dataclass(frozen=True)
class Operation:
    name: str
    description: str
    path: str
    schema: dict
    locations: dict


def load_spec(path: Path) -> dict:
    # Deliberately no remote imports, YAML aliases, or external reference fetching.
    with path.open("rb") as f:
        data = f.read(1_000_001)
    if len(data) > 1_000_000:
        raise ValueError("Specification exceeds 1 MB")
    result = json.loads(data)
    if not isinstance(result, dict):
        raise ValueError("Expected a JSON object")
    return result


def discover(spec: dict, allowed: set[str]) -> dict[str, Operation]:
    if not str(spec.get("openapi", "")).startswith("3."):
        raise ValueError("Only OpenAPI 3.x JSON is supported")
    if not allowed:
        raise ValueError("Explicit operation allowlist required")
    operations = {}
    for path, item in spec.get("paths", {}).items():
        if not isinstance(item, dict) or "get" not in item:
            continue
        op = item["get"]
        name = op.get("operationId")
        if name not in allowed:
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
        if "$ref" in item or "$ref" in op or "requestBody" in op:
            raise ValueError("Unsupported operation: references or body")
        props, locations, required = {}, {}, []
        # Operation-level parameters override identical path-level parameters.
        merged = {}
        for p in [*item.get("parameters", []), *op.get("parameters", [])]:
            if "$ref" in p or "content" in p:
                raise ValueError("Referenced/content parameters unsupported")
            if p.get("style", "simple" if p.get("in") == "path" else "form") != (
                "simple" if p.get("in") == "path" else "form"
            ):
                raise ValueError("Unsupported parameter style")
            merged[(p.get("in"), p.get("name"))] = p
        for (location, key), p in merged.items():
            if location not in {"path", "query"} or not isinstance(key, str) or not NAME.fullmatch(key) or key in props:
                raise ValueError("Only unique named path/query parameters are supported")
            schema = p.get("schema", {})
            if schema.get("type") not in {"string", "integer", "number", "boolean"}:
                raise ValueError("Only scalar parameter schemas are supported")
            keys = {"type", "enum", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
                    "minLength", "maxLength", "pattern", "description", "default", "format", "multipleOf"}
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


class Bridge:
    def __init__(self, operations, base_url, token=None, transport=None):
        self.operations = operations
        self.base_url = validate_base(base_url)
        self.token = token
        self.transport = transport

    async def execute(self, name, arguments):
        op = self.operations.get(name)
        if op is None:
            raise ValueError("Operation is not allowlisted")
        if not Draft202012Validator(op.schema).is_valid(arguments):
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
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        try:
            async with asyncio.timeout(15):
                async with httpx.AsyncClient(transport=self.transport, timeout=10,
                                             follow_redirects=False, trust_env=False) as client:
                    async with client.stream("GET", self.base_url + path,
                                             params=query, headers=headers) as response:
                        if not 200 <= response.status_code < 300:
                            raise ValueError(f"Upstream HTTP {response.status_code}")
                        if "json" not in response.headers.get("content-type", "").lower():
                            raise ValueError("Upstream returned non-JSON content")
                        data = bytearray()
                        async for chunk in response.aiter_bytes():
                            data.extend(chunk)
                            if len(data) > MAX_RESPONSE:
                                raise ValueError("Upstream response exceeds limit")
                        return {"data": json.loads(data)}
        except (httpx.HTTPError, TimeoutError, json.JSONDecodeError):
            raise ValueError("Upstream request failed or returned invalid JSON") from None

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
