import argparse
import asyncio
import os
from pathlib import Path

from mcp.server.stdio import stdio_server

from .bridge import Bridge, discover, load_spec


async def main():
    parser = argparse.ArgumentParser(description="Expose selected read-only APIs as MCP tools")
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--allow", nargs="+", required=True, help="Explicit GET operation IDs")
    args = parser.parse_args()
    server = Bridge(discover(load_spec(args.spec), set(args.allow)),
                    args.base_url, os.getenv("API_CONNECT_BEARER_TOKEN")).server()
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
