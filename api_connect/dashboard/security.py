"""Local operator sessions and process-wide sliding-window limits."""
import hashlib
import secrets
import time
from collections import deque

COOKIE = "psstack_session"
SESSION_SECONDS = 8 * 60 * 60


def digest(value):
    return hashlib.sha256(value.encode("utf-8", errors="surrogatepass")).digest()


class OperatorSecurity:
    def __init__(self, password, execute_limit=30, login_limit=5, clock=time.monotonic):
        if not isinstance(password, str) or not 12 <= len(password) <= 1024:
            raise ValueError("Operator password must contain 12–1024 characters")
        if not 1 <= execute_limit <= 1000 or not 1 <= login_limit <= 100:
            raise ValueError("Invalid rate limit")
        self.password = digest(password)
        self.clock = clock
        self.sessions = {}
        self.limits = {"login": (login_limit, 60), "execute": (execute_limit, 60), "api": (180, 60)}
        self.hits = {key: deque() for key in self.limits}

    def permit(self, key):
        now = self.clock()
        count, seconds = self.limits[key]
        hits = self.hits[key]
        while hits and hits[0] <= now - seconds:
            hits.popleft()
        if len(hits) >= count:
            return False
        hits.append(now)
        return True

    def login(self, password):
        if not isinstance(password, str) or len(password) > 1024 or not secrets.compare_digest(digest(password), self.password):
            return None
        token = secrets.token_urlsafe(32)
        now = self.clock()
        self.sessions = {key: expiry for key, expiry in self.sessions.items() if expiry > now}
        # Cap concurrent operator sessions and evict oldest first.
        if len(self.sessions) >= 16:
            del self.sessions[next(iter(self.sessions))]
        self.sessions[digest(token)] = now + SESSION_SECONDS
        return token

    def valid(self, token):
        if not token or len(token) > 128:
            return False
        key = digest(token)
        expiry = self.sessions.get(key, 0)
        if expiry <= self.clock():
            self.sessions.pop(key, None)
            return False
        return key in self.sessions

    def logout(self, token):
        if token and len(token) <= 128:
            self.sessions.pop(digest(token), None)
