"""SQLite-хранилище: пользователи и стоянки."""
from __future__ import annotations

import secrets
import sqlite3
from datetime import date, datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    chat_id INTEGER PRIMARY KEY,
    token   TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id       INTEGER NOT NULL,
    start_ts      TEXT NOT NULL,
    end_ts        TEXT,
    lat           REAL NOT NULL,
    lon           REAL NOT NULL,
    zone_id       TEXT,
    zone_name     TEXT,
    is_unique     INTEGER NOT NULL,
    day           TEXT NOT NULL,          -- расчётные сутки начала стоянки
    cost          INTEGER,                -- итог после завершения
    cost_notified  INTEGER NOT NULL DEFAULT 0,
    free_notified INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS charges (      -- раскладка стоимости по суткам
    session_id INTEGER NOT NULL,
    chat_id    INTEGER NOT NULL,
    day        TEXT NOT NULL,
    amount     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS payments (    -- оплаты, которые пользователь сам отметил в мини-приложении
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id    INTEGER NOT NULL,
    day        TEXT NOT NULL,             -- за какой день оплата
    amount     REAL NOT NULL,             -- сомони
    created_ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS daily_notices (
    chat_id INTEGER NOT NULL,
    day     TEXT NOT NULL,
    PRIMARY KEY (chat_id, day)
);
"""


class Storage:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # --- пользователи ---
    def token_for(self, chat_id: int) -> str:
        row = self.db.execute("SELECT token FROM users WHERE chat_id=?", (chat_id,)).fetchone()
        if row:
            return row["token"]
        token = secrets.token_urlsafe(16)
        self.db.execute("INSERT INTO users VALUES (?, ?)", (chat_id, token))
        self.db.commit()
        return token

    def chat_by_token(self, token: str) -> int | None:
        row = self.db.execute("SELECT chat_id FROM users WHERE token=?", (token,)).fetchone()
        return row["chat_id"] if row else None

    # --- стоянки ---
    def open_session(self, chat_id: int):
        return self.db.execute(
            "SELECT * FROM sessions WHERE chat_id=? AND end_ts IS NULL ORDER BY id DESC LIMIT 1",
            (chat_id,),
        ).fetchone()

    def all_open_sessions(self):
        return self.db.execute("SELECT * FROM sessions WHERE end_ts IS NULL").fetchall()

    def spots_on_day(self, chat_id: int, day: date):
        return self.db.execute(
            "SELECT lat, lon FROM sessions WHERE chat_id=? AND day=?", (chat_id, day.isoformat())
        ).fetchall()

    def start_session(self, chat_id, start: datetime, lat, lon, zone_id, zone_name, unique, day) -> int:
        cur = self.db.execute(
            "INSERT INTO sessions (chat_id,start_ts,lat,lon,zone_id,zone_name,is_unique,day)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (chat_id, start.isoformat(), lat, lon, zone_id, zone_name, int(unique), day.isoformat()),
        )
        self.db.commit()
        return cur.lastrowid

    def close_session(self, session_id: int, chat_id: int, end: datetime, total: int, per_day: dict):
        self.db.execute(
            "UPDATE sessions SET end_ts=?, cost=? WHERE id=?", (end.isoformat(), total, session_id)
        )
        for d, amount in per_day.items():
            self.db.execute(
                "INSERT INTO charges VALUES (?,?,?,?)", (session_id, chat_id, d.isoformat(), amount)
            )
        self.db.commit()

    def mark(self, session_id: int, **fields):
        sets = ", ".join(f"{k}=?" for k in fields)
        self.db.execute(f"UPDATE sessions SET {sets} WHERE id=?", (*fields.values(), session_id))
        self.db.commit()

    def day_total(self, chat_id: int, day: date) -> int:
        row = self.db.execute(
            "SELECT COALESCE(SUM(amount),0) s FROM charges WHERE chat_id=? AND day=?",
            (chat_id, day.isoformat()),
        ).fetchone()
        return row["s"]

    def day_sessions(self, chat_id: int, day: date):
        return self.db.execute(
            "SELECT * FROM sessions WHERE chat_id=? AND day=? ORDER BY start_ts",
            (chat_id, day.isoformat()),
        ).fetchall()

    # --- оплаты и отчёты ---
    def add_payment(self, chat_id: int, day: date, amount: float, ts: datetime) -> int:
        cur = self.db.execute(
            "INSERT INTO payments (chat_id, day, amount, created_ts) VALUES (?,?,?,?)",
            (chat_id, day.isoformat(), round(amount, 2), ts.isoformat()),
        )
        self.db.commit()
        return cur.lastrowid

    def delete_payment(self, chat_id: int, payment_id: int) -> bool:
        cur = self.db.execute("DELETE FROM payments WHERE id=? AND chat_id=?", (payment_id, chat_id))
        self.db.commit()
        return cur.rowcount > 0

    def payments_on_day(self, chat_id: int, day: date):
        return self.db.execute(
            "SELECT * FROM payments WHERE chat_id=? AND day=? ORDER BY created_ts",
            (chat_id, day.isoformat()),
        ).fetchall()

    def paid_by_day(self, chat_id: int, first: date, last: date) -> dict:
        rows = self.db.execute(
            "SELECT day, SUM(amount) s FROM payments WHERE chat_id=? AND day BETWEEN ? AND ? GROUP BY day",
            (chat_id, first.isoformat(), last.isoformat()),
        )
        return {date.fromisoformat(r["day"]): round(r["s"], 2) for r in rows}

    def charged_by_day(self, chat_id: int, first: date, last: date) -> dict:
        rows = self.db.execute(
            "SELECT day, SUM(amount) s FROM charges WHERE chat_id=? AND day BETWEEN ? AND ? GROUP BY day",
            (chat_id, first.isoformat(), last.isoformat()),
        )
        return {date.fromisoformat(r["day"]): r["s"] for r in rows}

    def sessions_between(self, chat_id: int, first: date, last: date):
        return self.db.execute(
            "SELECT * FROM sessions WHERE chat_id=? AND day BETWEEN ? AND ? ORDER BY start_ts",
            (chat_id, first.isoformat(), last.isoformat()),
        ).fetchall()

    def users(self):
        return [r["chat_id"] for r in self.db.execute("SELECT chat_id FROM users")]

    def daily_notice_sent(self, chat_id: int, day: date) -> bool:
        cur = self.db.execute(
            "INSERT OR IGNORE INTO daily_notices VALUES (?,?)", (chat_id, day.isoformat())
        )
        self.db.commit()
        return cur.rowcount == 0
