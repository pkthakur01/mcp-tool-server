"""Operator-owned integration registry; client input can never choose an upstream."""
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from mcp import types
from mcp.server import Server

from ..bridge import Bridge, discover, NAME
from ..spec import load_spec, parse_spec, MAX_BYTES
from .auth import APIKey, ClientCredentials
from .resilience import ResilientBridge
from .mutations import ApprovalBook, WriteExecutor, discover_writes


@dataclass(frozen=True)
class Entry:
    integration: str
    operation: object
    executor: object


class Registry:
    def __init__(self):
        self.entries={}
        self.writes={}
        self.approvals=ApprovalBook()

    @property
    def operations(self):
        return {name:entry.operation for name,entry in self.entries.items()}

    def add(self, namespace, bridge):
        if not isinstance(namespace,str) or not re.fullmatch(r"[a-z][a-z0-9]{0,23}",namespace):
            raise ValueError("Invalid integration namespace")
        if any(e.integration==namespace for e in self.entries.values()):
            raise ValueError("Duplicate integration namespace")
        proposed={}
        for name,op in bridge.operations.items():
            qualified=f"{namespace}__{name}"
            if not NAME.fullmatch(qualified) or qualified in self.entries:
                raise ValueError("Invalid or duplicate qualified tool ID")
            proposed[qualified]=Entry(namespace,op,bridge)
        if len(self.entries)+len(proposed)>200:
            raise ValueError("Registry limited to 200 tools")
        self.entries.update(proposed)

    async def execute(self,name,arguments):
        entry=self.entries.get(name)
        if entry is None:
            raise ValueError("Unknown tool")
        return await entry.executor.execute(entry.operation.name,arguments)

    def server(self):
        server=Server("psstack-api-connect-registry")

        @server.list_tools()
        async def list_tools():
            return [types.Tool(name=name,description=e.operation.description,inputSchema=e.operation.schema,
                               annotations=types.ToolAnnotations(readOnlyHint=True)) for name,e in self.entries.items()]

        @server.call_tool()
        async def call_tool(name,arguments):
            return await self.execute(name,arguments)
        return server


def load_registry(path: Path, environ=None, transport_factory=None, bridge_factory=ResilientBridge):
    env=os.environ if environ is None else environ
    with path.open("rb") as f:
        cfg=parse_spec(f.read(MAX_BYTES+1),".json")
    if set(cfg)!={"integrations"} or not isinstance(cfg["integrations"],list) or not 1<=len(cfg["integrations"])<=20:
        raise ValueError("Expected 1–20 integrations")
    registry=Registry()
    for item in cfg["integrations"]:
        if not isinstance(item,dict) or not {"namespace","spec","base_url","allow"}<=set(item) or set(item)-{"namespace","spec","base_url","allow","token_env","auth","write_allow"}:
            raise ValueError("Invalid integration definition")
        if not isinstance(item["allow"],list) or not item["allow"] or not all(isinstance(x,str) for x in item["allow"]) or len(set(item["allow"]))!=len(item["allow"]):
            raise ValueError("Invalid explicit allowlist")
        token=None
        if "token_env" in item:
            key=item["token_env"]
            if not isinstance(key,str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}",key) or not env.get(key):
                raise ValueError("Missing or invalid integration credential")
            token=env[key]
        auth=None
        if "auth" in item:
            if token:raise ValueError("Conflicting credential modes")
            auth_cfg=item["auth"]
            if not isinstance(auth_cfg,dict):raise ValueError("Invalid auth definition")
            def secret(key):
                name=auth_cfg.get(key)
                if not isinstance(name,str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}",name) or not env.get(name):raise ValueError("Missing auth environment secret")
                return env[name]
            if set(auth_cfg)=={"type","header","key_env"} and auth_cfg["type"]=="api_key":
                auth=APIKey(auth_cfg["header"],secret("key_env"))
            elif {"type","endpoint","client_id_env","secret_env"}<=set(auth_cfg) and set(auth_cfg)<={"type","endpoint","client_id_env","secret_env","scope"} and auth_cfg["type"]=="oauth_client_credentials":
                auth=ClientCredentials(auth_cfg["endpoint"],secret("client_id_env"),secret("secret_env"),auth_cfg.get("scope",""))
            else:raise ValueError("Unsupported auth configuration")
        spec=load_spec(path.parent/item["spec"])
        ops=discover(spec,set(item["allow"]))
        transport=transport_factory(item["namespace"]) if transport_factory else None
        registry.add(item["namespace"],bridge_factory(ops,item["base_url"],token,transport,auth=auth))
        if "write_allow" in item:
            ids=item["write_allow"]
            if not isinstance(ids,list) or not ids or not all(isinstance(x,str) for x in ids) or len(set(ids))!=len(ids):raise ValueError("Invalid write allowlist")
            writes=discover_writes(spec,set(ids))
            writer=WriteExecutor(writes,item["base_url"],registry.approvals,token,auth,transport)
            for name in writes:
                qualified=item["namespace"]+"__"+name
                if not NAME.fullmatch(qualified) or qualified in registry.entries or qualified in registry.writes:raise ValueError("Duplicate write tool name")
                registry.writes[qualified]=(writer,name)
    return registry
