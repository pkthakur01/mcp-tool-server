"""Bounded safe-read retries and a process-local circuit breaker."""
import asyncio
import time
from ..bridge import Bridge, UpstreamError

class ResilientBridge(Bridge):
    def __init__(self,*args,threshold=3,cooldown=30,clock=time.monotonic,sleep=asyncio.sleep,**kwargs):
        super().__init__(*args,**kwargs)
        if not 1<=threshold<=10 or not 1<=cooldown<=300:raise ValueError("Invalid breaker configuration")
        self.threshold,self.cooldown,self.clock,self.sleep=threshold,cooldown,clock,sleep
        self.failures=0
        self.open_until=0
        self.probe=False

    async def execute(self,name,arguments):
        if self.open_until and self.clock()<self.open_until:raise UpstreamError("Circuit open")
        if self.open_until and self.probe:raise UpstreamError("Circuit recovery probe active")
        recovering=bool(self.open_until)
        if recovering:self.probe=True
        try:
            for attempt in range(1 if recovering else 2):
                try:
                    result=await super().execute(name,arguments)
                    self.failures=0;self.open_until=0
                    return result
                except UpstreamError as exc:
                    if not exc.retryable:raise
                    self.failures+=1
                    if self.failures>=self.threshold or recovering:
                        self.open_until=self.clock()+self.cooldown
                        raise
                    if attempt:raise
                    await self.sleep(.2)
        finally:
            if recovering:self.probe=False
