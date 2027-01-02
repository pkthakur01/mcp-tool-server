"""Contract tests against a pinned real third-party spec and opt-in live MCP smoke."""
import os
import hashlib
import sys
import time
import unittest
from pathlib import Path

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from .bridge import Bridge, discover, load_spec

SPEC = Path(__file__).parent / "integrations" / "frankfurter" / "openapi.json"
BASE_URL = "https://api.frankfurter.dev/v2"
CASES = {
    "getRate": {"base": "USD", "quote": "INR", "date": "2024-01-15"},
    "getRates": {"base": "USD", "quotes": "INR,EUR", "date": "2024-01-15"},
    "getCurrency": {"code": "USD"},
    "getCurrencies": {"providers": "ECB"},
    "getCoverage": {"base": "USD", "quotes": "INR"},
    "getProvider": {"provider": "ECB"},
}
ALL_GETS = set(CASES) | {"getProviders", "getProviderRate", "getProviderRates"}


class FrankfurterContractTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.spec = load_spec(SPEC)
        self.ops = discover(self.spec, ALL_GETS)

    def test_pinned_spec_checksum(self):
        self.assertEqual(hashlib.sha256(SPEC.read_bytes()).hexdigest(),
                         "c05ec04aa9c62c49939f471f7e8fbcaae92265dd3c7e75b8a70af84c1ce95204")

    def test_all_nine_operations_discovered(self):
        self.assertEqual(set(self.ops), ALL_GETS)
        self.assertEqual(self.ops["getRate"].schema["required"], ["base", "quote"])

    def test_annotations_preserved(self):
        props = self.ops["getRates"].schema["properties"]
        self.assertEqual(props["quotes"]["examples"], ["USD,GBP,JPY"])
        self.assertIn("Comma-separated", props["quotes"]["description"])
        self.assertEqual(props["group"]["enum"], ["week", "month"])

    async def test_real_spec_request_mapping(self):
        seen = []
        def respond(request):
            seen.append(request)
            return httpx.Response(200, json={"rate": 1.0})
        bridge = Bridge(self.ops, BASE_URL, transport=httpx.MockTransport(respond))
        await bridge.execute("getRate", CASES["getRate"])
        self.assertEqual(seen[0].url.path, "/v2/rate/USD/INR")
        self.assertEqual(seen[0].url.params["date"], "2024-01-15")
        await bridge.execute("getRates", CASES["getRates"])
        self.assertEqual(seen[1].url.params["quotes"], "INR,EUR")

    async def test_invalid_date_never_calls_upstream(self):
        seen = []
        def respond(request):
            seen.append(request)
            return httpx.Response(200, json={})
        bridge = Bridge(self.ops, BASE_URL, transport=httpx.MockTransport(respond))
        with self.assertRaises(ValueError):
            await bridge.execute("getRate", {"base": "USD", "quote": "INR", "date": "2024-02-30"})
        self.assertEqual(seen, [])


@unittest.skipUnless(os.getenv("API_CONNECT_LIVE_TEST") == "1",
                     "Live external smoke is opt-in")
class FrankfurterLiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_six_real_mcp_operations(self):
        proxy_env = {key: os.environ[key] for key in ("HTTPS_PROXY", "SSL_CERT_FILE")
                     if key in os.environ}
        extra_args = ["--proxy-from-env"] if "HTTPS_PROXY" in proxy_env else []
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "api_connect", "--spec", str(SPEC.resolve()),
                  "--base-url", BASE_URL, *extra_args, "--allow", *CASES],
            env=proxy_env,
        )
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                self.assertEqual({t.name for t in (await client.list_tools()).tools},
                                 set(CASES))
                for name, args in CASES.items():
                    with self.subTest(operation=name):
                        started = time.perf_counter()
                        result = await client.call_tool(name, args)
                        elapsed = time.perf_counter() - started
                        self.assertFalse(result.isError, result.content)
                        data = result.structuredContent["data"]
                        if name == "getRate":
                            self.assertGreater(data["rate"], 0)
                            self.assertEqual(data["base"], "USD")
                            self.assertEqual(data["quote"], "INR")
                        elif name == "getRates":
                            self.assertTrue(data)
                            self.assertEqual({r["quote"] for r in data}, {"INR", "EUR"})
                        elif name == "getCurrencies":
                            self.assertIsInstance(data, list)
                            self.assertTrue(data)
                        elif name == "getCoverage":
                            self.assertTrue(data["start_date"])
                            self.assertTrue(data["end_date"])
                        else:
                            self.assertIsInstance(data, dict)
                            self.assertTrue(data)
                        print(f"LIVE {name}: OK ({elapsed:.3f}s)", flush=True)


if __name__ == "__main__":
    unittest.main()
