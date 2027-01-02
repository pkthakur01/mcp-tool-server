"""Explicitly reviewed writes; no automatic retries or MCP exposure."""
import asyncio
import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass

import httpx
from jsonschema import Draft202012Validator

from ..bridge import discover, validate_base, FORMATS, PART, MAX_RESPONSE
from ..spec import resolve_object
from .workflow import bounded_json

METHODS={"post","put","patch","delete"}
MAX_BODY=64000


@dataclass(frozen=True)
class WriteOperation:
    method: str
    route: object
    body_schema: dict|None
    body_required: bool


def body_schema(root,value,depth=0):
    if depth>8:raise ValueError("Body schema too deep")
    schema=resolve_object(root,value,"Body schema")
    kind=schema.get("type")
    common={"type","description","enum","title","default","examples"}
    permitted={"object":{"properties","required","additionalProperties"},
               "array":{"items","minItems","maxItems"},
               "string":{"minLength","maxLength","pattern","format"},
               "integer":{"minimum","maximum"},"number":{"minimum","maximum"},"boolean":set()}
    if kind not in permitted or set(schema)-common-permitted[kind]:
        raise ValueError("Unsupported body schema")
    result=dict(schema)
    if kind=="object":
        if schema.get("additionalProperties",False) is not False:raise ValueError("Open body objects unsupported")
        props=schema.get("properties",{})
        if not isinstance(props,dict):raise ValueError("Invalid body properties")
        result["properties"]={k:body_schema(root,v,depth+1) for k,v in props.items()}
        result["additionalProperties"]=False
    elif kind=="array":
        result["items"]=body_schema(root,schema.get("items"),depth+1)
        result.setdefault("maxItems",100)
    Draft202012Validator.check_schema(result)
    return result


def discover_writes(spec,allowed):
    if not allowed:raise ValueError("Explicit write allowlist required")
    result={}
    for path,raw_item in spec.get("paths",{}).items():
        item=resolve_object(spec,raw_item,"Path item")
        for method in METHODS:
            if method not in item:continue
            op=resolve_object(spec,item[method],"Operation")
            name=op.get("operationId")
            if name not in allowed:continue
            if name in result:raise ValueError("Duplicate write ID")
            copy={k:v for k,v in op.items() if k!="requestBody"}
            # Reuse the existing strict route and scalar query validation.
            synthetic={**spec,"paths":{path:{"parameters":item.get("parameters",[]),"get":copy}}}
            route=discover(synthetic,{name})[name]
            schema=None;required=False
            if "requestBody" in op:
                body=resolve_object(spec,op["requestBody"],"Request body")
                content=body.get("content",{})
                if set(content)!={"application/json"}:raise ValueError("Only JSON bodies supported")
                schema=body_schema(spec,content["application/json"].get("schema"))
                required=body.get("required",False) is True
            result[name]=WriteOperation(method.upper(),route,schema,required)
    if set(result)!=set(allowed):raise ValueError("Missing allowed write operation")
    return result


def fingerprint(value):
    bounded_json(value,MAX_BODY)
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


class ApprovalBook:
    """Single-use, expiring approval bound to actor, operation, exact payload and idempotency key."""
    def __init__(self,clock=time.monotonic):
        self.clock=clock;self.pending={};self.used=set()
    def approve(self,actor,name,payload,key):
        self.pending={k:v for k,v in self.pending.items() if v[1]>self.clock()}
        if len(self.pending)>=1000:raise ValueError("Too many approvals")
        if not isinstance(key,str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,80}",key):raise ValueError("Invalid idempotency key")
        if (actor,key) in self.used:raise ValueError("Idempotency key already attempted")
        token=secrets.token_urlsafe(32)
        self.pending[hashlib.sha256(token.encode()).digest()]=((actor,name,fingerprint(payload),key),self.clock()+120)
        return token
    def consume(self,token,actor,name,payload,key):
        if not isinstance(token,str) or len(token)>128:raise ValueError("Invalid approval")
        record=self.pending.get(hashlib.sha256(token.encode()).digest())
        expected=(actor,name,fingerprint(payload),key)
        if not record or record[1]<=self.clock() or record[0]!=expected:raise ValueError("Invalid or expired approval")
        if (actor,key) in self.used or len(self.used)>=10000:raise ValueError("Idempotency key already attempted or ledger full")
        del self.pending[hashlib.sha256(token.encode()).digest()]
        self.used.add((actor,key))


class WriteExecutor:
    def __init__(self,operations,base_url,book,token=None,auth=None,transport=None):
        self.operations=operations;self.base_url=validate_base(base_url);self.book=book
        self.token=token;self.auth=auth;self.transport=transport

    def validate(self,name,payload):
        if name not in self.operations or not isinstance(payload,dict) or set(payload)-{"arguments","body"}:raise ValueError("Unsupported write request")
        bounded_json(payload,MAX_BODY)
        op=self.operations[name]
        args=payload.get("arguments",{})
        if not Draft202012Validator(op.route.schema,format_checker=FORMATS).is_valid(args):raise ValueError("Invalid write arguments")
        if "body" in payload:
            if op.body_schema is None or not Draft202012Validator(op.body_schema,format_checker=FORMATS).is_valid(payload["body"]):raise ValueError("Invalid write body")
        elif op.body_required:raise ValueError("Write body required")
        path=op.route.path;query={}
        for k,v in args.items():
            value=str(v).lower() if isinstance(v,bool) else str(v)
            if op.route.locations[k]=="path":
                if not PART.fullmatch(value) or value in {".",".."}:raise ValueError("Invalid path argument")
                path=path.replace("{"+k+"}",value)
            else:query[k]=value
        return op,path,query

    async def execute(self,actor,name,payload,key,approval):
        op,path,query=self.validate(name,payload)
        self.book.consume(approval,actor,name,payload,key)
        headers={"Accept":"application/json","Idempotency-Key":key}
        if self.auth:headers.update(await self.auth.headers())
        elif self.token:headers["Authorization"]="Bearer "+self.token
        kwargs={"json":payload["body"]} if "body" in payload else {}
        try:
            async with asyncio.timeout(15):
                async with httpx.AsyncClient(transport=self.transport,timeout=10,trust_env=False,follow_redirects=False) as client:
                    async with client.stream(op.method,self.base_url+path,params=query,headers=headers,**kwargs) as response:
                        if not 200<=response.status_code<300:raise ValueError("Write outcome not confirmed; do not retry automatically")
                        if response.status_code==204:return {"status":204,"data":None}
                        if "json" not in response.headers.get("content-type","").lower():raise ValueError("Write outcome not confirmed")
                        raw=bytearray()
                        async for chunk in response.aiter_bytes():
                            raw.extend(chunk)
                            if len(raw)>MAX_RESPONSE:raise ValueError("Write response exceeds limit")
                        return {"status":response.status_code,"data":json.loads(raw)}
        except (httpx.HTTPError,TimeoutError,json.JSONDecodeError):
            raise ValueError("Write outcome not confirmed; inspect upstream before retrying") from None
