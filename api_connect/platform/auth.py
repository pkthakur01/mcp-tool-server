"""Server-owned upstream credentials. OAuth client credentials, not user delegation."""
import asyncio
import re
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from ..bridge import validate_base


def clean_secret(value):
    if not isinstance(value,str) or not 1<=len(value)<=4096 or not re.fullmatch(r"[\x21-\x7e]+",value):
        raise ValueError("Invalid upstream credential")
    return value


@dataclass
class APIKey:
    name: str
    value: str
    async def headers(self):
        if not re.fullmatch(r"X-[A-Za-z0-9-]{1,60}",self.name,re.IGNORECASE) or self.name.lower() in {"x-forwarded-host","x-forwarded-for","x-forwarded-proto","x-http-method-override","x-original-url","x-rewrite-url"}:
            raise ValueError("Only a dedicated X- API key header allowed")
        return {self.name:clean_secret(self.value)}


class ClientCredentials:
    def __init__(self, endpoint, client_id, secret, scope="", transport=None, clock=time.monotonic):
        self.endpoint=validate_base(endpoint)
        self.client_id=clean_secret(client_id)
        self.secret=clean_secret(secret)
        self.scope=scope
        self.transport=transport
        self.clock=clock
        self.cached=None
        self.until=0
        self.lock=asyncio.Lock()

    async def headers(self):
        async with self.lock:
            if not self.cached or self.clock()>=self.until:
                async with asyncio.timeout(10):
                    async with httpx.AsyncClient(transport=self.transport,timeout=8,trust_env=False,follow_redirects=False) as client:
                        data={"grant_type":"client_credentials"}
                        if self.scope:data["scope"]=self.scope
                        async with client.stream("POST",self.endpoint,data=data,auth=(self.client_id,self.secret)) as response:
                            if response.status_code!=200:raise ValueError("OAuth token request failed")
                            raw=bytearray()
                            async for chunk in response.aiter_bytes():
                                raw.extend(chunk)
                                if len(raw)>16000:raise ValueError("OAuth token response exceeds limit")
                try:
                    import json
                    token=json.loads(raw)
                    if str(token["token_type"]).lower()!="bearer":raise ValueError
                    self.cached=clean_secret(token["access_token"])
                    expires=int(token.get("expires_in",60))
                    self.until=self.clock()+max(0,min(expires,3600)-10)
                except (ValueError,TypeError,KeyError):
                    raise ValueError("Invalid OAuth token response") from None
            return {"Authorization":"Bearer "+self.cached}
