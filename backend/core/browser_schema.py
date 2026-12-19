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
            delivered_at REAL,
            lease_owner TEXT,
            lease_expires_at REAL
        )
    """)
    for column, ddl in (
        ("lease_owner", "ALTER TABLE browser_receipt_webhook_jobs ADD COLUMN lease_owner TEXT"),
        ("lease_expires_at", "ALTER TABLE browser_receipt_webhook_jobs ADD COLUMN lease_expires_at REAL"),
    ):
        try:
            cursor.execute(f"SELECT {column} FROM browser_receipt_webhook_jobs LIMIT 1")
        except sqlite3.OperationalError:
            cursor.execute(ddl)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_browser_receipt_webhook_jobs_due "
        "ON browser_receipt_webhook_jobs(status, next_attempt_at)"
    )
    # Append-only per-attempt webhook delivery audit history (every real POST
    # attempt: manual push, job retry or background worker sweep).
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS browser_receipt_webhook_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id INTEGER,
            archive_id INTEGER NOT NULL,
            attempt_no INTEGER NOT NULL,
            status TEXT NOT NULL,
            http_status INTEGER,
            error TEXT,
            signature TEXT,
            duration_ms INTEGER,
            worker_id TEXT,
            started_at REAL NOT NULL,
            finished_at REAL NOT NULL,
            created_at REAL NOT NULL
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_browser_receipt_webhook_attempts_archive "
        "ON browser_receipt_webhook_attempts(archive_id, id DESC)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_browser_receipt_webhook_attempts_job "
        "ON browser_receipt_webhook_attempts(job_id, id DESC)"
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
    # Per-member RBAC on browser mandates (owner/manager/operator/viewer).
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS browser_mandate_members (
            mandate_id INTEGER NOT NULL,
            email TEXT NOT NULL,
            role TEXT NOT NULL,
            added_by TEXT,
            added_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (mandate_id, email)
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_browser_mandate_members_email "
        "ON browser_mandate_members(email)"
    )
    # Migration: legacy zero-member mandates get their creator seeded as owner
    # so no mandate stays open without member RBAC.
    cursor.execute(
        "SELECT 1 FROM browser_mandates m "
        "WHERE NOT EXISTS (SELECT 1 FROM browser_mandate_members mm "
        "WHERE mm.mandate_id = m.id) LIMIT 1"
    )
    if cursor.fetchone() is not None:
        cursor.execute("""
            INSERT OR IGNORE INTO browser_mandate_members
                (mandate_id, email, role, added_by, added_at, updated_at)
            SELECT id, lower(trim(created_by)), 'owner', 'migration',
                   created_at, updated_at
            FROM browser_mandates
            WHERE id NOT IN (SELECT mandate_id FROM browser_mandate_members)
        """)
