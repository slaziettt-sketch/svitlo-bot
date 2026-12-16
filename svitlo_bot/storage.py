"""SQLite storage for per-chat settings and already-sent reminders."""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    chat_id        INTEGER PRIMARY KEY,
    street_id      INTEGER,
    street_name    TEXT,
    house_id       INTEGER,
    house_name     TEXT,
    grp            TEXT,
    leads          TEXT    NOT NULL DEFAULT '30,25,20,15,10,5',
    notify_restore INTEGER NOT NULL DEFAULT 1,
    digest_time    TEXT             DEFAULT '08:00',
    enabled        INTEGER NOT NULL DEFAULT 1,
    day_sigs       TEXT    NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS sent (
    chat_id    INTEGER NOT NULL,
    key        TEXT    NOT NULL,
    created_at TEXT    NOT NULL,
    PRIMARY KEY (chat_id, key)
);
"""


@dataclass
class ChatSettings:
    chat_id: int
    street_id: int | None = None
    street_name: str | None = None
    house_id: int | None = None
    house_name: str | None = None
    grp: str | None = None
    leads: list[int] = field(default_factory=lambda: [30, 25, 20, 15, 10, 5])
    notify_restore: bool = True
    digest_time: str | None = "08:00"
    enabled: bool = True
    day_sigs: dict[str, str] = field(default_factory=dict)

    @property
    def address(self) -> str | None:
        if self.street_name and self.house_name:
            return f"{self.street_name}, {self.house_name}"
        return None


def parse_leads(value: str) -> list[int]:
    return sorted({int(x) for x in value.split(",") if x.strip()}, reverse=True)


class Storage:
    def __init__(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False: bot jobs + Mini App HTTP share one connection.
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self._lock = threading.Lock()
        with self._lock:
            self.db.executescript(SCHEMA)
            self.db.commit()
        self.path = Path(path)

    def close(self) -> None:
        with self._lock:
            self.db.close()

    @staticmethod
    def _from_row(row: sqlite3.Row) -> ChatSettings:
        return ChatSettings(
            chat_id=row["chat_id"],
            street_id=row["street_id"],
            street_name=row["street_name"],
            house_id=row["house_id"],
            house_name=row["house_name"],
            grp=row["grp"],
            leads=parse_leads(row["leads"] or ""),
            notify_restore=bool(row["notify_restore"]),
            digest_time=row["digest_time"],
            enabled=bool(row["enabled"]),
            day_sigs=json.loads(row["day_sigs"] or "{}"),
        )

    def get(self, chat_id: int) -> ChatSettings:
        with self._lock:
            row = self.db.execute("SELECT * FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
        return self._from_row(row) if row else ChatSettings(chat_id)

    def all(self) -> list[ChatSettings]:
        with self._lock:
            rows = list(self.db.execute("SELECT * FROM chats"))
        return [self._from_row(r) for r in rows]

    def save(self, s: ChatSettings) -> None:
        with self._lock:
            self.db.execute(
                """
                INSERT INTO chats (chat_id, street_id, street_name, house_id, house_name, grp, leads,
                                   notify_restore, digest_time, enabled, day_sigs)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    street_id = excluded.street_id, street_name = excluded.street_name,
                    house_id = excluded.house_id, house_name = excluded.house_name, grp = excluded.grp,
                    leads = excluded.leads, notify_restore = excluded.notify_restore,
                    digest_time = excluded.digest_time, enabled = excluded.enabled,
                    day_sigs = excluded.day_sigs
                """,
                (
                    s.chat_id, s.street_id, s.street_name, s.house_id, s.house_name, s.grp,
                    ",".join(map(str, s.leads)), int(s.notify_restore), s.digest_time, int(s.enabled),
                    json.dumps(s.day_sigs, ensure_ascii=False),
                ),
            )
            self.db.commit()

    def sent_keys(self, chat_id: int) -> set[str]:
        with self._lock:
            rows = self.db.execute("SELECT key FROM sent WHERE chat_id = ?", (chat_id,))
            return {r["key"] for r in rows}

    def mark_sent(self, chat_id: int, keys: tuple[str, ...] | list[str]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self.db.executemany(
                "INSERT OR IGNORE INTO sent (chat_id, key, created_at) VALUES (?, ?, ?)",
                [(chat_id, k, now) for k in keys],
            )
            self.db.commit()

    def purge_sent(self, older_than: timedelta = timedelta(days=3)) -> None:
        cutoff = (datetime.now(timezone.utc) - older_than).isoformat()
        with self._lock:
            self.db.execute("DELETE FROM sent WHERE created_at < ?", (cutoff,))
            self.db.commit()
