"""Local CLI: explicit plans, optional provider planning, or native MCP stdio."""
import argparse
import asyncio
import json
import os
from pathlib import Path

from mcp.server.stdio import stdio_server

from .registry import load_registry
from .workflow import WorkflowRunner, OpenAICompatiblePlanner, MAX_PLAN
from ..spec import parse_spec


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",required=True,type=Path)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list",action="store_true")
    mode.add_argument("--plan",type=Path)
    mode.add_argument("--question")
    mode.add_argument("--stdio",action="store_true")
    args=parser.parse_args()
    registry=load_registry(args.config)
    if args.stdio:
        server=registry.server()
        async with stdio_server() as (reader,writer):
            await server.run(reader,writer,server.create_initialization_options())
        return
    if args.list:
        print(json.dumps([{"name":name,"description":op.description,"inputSchema":op.schema} for name,op in registry.operations.items()],indent=2))
        return
    if args.plan:
        with args.plan.open("rb") as f:
            plan=parse_spec(f.read(MAX_PLAN+1),".json")
    else:
        if not os.getenv("API_CONNECT_MODEL_URL") or not os.getenv("API_CONNECT_MODEL"):
            parser.error("Explicitly configure API_CONNECT_MODEL_URL and API_CONNECT_MODEL to use a model")
        planner=OpenAICompatiblePlanner(os.environ["API_CONNECT_MODEL_URL"],os.environ["API_CONNECT_MODEL"],os.getenv("API_CONNECT_MODEL_TOKEN"))
        plan=await planner.plan(args.question,registry.operations)
        print(json.dumps(plan,indent=2))
        if input("Execute this read-only plan? [y/N] ").strip().lower()!="y":
            return
    result=await WorkflowRunner(registry.execute,registry.operations).run(plan)
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    asyncio.run(main())
