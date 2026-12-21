"""Persistent per-user preferences, separate from the current task."""
import sqlite3
from pathlib import Path


def open_database(path: str | Path) -> sqlite3.Connection:
    if str(path) == ":memory:":
        return sqlite3.connect(":memory:")
    file = Path(path).expanduser()
    file.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(file)


class PreferenceStore:
    def __init__(self, path: str | Path):
        self._db = open_database(path)
        self._db.execute("""
            CREATE TABLE IF NOT EXISTS preferences (
                user TEXT NOT NULL, item TEXT NOT NULL, destination TEXT NOT NULL,
                PRIMARY KEY (user, item)
            )
        """)

    def remember(self, user: str, item: str, destination: str) -> None:
        """Save only an instruction intended to change the long-term default."""
        if not all(value.strip() for value in (user, item, destination)):
            raise ValueError("user, item and destination must be nonempty")
        with self._db:
            self._db.execute("""
                INSERT INTO preferences (user, item, destination) VALUES (?, ?, ?)
                ON CONFLICT (user, item) DO UPDATE SET destination = excluded.destination
            """, (user, item, destination))

    def resolve(self, user: str, item: str, explicit: str | None = None) -> str | None:
        """An explicit destination applies only to this request."""
        if explicit is not None:
            return explicit
        row = self._db.execute(
            "SELECT destination FROM preferences WHERE user = ? AND item = ?", (user, item)
        ).fetchone()
        return row[0] if row else None

    def close(self) -> None:
        self._db.close()
