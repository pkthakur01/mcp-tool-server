"""Remote MCP protocol, authorization, admission controls and redaction tests."""
import asyncio
import unittest
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from starlette.testclient import TestClient

from .remote.app import create_app, RemoteBridge, DEFAULT_HOSTS, MAX_BODY
from .remote.__main__ import render_demo_settings
from .bridge import discover
from .spec import load_spec

ROOT=Path(__file__).parent
TOKEN="test-remote-client-token-0123456789"
UPSTREAM="test-upstream-token-secret"
BASE="http://127.0.0.1:8765"
HEADERS={"Authorization":"Bearer "+TOKEN,"Accept":"application/json, text/event-stream",
         "Content-Type":"application/json","MCP-Protocol-Version":"2025-06-18"}


def message(method,params=None,id=1):
    return {"jsonrpc":"2.0","id":id,"method":method,"params":params or {}}


class Clock:
    now=100.0
    def __call__(self):
        return self.now


class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.clock=Clock()
        self.requests=[]
        def upstream(request):
            self.requests.append(request)
            return httpx.Response(200,json={"stock":18,"private":"response-secret"})
        self.transport=httpx.MockTransport(upstream)

    def app(self,**overrides):
        opts=dict(client_token=TOKEN,upstream_token=UPSTREAM,transport=self.transport,clock=self.clock)
        opts.update(overrides)
        return create_app(ROOT/"example.yaml",BASE,["get_product","list_products"],**opts)

    def test_auth_host_origin_and_isolation(self):
        with TestClient(self.app(),base_url=BASE) as c:
            self.assertEqual(c.get("/healthz").json(),{"status":"ok"})
            self.assertEqual(c.get("/healthz",headers={"host":"attacker.test"}).status_code,421)
            for method in ("GET","POST","DELETE","OPTIONS","PATCH"):
                r=c.request(method,"/mcp")
                self.assertEqual(r.status_code,401)
                self.assertIn("Bearer",r.headers["www-authenticate"])
            self.assertEqual(c.post("/mcp",headers={**HEADERS,"Authorization":"Bearer invalid"},json=message("tools/list")).status_code,401)
            self.assertEqual(c.post("/mcp",headers={**HEADERS,"Host":"attacker.test"},json=message("tools/list")).status_code,421)
            self.assertEqual(c.post("/mcp",headers={**HEADERS,"Origin":"https://attacker.test"},json=message("tools/list")).status_code,403)
            self.assertEqual(c.get("/api/workspace").status_code,404)
            self.assertEqual(c.post("/api/import").status_code,404)
            self.assertEqual(self.requests,[])

    def test_custom_host(self):
        with TestClient(self.app(allowed_hosts=("mcp.example.test",)),base_url="https://mcp.example.test") as c:
            r=c.post("/mcp",headers=HEADERS,json=message("tools/list"))
            self.assertEqual(r.status_code,200)
            self.assertEqual({t["name"] for t in r.json()["result"]["tools"]},{"get_product","list_products"})

    def test_oversize(self):
        with TestClient(self.app(),base_url=BASE) as c:
            r=c.post("/mcp",headers=HEADERS,content=b" "*(MAX_BODY+1))
            self.assertEqual(r.status_code,413,r.text)
            self.assertEqual(self.requests,[])

    def test_request_limit_and_recovery(self):
        with TestClient(self.app(request_limit=1),base_url=BASE) as c:
            self.assertEqual(c.post("/mcp",headers=HEADERS,json=message("tools/list")).status_code,200)
            r=c.post("/mcp",headers=HEADERS,json=message("tools/list"))
            self.assertEqual(r.status_code,429)
            self.assertEqual(r.headers["retry-after"],"60")
            self.clock.now+=61
            self.assertEqual(c.post("/mcp",headers=HEADERS,json=message("tools/list")).status_code,200)

    def test_tool_rate_limit_and_redacted_audit(self):
        with TestClient(self.app(execute_limit=1),base_url=BASE) as c:
            payload=message("tools/call",{"name":"get_product","arguments":{"product_id":"argument-secret"}})
            with self.assertLogs("api_connect.remote.audit",level="INFO") as logs:
                r=c.post("/mcp",headers=HEADERS,json=payload)
                self.assertEqual(r.status_code,200)
                self.assertFalse(r.json()["result"]["isError"])
                self.assertEqual(r.json()["result"]["structuredContent"]["data"]["stock"],18)
                limited=c.post("/mcp",headers=HEADERS,json=payload)
                self.assertTrue(limited.json()["result"]["isError"])
                self.assertIn("rate limit",limited.json()["result"]["content"][0]["text"])
            self.assertEqual(len(self.requests),1)
            self.assertEqual(self.requests[0].headers["Authorization"],"Bearer "+UPSTREAM)
            for value in (TOKEN,UPSTREAM,"argument-secret","response-secret"):
                self.assertNotIn(value," ".join(logs.output))
            self.clock.now+=61
            self.assertFalse(c.post("/mcp",headers=HEADERS,json=payload).json()["result"]["isError"])

    def test_unapproved_tool_and_traversal_not_sent(self):
        with TestClient(self.app(),base_url=BASE) as c:
            for name,args in [("create_product",{}),("get_product",{"product_id":"../private"})]:
                result=c.post("/mcp",headers=HEADERS,json=message("tools/call",{"name":name,"arguments":args}))
                self.assertTrue(result.json()["result"]["isError"])
            self.assertEqual(self.requests,[])

    def test_invalid_configuration_fails_closed(self):
        for kwargs in ({"client_token":"short"},{"client_token":None},{"allowed_hosts":("*",)},{"upstream_token":TOKEN}):
            with self.assertRaises(ValueError):
                self.app(**kwargs)

    def test_render_managed_host_and_port_validation(self):
        env={"RENDER":"true","RENDER_EXTERNAL_HOSTNAME":"psstack-demo-123.onrender.com",
             "PORT":"8790","API_CONNECT_RENDER_CUSTOM_HOST":"mcp.psstack.dev"}
        port,hosts=render_demo_settings(env)
        self.assertEqual(port,8790)
        self.assertIn("psstack-demo-123.onrender.com",hosts)
        self.assertIn("mcp.psstack.dev",hosts)
        with TestClient(self.app(allowed_hosts=hosts),base_url="https://psstack-demo-123.onrender.com") as c:
            self.assertEqual(c.get("/healthz").status_code,200)
            self.assertEqual(c.get("/healthz",headers={"Host":"mcp.psstack.dev"}).status_code,200)
            self.assertEqual(c.get("/healthz",headers={"Host":"wrong.onrender.com"}).status_code,421)
        for updates in ({"RENDER":"false"},{"RENDER_EXTERNAL_HOSTNAME":"attacker.example"},
                        {"RENDER_EXTERNAL_HOSTNAME":"*.onrender.com"},{"PORT":"bad"},
                        {"API_CONNECT_RENDER_CUSTOM_HOST":"attacker.example"}):
            with self.assertRaises(ValueError):
                render_demo_settings({**env,**updates})


class NativeMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_protocol_and_chunked_limit(self):
        app=create_app(ROOT/"example.yaml",BASE,["get_product","list_products"],client_token=TOKEN,
                       transport=httpx.MockTransport(lambda req:httpx.Response(200,json={"stock":18})))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),headers=HEADERS,base_url=BASE) as http:
                async def chunks():
                    yield b" "*32_000
                    yield b" "*32_001
                r=await http.post("/mcp",content=chunks())
                self.assertEqual(r.status_code,413,r.text)
                async with streamable_http_client(BASE+"/mcp",http_client=http) as (read,write,_):
                    async with ClientSession(read,write) as session:
                        initial=await session.initialize()
                        self.assertEqual(initial.serverInfo.name,"psstack-api-connect")
                        tools=await session.list_tools()
                        self.assertEqual({t.name for t in tools.tools},{"get_product","list_products"})
                        result=await session.call_tool("get_product",{"product_id":"P-100"})
                        self.assertFalse(result.isError)
                        self.assertEqual(result.structuredContent["data"]["stock"],18)

    async def test_concurrent_tool_cap(self):
        gate=asyncio.Event()
        entered=asyncio.Event()
        calls=0
        async def upstream(request):
            nonlocal calls
            calls+=1
            if calls==4:
                entered.set()
            await gate.wait()
            return httpx.Response(200,json={"stock":18})
        bridge=RemoteBridge(discover(load_spec(ROOT/"example.yaml"),{"get_product"}),BASE,
                            transport=httpx.MockTransport(upstream))
        tasks=[asyncio.create_task(bridge.execute("get_product",{"product_id":"P-100"})) for _ in range(4)]
        try:
            await asyncio.wait_for(entered.wait(),5)
            with self.assertRaisesRegex(ValueError,"active"):
                await bridge.execute("get_product",{"product_id":"P-100"})
            self.assertEqual(calls,4)
        finally:
            gate.set()
            await asyncio.gather(*tasks)
        await bridge.execute("get_product",{"product_id":"P-100"})
        self.assertEqual(calls,5)


if __name__=="__main__":
    unittest.main()
