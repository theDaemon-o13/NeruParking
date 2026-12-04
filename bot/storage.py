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
CREATE TABLE IF NOT EXISTS fuel_logs (    -- заправки
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id   INTEGER NOT NULL,
    ts        TEXT NOT NULL,
    odometer  INTEGER,                    -- км по одометру (может быть не указан)
    liters    REAL NOT NULL,
    price     REAL NOT NULL,              -- сомони за литр
    total     REAL NOT NULL,              -- сомони
    fuel      TEXT NOT NULL,              -- АИ-92, ДТ, газ...
    full      INTEGER NOT NULL,           -- залит полный бак
    station   TEXT NOT NULL DEFAULT '',
    station_id TEXT NOT NULL DEFAULT ''   -- id из data/stations.json (для цен по АЗС)
);
CREATE TABLE IF NOT EXISTS oil_logs (     -- замены и доливы масла
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id   INTEGER NOT NULL,
    ts        TEXT NOT NULL,
    kind      TEXT NOT NULL,              -- change | topup
    odometer  INTEGER,
    liters    REAL,
    oil       TEXT NOT NULL DEFAULT '',   -- марка/вязкость
    cost      REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS car_settings (
    chat_id             INTEGER PRIMARY KEY,
    oil_interval_km     INTEGER NOT NULL DEFAULT 8000,
    oil_interval_months INTEGER NOT NULL DEFAULT 12,
    fuel                TEXT NOT NULL DEFAULT 'АИ-92',
    plate               TEXT NOT NULL DEFAULT '',  -- госномер, нормализованный (0101AA01)
    vehicle_type        TEXT NOT NULL DEFAULT 'ice',  -- ice (ДВС) | ev (электромобиль)
    notify_free         INTEGER NOT NULL DEFAULT 1    -- сообщать о бесплатной парковке (от автоматизаций)
);
CREATE TABLE IF NOT EXISTS loyalty_cards ( -- карты лояльности (кошелёк в Кабинете)
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id    INTEGER NOT NULL,
    company    TEXT NOT NULL,
    title      TEXT NOT NULL DEFAULT '',
    number     TEXT NOT NULL DEFAULT '',
    barcode    TEXT NOT NULL,
    format     TEXT NOT NULL,
    created_ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notices (       -- разовые напоминания (масло и т. п.)
    chat_id INTEGER NOT NULL,
    key     TEXT NOT NULL,
    PRIMARY KEY (chat_id, key)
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
        self._migrate()

    def _migrate(self):
        """Добавляет колонки, появившиеся после первого запуска (CREATE TABLE IF NOT EXISTS их не добавит)."""
        for table, col, ddl in (
            ("car_settings", "plate", "TEXT NOT NULL DEFAULT ''"),
            ("fuel_logs", "station_id", "TEXT NOT NULL DEFAULT ''"),
            ("car_settings", "vehicle_type", "TEXT NOT NULL DEFAULT 'ice'"),
            ("car_settings", "notify_free", "INTEGER NOT NULL DEFAULT 1"),
        ):
            cols = {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}
            if col not in cols:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
        self.db.commit()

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

    # --- машина: заправки, масло, настройки ---
    def add_fuel(self, chat_id, ts: datetime, liters, price, total, fuel, full, odometer=None, station="",
                 station_id="") -> int:
        cur = self.db.execute(
            "INSERT INTO fuel_logs (chat_id, ts, odometer, liters, price, total, fuel, full, station, station_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (chat_id, ts.isoformat(), odometer, round(liters, 2), round(price, 2), round(total, 2), fuel, int(full),
             station, station_id),
        )
        self.db.commit()
        return cur.lastrowid

    def fuel_logs(self, chat_id: int):
        return self.db.execute("SELECT * FROM fuel_logs WHERE chat_id=? ORDER BY ts", (chat_id,)).fetchall()

    def add_oil(self, chat_id, ts: datetime, kind, odometer=None, liters=None, oil="", cost=0.0) -> int:
        cur = self.db.execute(
            "INSERT INTO oil_logs (chat_id, ts, kind, odometer, liters, oil, cost) VALUES (?,?,?,?,?,?,?)",
            (chat_id, ts.isoformat(), kind, odometer, liters, oil, round(cost or 0, 2)),
        )
        self.db.commit()
        return cur.lastrowid

    def station_prices(self, since: datetime):
        """Цены, которые пользователи указали на АЗС: только агрегаты, без пользователей."""
        return self.db.execute(
            "SELECT station_id, fuel, price, ts FROM fuel_logs"
            " WHERE station_id != '' AND ts >= ? ORDER BY ts",
            (since.isoformat(),),
        ).fetchall()

    def oil_logs(self, chat_id: int):
        return self.db.execute("SELECT * FROM oil_logs WHERE chat_id=? ORDER BY ts", (chat_id,)).fetchall()

    def delete_log(self, table: str, chat_id: int, log_id: int) -> bool:
        assert table in ("fuel_logs", "oil_logs")
        cur = self.db.execute(f"DELETE FROM {table} WHERE id=? AND chat_id=?", (log_id, chat_id))
        self.db.commit()
        return cur.rowcount > 0

    def car_settings(self, chat_id: int) -> dict:
        row = self.db.execute("SELECT * FROM car_settings WHERE chat_id=?", (chat_id,)).fetchone()
        if row:
            return dict(row)
        return {"chat_id": chat_id, "oil_interval_km": 8000, "oil_interval_months": 12, "fuel": "АИ-92", "plate": "",
                "vehicle_type": "ice", "notify_free": 1}

    def save_car_settings(self, chat_id: int, **fields) -> dict:
        cur = self.car_settings(chat_id)
        cur.update({k: v for k, v in fields.items() if v is not None})
        self.db.execute(
            "INSERT OR REPLACE INTO car_settings"
            " (chat_id, oil_interval_km, oil_interval_months, fuel, plate, vehicle_type, notify_free)"
            " VALUES (?,?,?,?,?,?,?)",
            (chat_id, cur["oil_interval_km"], cur["oil_interval_months"], cur["fuel"], cur["plate"],
             cur["vehicle_type"], int(cur["notify_free"])),
        )
        self.db.commit()
        return cur

    # --- карты лояльности ---
    def add_card(self, chat_id: int, ts: datetime, company, title, number, barcode, format) -> int:
        cur = self.db.execute(
            "INSERT INTO loyalty_cards (chat_id, company, title, number, barcode, format, created_ts) VALUES (?,?,?,?,?,?,?)",
            (chat_id, company, title, number, barcode, format, ts.isoformat()),
        )
        self.db.commit()
        return cur.lastrowid

    def cards(self, chat_id: int):
        return self.db.execute("SELECT * FROM loyalty_cards WHERE chat_id=? ORDER BY id", (chat_id,)).fetchall()

    def delete_card(self, chat_id: int, card_id: int) -> bool:
        cur = self.db.execute("DELETE FROM loyalty_cards WHERE id=? AND chat_id=?", (card_id, chat_id))
        self.db.commit()
        return cur.rowcount > 0

    def notice_once(self, chat_id: int, key: str) -> bool:
        """True, если такого напоминания ещё не было (и помечает его отправленным)."""
        cur = self.db.execute("INSERT OR IGNORE INTO notices VALUES (?,?)", (chat_id, key))
        self.db.commit()
        return cur.rowcount == 1

    def users(self):
        return [r["chat_id"] for r in self.db.execute("SELECT chat_id FROM users")]

    def daily_notice_sent(self, chat_id: int, day: date) -> bool:
        cur = self.db.execute(
            "INSERT OR IGNORE INTO daily_notices VALUES (?,?)", (chat_id, day.isoformat())
        )
        self.db.commit()
        return cur.rowcount == 0
