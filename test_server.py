import unittest
from mcp.shared.memory import create_connected_server_and_client_session
from server import mcp,search_knowledge,get_article,assess_ticket

class ToolTests(unittest.TestCase):
    def test_search(self):
        self.assertEqual(search_knowledge("refund")[0]["source"],"refund")
    def test_unknown_article(self):
        self.assertFalse(get_article("missing")["found"])
    def test_ticket_is_advisory(self):
        r=assess_ticket("Outage","all users affected")
        self.assertEqual(r["priority"],"high")
        self.assertFalse(r["executed_action"])

class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_mcp_list_and_call(self):
        async with create_connected_server_and_client_session(mcp) as session:
            tools=await session.list_tools()
            self.assertIn("search_knowledge",{t.name for t in tools.tools})
            result=await session.call_tool("get_article",{"article_id":"refund"})
            self.assertFalse(result.isError)
            self.assertIn("refund",str(result))
            bad=await session.call_tool("search_knowledge",{"query":"refund","limit":999})
            self.assertTrue(bad.isError)
            resources=await session.list_resources()
            self.assertTrue(any(str(r.uri)=="knowledge://catalog" for r in resources.resources))
            prompts=await session.list_prompts()
            self.assertIn("support_review",{p.name for p in prompts.prompts})
