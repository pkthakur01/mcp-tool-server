"""Optional interactive browser test: pip install playwright; playwright install chromium."""
import os
import socket
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import uvicorn
from playwright.sync_api import sync_playwright, expect

from ..demo_api import Handler
from .app import create_app


def main():
    root = Path(__file__).parents[1]
    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    upstream_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    upstream_thread.start()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    app = create_app(root/"example.yaml", f"http://127.0.0.1:{upstream.server_port}", password="browser-test-password")
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(.05)
        if not server.started:
            raise RuntimeError("Dashboard did not start")
        with sync_playwright() as p:
            executable = os.getenv("API_CONNECT_CHROMIUM")
            browser = p.chromium.launch(executable_path=executable if executable else None, headless=True)
            page = browser.new_page(viewport={"width": 1366, "height": 950})
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(f"http://127.0.0.1:{port}")
            page.get_by_label("Operator password").fill("browser-test-password")
            page.get_by_role("button", name="Sign in").click()
            expect(page.locator("#api-title")).to_have_text("Inventory API with reusable components")
            page.get_by_role("checkbox", name="Approve get_product").click()
            expect(page.locator("#approved")).to_have_text("1")
            page.locator("#arguments").fill('{"product_id":"P-100"}')
            page.get_by_role("button", name="Run API request").click()
            expect(page.locator("#result")).to_contain_text('"stock": 18')
            page.get_by_role("tab", name="MCP schema").click()
            expect(page.locator("#schema")).to_contain_text('"inputSchema"')
            expect(page.locator("#config")).to_contain_text('"get_product"')
            if screenshot := os.getenv("API_CONNECT_SCREENSHOT"):
                page.screenshot(path=screenshot, full_page=True)
            page.locator("#file").set_input_files(root/"integrations/frankfurter/openapi.json")
            expect(page.locator("#total")).to_have_text("9")
            expect(page.locator("#approved")).to_have_text("0")
            page.get_by_role("button", name="Refresh").click()
            expect(page.locator("#audit-events")).to_contain_text("import")
            page.get_by_role("button", name="Sign out").click()
            expect(page.get_by_role("heading", name="Sign in.")).to_be_visible()
            page.get_by_label("Operator password").fill("browser-test-password")
            page.get_by_role("button", name="Sign in").click()
            expect(page.locator("#total")).to_have_text("9")
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            assert not errors, errors
            browser.close()
        print("PASS: browser import, selection, MCP preview, actual HTTP execution, config export and mobile layout")
    finally:
        server.should_exit = True
        thread.join(10)
        upstream.shutdown()
        upstream.server_close()
        upstream_thread.join(5)
        sock.close()


if __name__ == "__main__":
    main()
