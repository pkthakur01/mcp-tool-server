import unittest
from pathlib import Path
import httpx
from .bridge import Bridge, discover
from .spec import load_spec
from .platform.workflow import WorkflowRunner, OpenAICompatiblePlanner, validate_plan

ROOT=Path(__file__).parent
OPS=discover(load_spec(ROOT/"example.yaml"),{"get_product","list_products"})
PLAN={"steps":[{"id":"first","tool":"get_product","arguments":{"product_id":"P-100"}},
               {"id":"second","tool":"get_product","arguments":{"product_id":{"from":"first","path":"/data/id"}},
                "when":{"value":{"from":"first","path":"/data/stock"},"equals":18}}]}

class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def test_chain_and_condition(self):
        requests=[]
        def call(req):
            requests.append(req)
            return httpx.Response(200,json={"id":"P-100","stock":18})
        bridge=Bridge(OPS,"http://127.0.0.1:8765",transport=httpx.MockTransport(call))
        result=await WorkflowRunner(bridge.execute,OPS).run(PLAN)
        self.assertEqual(len(requests),2)
        self.assertEqual(result["results"]["second"]["data"]["stock"],18)
        result=await WorkflowRunner(bridge.execute,OPS).run({"steps":[PLAN["steps"][0],{**PLAN["steps"][1],"when":{"value":{"from":"first","path":"/data/stock"},"equals":0}}]})
        self.assertEqual(result["trace"][-1]["status"],"skipped")

    async def test_invalid_plan_rejected_before_execution(self):
        for plan in ({"steps":[{"id":"x","tool":"create_product","arguments":{}}]},
                     {"steps":[{"id":"x","tool":"get_product","arguments":{"product_id":{"from":"x","path":"/data"}}}]},
                     {"steps":[PLAN["steps"][0]]*9}):
            with self.assertRaises(ValueError):
                validate_plan(plan,OPS)

    async def test_provider_contract_and_validation(self):
        def call(req):
            self.assertEqual(str(req.url),"http://127.0.0.1:11434/v1/chat/completions")
            self.assertNotIn(b"upstream-secret",req.content)
            return httpx.Response(200,json={"choices":[{"message":{"content":__import__("json").dumps(PLAN)}}]})
        planner=OpenAICompatiblePlanner("http://127.0.0.1:11434/v1","local-model",transport=httpx.MockTransport(call))
        self.assertEqual(await planner.plan("check a product",OPS),PLAN)

    async def test_missing_reference_stops_chain(self):
        calls=[]
        async def execute(name,args):
            calls.append(name)
            return {"data":{}}
        with self.assertRaises(ValueError):
            await WorkflowRunner(execute,OPS).run(PLAN)
        self.assertEqual(len(calls),1)
