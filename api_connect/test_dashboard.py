"""Offline request-level dashboard tests, including security boundaries."""
import re
import threading
from http.server import ThreadingHTTPServer
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
import httpx
from .dashboard.app import create_app
from .demo_api import Handler

ROOT = Path(__file__).parent
PASSWORD = "test-only-operator-password"


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        def respond(req):
            self.requests.append(req)
            return httpx.Response(200, json={"id": "P-100", "stock": 18})
        app = create_app(ROOT / "example.yaml", "http://127.0.0.1:8765",
                         transport=httpx.MockTransport(respond), password=PASSWORD)
        self.client = TestClient(app, base_url="http://127.0.0.1")
        page = self.client.get("/")
        token = re.search('name="workspace-token" content="([^"]+)"', page.text)[1]
        self.headers = {"X-Workspace-Token": token}
        self.assertEqual(self.client.post("/api/login",json={"password":PASSWORD},headers=self.headers).status_code,200)

    def post(self, route, data):
        return self.client.post("/api/"+route, json=data, headers=self.headers)

    def workspace(self):
        return self.client.get("/api/workspace", headers=self.headers).json()

    def approve(self, names):
        return self.post("selection", {"revision": self.workspace()["revision"], "selected": names})

    def test_page_and_assets(self):
        p = self.client.get("/")
        self.assertIn("frame-ancestors 'none'", p.headers["content-security-policy"])
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)
        self.assertIn("Connect your API", p.text)

    def test_requires_workspace_token(self):
        self.assertEqual(self.client.get("/api/workspace").status_code, 403)
        self.assertEqual(self.client.post("/api/selection", json={}).status_code, 403)

    def test_rejects_foreign_host_and_origin(self):
        self.assertEqual(self.client.get("/", headers={"Host":"evil.example"}).status_code, 400)
        self.assertEqual(self.client.post("/api/selection", json={},
                        headers={**self.headers,"Origin":"https://evil.example"}).status_code, 403)

    def test_catalog_and_mutations_blocked(self):
        self.assertEqual(len(self.workspace()["operations"]), 3)
        self.assertEqual(self.approve(["create_product"]).status_code, 400)
        self.assertEqual(self.requests, [])

    def test_execute_requires_selection(self):
        self.assertEqual(self.post("execute", {"revision":1,"name":"get_product",
                                               "arguments":{"product_id":"P-100"}}).status_code,403)
        self.assertEqual(self.requests, [])

    def test_approved_roundtrip(self):
        approved = self.approve(["get_product"])
        self.assertEqual(approved.status_code,200)
        rev = approved.json()["revision"]
        response = self.post("execute", {"revision":rev,"name":"get_product",
                                         "arguments":{"product_id":"P-100"}})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()["result"]["data"]["stock"],18)
        self.assertEqual(str(self.requests[0].url),"http://127.0.0.1:8765/products/P-100")

    def test_invalid_arguments_never_sent(self):
        rev=self.approve(["get_product"]).json()["revision"]
        self.assertEqual(self.post("execute",{"revision":rev,"name":"get_product","arguments":{"product_id":"../x"}}).status_code,400)
        self.assertEqual(self.requests,[])

    def test_stale_revision_rejected(self):
        self.approve(["get_product"])
        self.assertEqual(self.post("execute",{"revision":1,"name":"get_product","arguments":{}}).status_code,409)

    def test_import_resets_approval_and_preserves_target(self):
        self.approve(["get_product"])
        spec=(ROOT/"integrations/frankfurter/openapi.json").read_bytes()
        result=self.client.post("/api/import",content=spec,headers={**self.headers,
             "X-Spec-Suffix":".json","X-Spec-Name":"frankfurter.json"})
        self.assertEqual(result.status_code,200)
        data=result.json()
        self.assertEqual(len(data["operations"]),9)
        self.assertEqual(data["selected"],[])
        self.assertEqual(data["baseUrl"],"http://127.0.0.1:8765")

    def test_invalid_import_keeps_workspace(self):
        result=self.client.post("/api/import",content=b"a: &a [1, *a]",headers={**self.headers,"X-Spec-Suffix":".yaml"})
        self.assertEqual(result.status_code,400)
        self.assertEqual(self.workspace()["revision"],1)

    def test_actual_http_upstream(self):
        upstream=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=upstream.serve_forever,daemon=True)
        thread.start()
        try:
            client=TestClient(create_app(ROOT/"example.yaml",f"http://127.0.0.1:{upstream.server_port}", password=PASSWORD),base_url="http://127.0.0.1")
            token=re.search('name="workspace-token" content="([^"]+)"',client.get("/").text)[1]
            headers={"X-Workspace-Token":token}
            self.assertEqual(client.post("/api/login",json={"password":PASSWORD},headers=headers).status_code,200)
            rev=client.post("/api/selection",json={"revision":1,"selected":["get_product"]},headers=headers).json()["revision"]
            response=client.post("/api/execute",json={"revision":rev,"name":"get_product","arguments":{"product_id":"P-100"}},headers=headers)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json()["result"]["data"]["stock"],18)
        finally:
            upstream.shutdown()
            upstream.server_close()
            thread.join(5)

    def test_upload_limit(self):
        result=self.client.post("/api/import",content=b" " * 1_000_001,headers={**self.headers,"X-Spec-Suffix":".json"})
        self.assertEqual(result.status_code,413)


if __name__=="__main__":
    unittest.main()
