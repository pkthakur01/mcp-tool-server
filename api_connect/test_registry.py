import asyncio
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
from .demo_api import Handler
from .platform.registry import load_registry
from .platform.workflow import WorkflowRunner

ROOT=Path(__file__).parent
CONFIG=ROOT/"platform/example.json"
PLAN=json.loads((ROOT/"platform/example-plan.json").read_text())

class RegistryTests(unittest.IsolatedAsyncioTestCase):
    async def test_namespace_routing_and_credentials(self):
        calls=[]
        def factory(namespace):
            def respond(req):
                calls.append((namespace,str(req.url),req.headers.get("authorization")))
                return httpx.Response(200,json={"id":"P-100","stock":18})
            return httpx.MockTransport(respond)
        with tempfile.TemporaryDirectory() as folder:
            config=Path(folder)/"config.json"
            payload=json.loads(CONFIG.read_text())
            for item in payload["integrations"]:
                item["spec"]=str(ROOT/"example.yaml")
                item["token_env"]=item["namespace"].upper()+"_TOKEN"
            config.write_text(json.dumps(payload))
            registry=load_registry(config,{"INVENTORY_TOKEN":"one","WAREHOUSE_TOKEN":"two"},factory)
            result=await WorkflowRunner(registry.execute,registry.operations).run(PLAN)
            self.assertEqual(result["results"]["warehouse"]["data"]["stock"],18)
            self.assertEqual(calls,[("inventory","http://127.0.0.1:8765/products/P-100","Bearer one"),("warehouse","http://127.0.0.1:8766/products/P-100","Bearer two")])
            with self.assertRaises(ValueError):
                await registry.execute("get_product",{})
            with self.assertRaises(ValueError):
                load_registry(config,{},factory)

    async def test_two_real_http_upstreams(self):
        servers=[ThreadingHTTPServer(("127.0.0.1",0),Handler) for _ in range(2)]
        threads=[threading.Thread(target=s.serve_forever,daemon=True) for s in servers]
        for t in threads:t.start()
        try:
            with tempfile.TemporaryDirectory() as folder:
                config=Path(folder)/"config.json"
                payload=json.loads(CONFIG.read_text())
                for item,server in zip(payload["integrations"],servers):
                    item["spec"]=str(ROOT/"example.yaml")
                    item["base_url"]=f"http://127.0.0.1:{server.server_port}"
                config.write_text(json.dumps(payload))
                registry=load_registry(config)
                result=await WorkflowRunner(registry.execute,registry.operations).run(PLAN)
                self.assertEqual(len(result["results"]),2)
        finally:
            for s,t in zip(servers,threads):
                await asyncio.to_thread(s.shutdown)
                s.server_close();t.join(3)

    async def test_registry_duplicate_and_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            config=Path(folder)/"config.json"
            payload=json.loads(CONFIG.read_text())
            for item in payload["integrations"]:item["spec"]=str(ROOT/"example.yaml");item["namespace"]="same"
            config.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError,"Duplicate"):
                load_registry(config)
