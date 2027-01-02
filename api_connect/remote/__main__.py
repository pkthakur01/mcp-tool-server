"""Run a private authenticated MCP HTTP service or synthetic inventory demo."""
import argparse
import logging
import os
import re
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import uvicorn
from ..demo_api import Handler
from .app import create_app, DEFAULT_HOSTS


class QuietDemoHandler(Handler):
    def log_message(self, *args):
        # Do not log query strings or paths.
        pass


def render_demo_settings(env):
    """Explicit managed-platform mode: synthetic data and exact external hosts only."""
    if env.get("RENDER") != "true":
        raise ValueError("Managed Render demo requires RENDER=true")
    hostname=env.get("RENDER_EXTERNAL_HOSTNAME","")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.onrender\.com",hostname):
        raise ValueError("Invalid Render external hostname")
    try:
        port=int(env.get("PORT","8790"))
    except ValueError:
        raise ValueError("Invalid Render PORT") from None
    if not 1024 <= port <= 65535:
        raise ValueError("Invalid Render PORT")
    custom=env.get("API_CONNECT_RENDER_CUSTOM_HOST","")
    # The only custom host authorized for this particular product demo.
    if custom not in ("","mcp.psstack.dev"):
        raise ValueError("Invalid custom demo hostname")
    return port, (*DEFAULT_HOSTS,hostname,*([custom] if custom else []))


def main():
    parser=argparse.ArgumentParser(description="Authenticated Streamable HTTP MCP endpoint")
    parser.add_argument("--demo",action="store_true",help="Isolated synthetic inventory API (no external calls)")
    parser.add_argument("--spec",type=Path)
    parser.add_argument("--base-url")
    parser.add_argument("--allow",nargs="+")
    parser.add_argument("--host",default="127.0.0.1",choices=["127.0.0.1","0.0.0.0"])
    parser.add_argument("--port",type=int,default=8790)
    parser.add_argument("--allowed-host",action="append",help="Exact external host or hostname:* for local port mapping")
    parser.add_argument("--behind-tls-proxy",action="store_true",help="Acknowledge external TLS termination and network isolation")
    parser.add_argument("--request-limit",type=int,default=120)
    parser.add_argument("--execute-limit",type=int,default=30)
    parser.add_argument("--proxy-from-env",action="store_true")
    args=parser.parse_args()
    managed=os.getenv("API_CONNECT_RENDER_DEMO") == "true"
    if managed:
        if not args.demo or args.host!="0.0.0.0" or not args.behind_tls_proxy:
            parser.error("Render deployment is allowed only in isolated demo mode")
        try:
            args.port,args.allowed_host=render_demo_settings(os.environ)
        except ValueError as exc:
            parser.error(str(exc))
    if args.host!="127.0.0.1" and not args.behind_tls_proxy:
        parser.error("Non-loopback binding requires --behind-tls-proxy; never expose plaintext HTTP")
    if args.demo and (args.spec or args.base_url or args.allow or args.proxy_from_env):
        parser.error("--demo uses only its internal synthetic upstream")
    if not args.demo and not (args.spec and args.base_url and args.allow):
        parser.error("Provide --demo or all of --spec, --base-url, --allow")
    client_token=os.getenv("API_CONNECT_MCP_TOKEN")
    upstream_token=None if args.demo else os.getenv("API_CONNECT_BEARER_TOKEN")
    upstream=None
    thread=None
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(name)s %(message)s")
    # SDK debug/request tracing can include input data; leave only safe explicit audits.
    logging.getLogger("mcp").setLevel(logging.CRITICAL)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        if args.demo:
            upstream=ThreadingHTTPServer(("127.0.0.1",0),QuietDemoHandler)
            thread=threading.Thread(target=upstream.serve_forever,daemon=True)
            thread.start()
            spec=Path(__file__).parents[1]/"example.yaml"
            base_url=f"http://127.0.0.1:{upstream.server_port}"
            allowed=["get_product","list_products"]
        else:
            spec,base_url,allowed=args.spec,args.base_url,args.allow
        app=create_app(spec,base_url,allowed,client_token=client_token,upstream_token=upstream_token,
                       allowed_hosts=tuple(args.allowed_host or DEFAULT_HOSTS),request_limit=args.request_limit,
                       execute_limit=args.execute_limit,proxy_from_env=args.proxy_from_env)
        uvicorn.run(app,host=args.host,port=args.port,workers=1,proxy_headers=False,
                    access_log=False,server_header=False,limit_concurrency=32,timeout_keep_alive=5)
    finally:
        if upstream:
            upstream.shutdown()
            upstream.server_close()
            thread.join(5)


if __name__=="__main__":
    main()
