import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from .myges import Lesson


@dataclass(frozen=True)
class Snapshot:
    account: str
    fetched_at: str
    start: str
    end: str
    lessons: list[Lesson]

    def covers(self, date):
        return datetime.fromisoformat(self.start) <= date < datetime.fromisoformat(self.end)


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def init(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("CREATE TABLE IF NOT EXISTS snapshot (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS retired (
                calendar TEXT NOT NULL, event TEXT NOT NULL, PRIMARY KEY (calendar, event)
            )""")

    @contextmanager
    def worker_lock(self):
        lock_path = self.path.with_name(f"{self.path.name}.lock")
        with closing(sqlite3.connect(lock_path, timeout=0)) as db, db:
            try:
                db.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as error:
                if error.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                    raise
                yield False
            else:
                yield True

    def latest(self):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT body FROM snapshot WHERE id = 1").fetchone()
        if row is None:
            return None
        data = json.loads(row[0])
        data["lessons"] = [Lesson(**lesson) for lesson in data["lessons"]]
        return Snapshot(**data)

    def save(self, snapshot):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO snapshot VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET body=excluded.body",
                (json.dumps(asdict(snapshot), ensure_ascii=False),),
            )

    def retired(self, calendar, event):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(
                "SELECT 1 FROM retired WHERE calendar = ? AND event = ?", (calendar, event)
            ).fetchone() is not None

    def retire(self, calendar, event):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR IGNORE INTO retired VALUES (?, ?)", (calendar, event))
