import json
import unittest
import os
import ssl
from unittest.mock import patch
from pathlib import Path
import httpx
from mcp.shared.memory import create_connected_server_and_client_session
from .bridge import Bridge, discover, load_spec

SPEC = Path(__file__).with_name("example.json")


class DiscoveryTests(unittest.TestCase):
    def test_allowlist(self):
        ops = discover(load_spec(SPEC), {"get_product"})
        self.assertEqual(list(ops), ["get_product"])
        self.assertEqual(ops["get_product"].schema["required"], ["product_id"])

    def test_mutation_rejected(self):
        with self.assertRaises(ValueError):
            discover(load_spec(SPEC), {"create_product"})

    def test_remote_http_rejected(self):
        with self.assertRaises(ValueError):
            Bridge({}, "http://example.com")

    def test_proxy_disabled_by_default(self):
        with patch.dict(os.environ, {"HTTPS_PROXY": "http://proxy.example:8080"}):
            bridge = Bridge({}, "https://example.com")
            self.assertIsNone(bridge.proxy)
            self.assertIs(bridge.verify, True)

    def test_operator_proxy_opt_in(self):
        with patch.dict(os.environ, {"HTTPS_PROXY": "http://proxy.example:8080"}, clear=True):
            bridge = Bridge({}, "https://example.com", proxy_from_env=True)
            self.assertEqual(bridge.proxy, "http://proxy.example:8080")
            self.assertIsInstance(bridge.verify, ssl.SSLContext)
            self.assertTrue(bridge.verify.check_hostname)
            self.assertEqual(bridge.verify.verify_mode, ssl.CERT_REQUIRED)

    def test_invalid_proxy_rejected(self):
        with patch.dict(os.environ, {"HTTPS_PROXY": "socks5://proxy.example:8080"}, clear=True):
            with self.assertRaises(ValueError):
                Bridge({}, "https://example.com", proxy_from_env=True)


class TestBridge(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ops = discover(load_spec(SPEC), {"get_product", "list_products"})
        self.requests = []
        def request(req):
            self.requests.append(req)
            return httpx.Response(200, json={"id": "P-100"})
        self.bridge = Bridge(self.ops, "https://example.com/v1",
                             "test-token", httpx.MockTransport(request))

    async def test_mcp_discovery_and_execution(self):
        async with create_connected_server_and_client_session(self.bridge.server()) as client:
            tools = (await client.list_tools()).tools
            self.assertEqual({t.name for t in tools}, set(self.ops))
            result = await client.call_tool("get_product", {"product_id": "P-100"})
            self.assertFalse(result.isError)
            self.assertEqual(result.structuredContent, {"data": {"id": "P-100"}})
            self.assertEqual(str(self.requests[0].url), "https://example.com/v1/products/P-100")
            self.assertEqual(self.requests[0].headers["Authorization"], "Bearer test-token")

    async def test_query(self):
        await self.bridge.execute("list_products", {"in_stock": True})
        self.assertEqual(self.requests[0].url.params["in_stock"], "true")

    async def test_invalid_arguments(self):
        for bad in ({}, {"product_id": "../secret"}, {"product_id": "%2f"},
                    {"product_id": "P-100", "url": "https://evil.invalid"}):
            with self.assertRaises(ValueError):
                await self.bridge.execute("get_product", bad)
        self.assertEqual(self.requests, [])

    async def test_non_allowlisted(self):
        with self.assertRaises(ValueError):
            await self.bridge.execute("create_product", {})

    async def test_redirect_not_followed(self):
        bridge = Bridge(self.ops, "https://example.com", transport=httpx.MockTransport(
            lambda req: httpx.Response(302, headers={"Location": "https://evil.invalid"})))
        with self.assertRaisesRegex(ValueError, "302"):
            await bridge.execute("list_products", {})

    async def test_large_response_rejected(self):
        bridge = Bridge(self.ops, "https://example.com", transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={"large": "x" * 300_000})))
        with self.assertRaisesRegex(ValueError, "limit"):
            await bridge.execute("list_products", {})


if __name__ == "__main__":
    unittest.main()
