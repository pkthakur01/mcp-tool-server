import argparse
import asyncio
import os
import json
from pathlib import Path

from mcp.server.stdio import stdio_server

from .bridge import Bridge, discover, load_spec


async def main():
    parser = argparse.ArgumentParser(description="Expose selected read-only APIs as MCP tools")
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--base-url")
    parser.add_argument("--proxy-from-env", action="store_true", help="Explicitly use HTTP(S)_PROXY and optional SSL_CERT_FILE")
    parser.add_argument("--preview", action="store_true", help="Print selected tool schemas without contacting the API")
    parser.add_argument("--allow", nargs="+", required=True, help="Explicit GET operation IDs")
    args = parser.parse_args()
    if not args.preview and not args.base_url:
        parser.error("--base-url is required unless --preview is used")
    operations = discover(load_spec(args.spec), set(args.allow))
    if args.preview:
        print(json.dumps([{"name": op.name, "description": op.description,
                           "method": "GET", "path": op.path, "inputSchema": op.schema}
                          for op in operations.values()], indent=2))
        return
    server = Bridge(operations, args.base_url,
                    os.getenv("API_CONNECT_BEARER_TOKEN"),
                    proxy_from_env=args.proxy_from_env).server()
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
