"""SQLite-backed single-workspace store; only spec and nonsecret audit metadata."""
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

MAX_EVENTS = 1000


class WorkspaceStore:
    def __init__(self, database, base_url):
        if str(database) != ":memory:":
            path = Path(database).expanduser()
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise ValueError("Database must be a regular local file")
            fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
            os.close(fd)
            if os.name == "posix":
                path.chmod(0o600)
            database = str(path)
        self.db = sqlite3.connect(database, check_same_thread=False)
        self.base_url = base_url
        with self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS workspace (
                id INTEGER PRIMARY KEY CHECK(id=1), base_url TEXT NOT NULL,
                spec TEXT NOT NULL, filename TEXT NOT NULL, selected TEXT NOT NULL,
                revision INTEGER NOT NULL)""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT NOT NULL,
                action TEXT NOT NULL, outcome TEXT NOT NULL, tool TEXT,
                elapsed_ms INTEGER)""")
        existing = self.db.execute("SELECT base_url FROM workspace WHERE id=1").fetchone()
        if existing and existing[0] != base_url:
            self.db.close()
            raise ValueError("Database belongs to a different upstream; use another --database path")

    def load(self):
        row = self.db.execute("SELECT spec,filename,selected,revision FROM workspace WHERE id=1").fetchone()
        if row is None:
            return None
        return dict(spec=json.loads(row[0]), filename=row[1], selected=set(json.loads(row[2])),
                    revision=row[3])

    def initialize(self, state):
        with self.db:
            self.db.execute("INSERT INTO workspace VALUES(1,?,?,?,?,?)",
                            (self.base_url, json.dumps(state["spec"]), state["filename"],
                             json.dumps(sorted(state["selected"])), state["revision"]))

    def _event(self, action, outcome, tool=None, elapsed_ms=None):
        timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        self.db.execute("INSERT INTO audit(time,action,outcome,tool,elapsed_ms) VALUES(?,?,?,?,?)",
                        (timestamp, action, outcome, tool, elapsed_ms))
        self.db.execute("DELETE FROM audit WHERE id <= (SELECT MAX(id)-? FROM audit)", (MAX_EVENTS,))

    def event(self, action, outcome, tool=None, elapsed_ms=None):
        with self.db:
            self._event(action, outcome, tool, elapsed_ms)

    def save(self, state, expected, action):
        # Workspace change and its audit entry commit or roll back together.
        with self.db:
            result = self.db.execute("""UPDATE workspace SET spec=?,filename=?,selected=?,revision=?
                WHERE id=1 AND revision=?""",
                (json.dumps(state["spec"]), state["filename"], json.dumps(sorted(state["selected"])),
                 state["revision"], expected))
            if result.rowcount != 1:
                raise RuntimeError("Workspace revision conflict; restart the dashboard")
            self._event(action, "success")

    def events(self):
        rows = self.db.execute("SELECT id,time,action,outcome,tool,elapsed_ms FROM audit ORDER BY id DESC LIMIT 100")
        return [dict(zip(("id", "time", "action", "outcome", "tool", "elapsedMs"), row)) for row in rows]

    def close(self):
        self.db.close()
