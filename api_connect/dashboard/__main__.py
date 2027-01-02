import argparse
import getpass
import os
from pathlib import Path

import uvicorn
from .app import create_app


def main():
    parser = argparse.ArgumentParser(description="Start a loopback-only API Connect dashboard")
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--base-url", required=True, help="Fixed upstream URL; never taken from uploaded specs")
    parser.add_argument("--port", type=int, default=8780)
    parser.add_argument("--proxy-from-env", action="store_true")
    parser.add_argument("--database", type=Path, default=Path.home()/".psstack"/"api-connect.db")
    parser.add_argument("--execute-limit", type=int, default=30, help="Upstream execution attempts per minute")
    args = parser.parse_args()
    password = os.getenv("API_CONNECT_DASHBOARD_PASSWORD") or getpass.getpass("Dashboard password (12+ characters): ")
    app = create_app(args.spec, args.base_url, token=os.getenv("API_CONNECT_BEARER_TOKEN"),
                     proxy_from_env=args.proxy_from_env, password=password, database=args.database,
                     execute_limit=args.execute_limit)
    uvicorn.run(app, host="127.0.0.1", port=args.port, workers=1)


if __name__ == "__main__":
    main()
