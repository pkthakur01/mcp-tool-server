"""Native MCP HTTP client smoke/demo; reads client credential only from environment."""
import argparse
import asyncio
import os
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def exercise(url,token):
    target=urlsplit(url)
    if target.scheme!="https" and not (target.scheme=="http" and target.hostname in {"127.0.0.1","localhost","::1"}):
        raise ValueError("Use HTTPS except on loopback")
    if target.username or target.password or target.query or target.fragment:
        raise ValueError("MCP URL must not contain credentials, queries or fragments")
    async with httpx.AsyncClient(headers={"Authorization":"Bearer "+token},trust_env=False,
                               follow_redirects=False,timeout=20) as http:
        async with streamable_http_client(url,http_client=http) as (read,write,_):
            async with ClientSession(read,write) as session:
                await session.initialize()
                listed=await session.list_tools()
                names={tool.name for tool in listed.tools}
                assert names=={"get_product","list_products"},names
                product=await session.call_tool("get_product",{"product_id":"P-100"})
                assert not product.isError,product
                assert product.structuredContent["data"]["stock"]==18,product
                stock=await session.call_tool("list_products",{"in_stock":True})
                assert not stock.isError and len(stock.structuredContent["data"])==1,stock
                print("PASS: initialized MCP over HTTP, listed two tools, read product and filtered inventory")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--url",default="http://127.0.0.1:8790/mcp")
    args=parser.parse_args()
    token=os.getenv("API_CONNECT_MCP_TOKEN")
    if not token:
        parser.error("Set API_CONNECT_MCP_TOKEN")
    asyncio.run(exercise(args.url,token))


if __name__=="__main__":
    main()
