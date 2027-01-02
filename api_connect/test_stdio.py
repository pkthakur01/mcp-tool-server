"""Exercise native MCP stdio and a live independent HTTP server."""
import sys
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from .demo_api import Handler


class StdioIntegrationTest(unittest.IsolatedAsyncioTestCase):
    async def test_roundtrip(self):
        service = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=service.serve_forever, daemon=True)
        worker.start()
        try:
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "api_connect", "--spec",
                      str(Path(__file__).with_name("example.json").resolve()),
                      "--base-url", f"http://127.0.0.1:{service.server_port}",
                      "--allow", "get_product", "list_products"],
            )
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as client:
                    await client.initialize()
                    self.assertEqual({t.name for t in (await client.list_tools()).tools},
                                     {"get_product", "list_products"})
                    result = await client.call_tool("get_product", {"product_id": "P-100"})
                    self.assertFalse(result.isError)
                    self.assertEqual(result.structuredContent["data"]["stock"], 18)
        finally:
            service.shutdown()
            service.server_close()
            worker.join()


if __name__ == "__main__":
    unittest.main()
