"""SQLite schema additions for browser receipts webhook queue and mandates.

Kept in a small helper module so ``database.py`` stays under the code-health
file-length threshold; called from ``_schema_evidence`` during ``init_db``.
"""
from __future__ import annotations

import sqlite3


def ensure_browser_control_tables(cursor: sqlite3.Cursor) -> None:
    """Create the webhook retry/dead-letter queue and browser mandates tables."""
    # Durable webhook retry queue / dead-letter ledger for receipt archives.
    # A failed push creates one open job per archive; the worker drains due
    # rows with exponential backoff and moves exhausted rows to dead_letter.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS browser_receipt_webhook_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            archive_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'retrying',
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 6,
            next_attempt_at REAL NOT NULL DEFAULT 0,
            last_http_status INTEGER,
            last_error TEXT,
            last_signature TEXT,
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),
            updated_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),
            delivered_at REAL
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_browser_receipt_webhook_jobs_due "
        "ON browser_receipt_webhook_jobs(status, next_attempt_at)"
    )
    # Capability-scoped team mandates (origin allowlist, capabilities,
    # action budget, expiry, revocation) enforced on browser sessions.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS browser_mandates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            team_id INTEGER,
            created_by TEXT NOT NULL DEFAULT 'operator',
            origins_json TEXT NOT NULL,
            capabilities_json TEXT NOT NULL,
            max_actions INTEGER NOT NULL DEFAULT 25,
            used_actions INTEGER NOT NULL DEFAULT 0,
            require_approval INTEGER NOT NULL DEFAULT 1,
            active INTEGER NOT NULL DEFAULT 1,
            expires_at REAL,
            note TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            revoked_at REAL
        )
    """)
