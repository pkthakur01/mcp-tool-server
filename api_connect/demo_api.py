"""Standalone synthetic inventory REST API for local integration testing."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from urllib.parse import urlsplit, parse_qs

PRODUCTS = [{"id": "P-100", "name": "Keyboard", "stock": 18},
            {"id": "P-200", "name": "Monitor", "stock": 0}]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/products":
            data = PRODUCTS
            if parse_qs(url.query).get("in_stock") == ["true"]:
                data = [p for p in PRODUCTS if p["stock"] > 0]
        else:
            data = next((p for p in PRODUCTS if url.path == "/products/" + p["id"]), None)
        body = json.dumps(data if data is not None else {"error": "Not found"}).encode()
        self.send_response(200 if data is not None else 404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8765), Handler).serve_forever()
