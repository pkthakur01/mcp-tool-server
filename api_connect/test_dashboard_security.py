"""Phase 5 authentication, persistence, audit and abuse-control tests."""
import asyncio
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from .dashboard.app import create_app
from .dashboard.security import COOKIE, SESSION_SECONDS
from .dashboard.store import WorkspaceStore, MAX_EVENTS

ROOT = Path(__file__).parent
PASSWORD = "local-test-password-only"
UPSTREAM_TOKEN = "upstream-secret-never-store"
BASE = "http://127.0.0.1:8765"


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


class SecureDashboardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name)/"workspace.db"
        self.clock = Clock()
        self.calls = []

    def app(self, **overrides):
        def upstream(request):
            self.calls.append(request)
            return httpx.Response(200, json={"private": "response-secret"})
        opts = dict(password=PASSWORD, database=self.db, clock=self.clock,
                    token=UPSTREAM_TOKEN, transport=httpx.MockTransport(upstream))
        opts.update(overrides)
        return create_app(ROOT/"example.yaml", BASE, **opts)

    def csrf(self, client):
        return {"X-Workspace-Token": re.search('name="workspace-token" content="([^"]+)"', client.get("/").text)[1]}

    def login(self, client, headers):
        result = client.post("/api/login", json={"password": PASSWORD}, headers=headers)
        self.assertEqual(result.status_code, 200)
        self.assertIn("HttpOnly", result.headers["set-cookie"])
        self.assertIn("SameSite=strict", result.headers["set-cookie"])
        return result

    def select(self, client, headers, revision=1):
        r = client.post("/api/selection", json={"revision": revision, "selected": ["get_product"]}, headers=headers)
        self.assertEqual(r.status_code, 200)
        return r.json()["revision"]

    def execute(self, client, headers, revision):
        return client.post("/api/execute", json={"revision": revision, "name": "get_product",
                          "arguments": {"product_id": "argument-secret"}}, headers=headers)

    def test_session_required_even_with_csrf(self):
        with TestClient(self.app(), base_url=BASE) as client:
            h = self.csrf(client)
            for route in ("workspace", "audit"):
                self.assertEqual(client.get("/api/"+route, headers=h).status_code, 401)
            self.assertEqual(client.post("/api/execute", json={}, headers=h).status_code, 401)
            self.assertEqual(client.post("/api/login", json={"password": PASSWORD}, headers={**h, "Origin": "https://evil.example"}).status_code, 403)
            self.login(client, h)
            self.assertEqual(client.get("/api/workspace", headers=h).status_code, 200)
            self.assertEqual(client.get("/api/workspace").status_code, 403)

    def test_logout_revokes_cookie(self):
        with TestClient(self.app(), base_url=BASE) as client:
            h = self.csrf(client)
            self.login(client, h)
            old = client.cookies.get(COOKIE)
            self.assertEqual(client.post("/api/logout", json={}, headers=h).status_code, 200)
            client.cookies.set(COOKIE, old)
            self.assertEqual(client.get("/api/workspace", headers=h).status_code, 401)

    def test_expiry_and_login_rotation(self):
        with TestClient(self.app(), base_url=BASE) as client:
            h = self.csrf(client)
            self.login(client, h)
            old = client.cookies.get(COOKIE)
            self.login(client, h)
            new = client.cookies.get(COOKIE)
            self.assertNotEqual(old, new)
            # Separate client headers avoid ambiguous duplicate cookies.
            client.cookies.clear()
            self.assertEqual(client.get("/api/workspace", headers={**h, "Cookie":COOKIE+"="+old}).status_code,401)
            client.cookies.set(COOKIE, new)
            self.clock.now += SESSION_SECONDS + 1
            self.assertEqual(client.get("/api/workspace", headers=h).status_code, 401)

    def test_bad_password_and_login_limit_recovery(self):
        with TestClient(self.app(login_limit=2), base_url=BASE) as client:
            h = self.csrf(client)
            for _ in range(2):
                self.assertEqual(client.post("/api/login", json={"password": "wrong"}, headers=h).status_code, 401)
            r = client.post("/api/login", json={"password": PASSWORD}, headers=h)
            self.assertEqual(r.status_code, 429)
            self.assertEqual(r.headers["Retry-After"], "60")
            self.clock.now += 61
            self.login(client, h)

    def test_persistence_restart_and_session_invalidation(self):
        with TestClient(self.app(), base_url=BASE) as client:
            h = self.csrf(client)
            self.login(client, h)
            payload = (ROOT/"integrations/frankfurter/openapi.json").read_bytes()
            r = client.post("/api/import", content=payload, headers={**h, "X-Spec-Suffix": ".json", "X-Spec-Name": "frankfurter.json"})
            self.assertEqual(r.status_code, 200)
            approved = client.post("/api/selection", json={"revision": r.json()["revision"], "selected": ["getRate"]}, headers=h)
            self.assertEqual(approved.status_code, 200)
            old = client.cookies.get(COOKIE)
        with TestClient(self.app(), base_url=BASE) as client:
            h = self.csrf(client)
            self.assertEqual(client.get("/api/workspace", headers={**h, "Cookie":COOKIE+"="+old}).status_code,401)
            self.login(client, h)
            ws = client.get("/api/workspace", headers=h).json()
            self.assertEqual(ws["filename"], "frankfurter.json")
            self.assertEqual(ws["selected"], ["getRate"])
            self.assertEqual(ws["revision"], approved.json()["revision"])
            self.assertEqual(ws["baseUrl"], BASE)
            events = client.get("/api/audit", headers=h).json()["events"]
            self.assertIn("import", [e["action"] for e in events])
        if os.name == "posix":
            self.assertEqual(self.db.stat().st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(ValueError, "different upstream"):
            create_app(ROOT/"example.yaml","http://127.0.0.1:9999",password=PASSWORD,database=self.db)

    def test_rate_limit_and_audit_redaction(self):
        with TestClient(self.app(execute_limit=1), base_url=BASE) as client:
            h = self.csrf(client)
            self.login(client, h)
            rev = self.select(client, h)
            self.assertEqual(self.execute(client,h,rev).status_code,200)
            self.assertEqual(self.execute(client,h,rev).status_code,429)
            self.assertEqual(len(self.calls),1)
            self.assertEqual(self.calls[0].headers["Authorization"],"Bearer "+UPSTREAM_TOKEN)
            self.clock.now += 61
            self.assertEqual(self.execute(client,h,rev).status_code,200)
            events = client.get("/api/audit",headers=h).json()["events"]
            self.assertIn("rate_limited",[e["outcome"] for e in events])
            self.assertIn("success",[e["outcome"] for e in events if e["action"]=="execute"])
            serialized=json.dumps(events)
            for value in (PASSWORD,UPSTREAM_TOKEN,"argument-secret","response-secret",client.cookies.get(COOKIE)):
                self.assertNotIn(value,serialized)
        for value in (PASSWORD,UPSTREAM_TOKEN,"argument-secret","response-secret"):
            self.assertNotIn(value.encode(),self.db.read_bytes())

    def test_rejected_mutations_audited(self):
        with TestClient(self.app(), base_url=BASE) as client:
            h = self.csrf(client)
            self.login(client,h)
            self.assertEqual(client.post("/api/selection",json={"revision":1,"selected":["not-a-tool"]},headers=h).status_code,400)
            self.assertEqual(client.post("/api/import",content=b"bad",headers={**h,"X-Spec-Suffix":".json"}).status_code,400)
            events=client.get("/api/audit",headers=h).json()["events"]
            self.assertTrue(any(e["action"]=="selection" and e["outcome"]=="rejected" for e in events))
            self.assertNotIn("not-a-tool",json.dumps(events))

    def test_weak_password_rejected(self):
        with self.assertRaisesRegex(ValueError,"password"):
            self.app(password="short")

    def test_audit_retention_and_atomic_conflict(self):
        store=WorkspaceStore(self.db,BASE)
        try:
            store.initialize({"spec":{},"filename":"demo.json","selected":set(),"revision":1})
            for _ in range(MAX_EVENTS+2):
                store.event("login","denied")
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM audit").fetchone()[0],MAX_EVENTS)
            self.assertEqual(len(store.events()),100)
            with self.assertRaises(RuntimeError):
                store.save({"spec":{},"filename":"bad.json","selected":set(),"revision":9},8,"import")
            self.assertEqual(store.load()["filename"],"demo.json")
            self.assertNotIn("import",[e["action"] for e in store.events()])
        finally:
            store.close()


class ConcurrentExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_four_inflight_limit_and_recovery(self):
        gate = asyncio.Event()
        four_entered = asyncio.Event()
        calls = 0

        async def upstream(request):
            nonlocal calls
            calls += 1
            if calls == 4:
                four_entered.set()
            await gate.wait()
            return httpx.Response(200, json={"ok": True})

        app = create_app(ROOT/"example.yaml", BASE, password=PASSWORD,
                         transport=httpx.MockTransport(upstream))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url=BASE) as client:
                page = await client.get("/")
                h={"X-Workspace-Token":re.search('name="workspace-token" content="([^"]+)"',page.text)[1]}
                self.assertEqual((await client.post("/api/login",json={"password":PASSWORD},headers=h)).status_code,200)
                self.assertEqual((await client.post("/api/selection",json={"revision":1,"selected":["get_product"]},headers=h)).status_code,200)
                payload={"revision":2,"name":"get_product","arguments":{"product_id":"P-100"}}
                async def invoke():
                    return await client.post("/api/execute",json=payload,headers=h)
                tasks=[asyncio.create_task(invoke()) for _ in range(4)]
                try:
                    await asyncio.wait_for(four_entered.wait(),5)
                    self.assertEqual((await invoke()).status_code,429)
                    self.assertEqual(calls,4)
                finally:
                    gate.set()
                    results=await asyncio.gather(*tasks)
                self.assertTrue(all(r.status_code==200 for r in results))
                self.assertEqual((await invoke()).status_code,200)
                self.assertEqual(calls,5)


if __name__ == "__main__":
    unittest.main()
