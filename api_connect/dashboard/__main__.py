import argparse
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
    args = parser.parse_args()
    app = create_app(args.spec, args.base_url, token=os.getenv("API_CONNECT_BEARER_TOKEN"),
                     proxy_from_env=args.proxy_from_env)
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
