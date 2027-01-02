import unittest
from pathlib import Path

import httpx
from .bridge import discover
from .spec import load_spec
from .platform.auth import APIKey,ClientCredentials
from .platform.mutations import ApprovalBook,WriteExecutor,discover_writes
from .platform.resilience import ResilientBridge

ROOT=Path(__file__).parent
BASE="http://127.0.0.1:8765"
SPEC={"openapi":"3.1.0","paths":{"/products":{"post":{"operationId":"create",
       "requestBody":{"required":True,"content":{"application/json":{"schema":{"type":"object","properties":{"name":{"type":"string"}},"required":["name"],"additionalProperties":False}}}}}},
       "/products/{id}":{"parameters":[{"name":"id","in":"path","required":True,"schema":{"type":"string"}}],
           "put":{"operationId":"replace"},"patch":{"operationId":"update"},"delete":{"operationId":"remove"}}}}
KEY="test-idempotency-key-123"
PAYLOAD={"arguments":{},"body":{"name":"Keyboard"}}

class AdvancedTests(unittest.IsolatedAsyncioTestCase):
    async def test_mutations_require_exact_one_time_approval(self):
        calls=[]
        def respond(req):calls.append(req);return httpx.Response(201,json={"ok":True})
        ops=discover_writes(SPEC,{"create","replace","update","remove"})
        book=ApprovalBook()
        writer=WriteExecutor(ops,BASE,book,transport=httpx.MockTransport(respond))
        token=book.approve("a","create",PAYLOAD,KEY)
        for actor,payload in [("b",PAYLOAD),("a",{"arguments":{},"body":{"name":"Other"}})]:
            with self.assertRaises(ValueError):await writer.execute(actor,"create",payload,KEY,token)
        self.assertEqual(calls,[])
        result=await writer.execute("a","create",PAYLOAD,KEY,token)
        self.assertEqual(result["status"],201)
        self.assertEqual(calls[0].method,"POST")
        self.assertEqual(calls[0].headers["Idempotency-Key"],KEY)
        with self.assertRaises(ValueError):await writer.execute("a","create",PAYLOAD,KEY,token)
        self.assertEqual(len(calls),1)
        for method,name in [("PUT","replace"),("PATCH","update"),("DELETE","remove")]:
            payload={"arguments":{"id":"P-100"}}
            key=KEY+name
            approval=book.approve("a",name,payload,key)
            await writer.execute("a",name,payload,key,approval)
            self.assertEqual(calls[-1].method,method)

    async def test_invalid_body_expiry_and_no_retry(self):
        now=[0]
        book=ApprovalBook(lambda:now[0])
        calls=[]
        def respond(req):calls.append(req);return httpx.Response(503)
        writer=WriteExecutor(discover_writes(SPEC,{"create"}),BASE,book,transport=httpx.MockTransport(respond))
        with self.assertRaises(ValueError):writer.validate("create",{"arguments":{},"body":{"name":"x","extra":1}})
        expired=book.approve("a","create",PAYLOAD,KEY);now[0]=121
        with self.assertRaises(ValueError):await writer.execute("a","create",PAYLOAD,KEY,expired)
        token=book.approve("a","create",PAYLOAD,KEY)
        with self.assertRaises(ValueError):await writer.execute("a","create",PAYLOAD,KEY,token)
        self.assertEqual(len(calls),1)
        with self.assertRaises(ValueError):book.approve("a","create",PAYLOAD,KEY)

    async def test_oauth_cache_and_api_key(self):
        calls=[]
        def respond(req):
            calls.append(req)
            return httpx.Response(200,json={"access_token":"access-token","token_type":"Bearer","expires_in":60})
        auth=ClientCredentials(BASE+"/token","client","secret",transport=httpx.MockTransport(respond))
        self.assertEqual(await auth.headers(),{"Authorization":"Bearer access-token"})
        self.assertEqual(await auth.headers(),{"Authorization":"Bearer access-token"})
        self.assertEqual(len(calls),1)
        self.assertIn(b"grant_type=client_credentials",calls[0].content)
        self.assertEqual(await APIKey("X-API-Key","secret").headers(),{"X-API-Key":"secret"})
        with self.assertRaises(ValueError):await APIKey("X-Forwarded-Host","secret").headers()

    async def test_retry_and_circuit_recovery(self):
        now=[100];calls=[]
        def respond(req):
            calls.append(req)
            return httpx.Response(503) if len(calls)<=3 else httpx.Response(200,json={"ok":True})
        async def sleep(delay):pass
        bridge=ResilientBridge(discover(load_spec(ROOT/"example.yaml"),{"get_product"}),BASE,
            transport=httpx.MockTransport(respond),clock=lambda:now[0],sleep=sleep)
        for _ in range(2):
            with self.assertRaises(ValueError):await bridge.execute("get_product",{"product_id":"P-100"})
        with self.assertRaisesRegex(ValueError,"Circuit"):await bridge.execute("get_product",{"product_id":"P-100"})
        self.assertEqual(len(calls),3)
        now[0]+=31
        self.assertEqual((await bridge.execute("get_product",{"product_id":"P-100"}))["data"],{"ok":True})
