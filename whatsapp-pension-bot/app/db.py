"""SQLite storage: member records, transactions, OTPs, sessions, audit trail.

The member/transaction tables exist so the prototype has something to read.
When the real admin system (or the new vendor's API in January) becomes
available, only `app/providers/` needs to change — see providers/base.py.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS members (
    member_number TEXT PRIMARY KEY,
    national_id   TEXT NOT NULL,
    full_name     TEXT NOT NULL,
    phone         TEXT NOT NULL,
    email         TEXT,
    scheme        TEXT NOT NULL,
    join_date     TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'ACTIVE'
);
CREATE INDEX IF NOT EXISTS idx_members_national_id ON members(national_id);
CREATE INDEX IF NOT EXISTS idx_members_phone ON members(phone);

CREATE TABLE IF NOT EXISTS transactions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    member_number TEXT NOT NULL,
    txn_date      TEXT NOT NULL,
    txn_type      TEXT NOT NULL,      -- CONTRIBUTION | INTEREST | WITHDRAWAL | FEE | TRANSFER_IN
    description   TEXT NOT NULL,
    reference     TEXT,
    amount        REAL NOT NULL,      -- signed: credits positive, debits negative
    FOREIGN KEY (member_number) REFERENCES members(member_number)
);
CREATE INDEX IF NOT EXISTS idx_txn_member_date ON transactions(member_number, txn_date);

CREATE TABLE IF NOT EXISTS otps (
    phone         TEXT PRIMARY KEY,
    member_number TEXT NOT NULL,
    code_hash     TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    attempts      INTEGER NOT NULL DEFAULT 0,
    consumed      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS otp_sends (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    phone    TEXT NOT NULL,
    sent_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_otp_sends_phone ON otp_sends(phone, sent_at);

CREATE TABLE IF NOT EXISTS sessions (
    phone         TEXT PRIMARY KEY,
    member_number TEXT NOT NULL,
    verified_at   TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    state         TEXT NOT NULL DEFAULT 'MENU'
);

CREATE TABLE IF NOT EXISTS pending (
    phone      TEXT PRIMARY KEY,
    state      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    ts     TEXT NOT NULL,
    phone  TEXT,
    event  TEXT NOT NULL,
    detail TEXT
);

CREATE TABLE IF NOT EXISTS processed_messages (
    message_id TEXT PRIMARY KEY,
    seen_at    TEXT NOT NULL
);
"""


def _ensure_parent(path: str) -> None:
    parent = Path(path).parent
    if str(parent) not in {"", "."}:
        os.makedirs(parent, exist_ok=True)


def connect() -> sqlite3.Connection:
    _ensure_parent(settings.db_path)
    conn = sqlite3.connect(settings.db_path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def cursor() -> Iterator[sqlite3.Cursor]:
    conn = connect()
    try:
        cur = conn.cursor()
        yield cur
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def log_event(phone: str | None, event: str, detail: str = "") -> None:
    """Audit trail. Deliberately records no OTP codes and no balances."""
    from .util import now_iso

    with cursor() as cur:
        cur.execute(
            "INSERT INTO audit (ts, phone, event, detail) VALUES (?, ?, ?, ?)",
            (now_iso(), phone, event, detail),
        )


def already_processed(message_id: str) -> bool:
    """Meta retries webhook deliveries; process each message once."""
    from .util import now_iso

    if not message_id:
        return False
    with cursor() as cur:
        cur.execute("SELECT 1 FROM processed_messages WHERE message_id = ?", (message_id,))
        if cur.fetchone():
            return True
        cur.execute(
            "INSERT INTO processed_messages (message_id, seen_at) VALUES (?, ?)",
            (message_id, now_iso()),
        )
    return False
