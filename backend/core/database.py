"""
Database & Semantic Memory Management
=====================================
This module handles the 'Memory' of the browser. It creates a local
SQLite database that stores everything the agent finds.

The 'vec0' part allows us to save text as numbers (vectors) so the
AI can 'remember' things by their meaning, not just exact words.

Refactored with connection pooling and context manager support.
"""

import sqlite3

try:
    import sqlite_vec
except ImportError as e:
    raise ImportError(
        "The 'sqlite-vec' package is required for Jambubrowser's vector memory "
        "store but is not installed. Install it with:\n"
        "    pip install sqlite-vec\n"
        "or reinstall the project dependencies:\n"
        "    pip install -r requirements.txt"
    ) from e

import logging
import os
import threading
from contextlib import contextmanager
from typing import Optional

log = logging.getLogger("jambu.database")

DB_PATH = os.environ.get("JAMBU_DB_PATH", "rag_data.db")

# Module-level singleton for in-memory databases to allow cross-request state sharing
_memory_db_conn = None
_memory_db_lock = threading.Lock()

# Thread-local connection pool
_local = threading.local()

def _get_local_conn() -> Optional[sqlite3.Connection]:
    """Get the thread-local connection if it exists."""
    return getattr(_local, 'conn', None)

def _set_local_conn(conn: sqlite3.Connection):
    """Set the thread-local connection."""
    _local.conn = conn

def init_db(db_path: str = None) -> sqlite3.Connection:
    """
    Initializes the local database and creates the tables needed for
    storing research documents, vector embeddings, and background missions.
    
    Returns a connection. Caller is responsible for closing it unless
    using get_db() context manager.
    """
    global _memory_db_conn
    path = db_path or DB_PATH
    
    # Reuse singleton connection for in-memory databases
    if path == ":memory:":
        with _memory_db_lock:
            if _memory_db_conn is None:
                # check_same_thread=False because FastAPI's threadpool may
                # call into this from a different thread than the one that
                # first opened the connection. Access is serialized via
                # _memory_db_lock and a per-call lock in get_db().
                _memory_db_conn = sqlite3.connect(path, check_same_thread=False)
                _memory_db_conn.row_factory = sqlite3.Row
                # Enable load extension if supported (not available in Apple's Python)
                if hasattr(_memory_db_conn, 'enable_load_extension'):
                    _memory_db_conn.enable_load_extension(True)
                    sqlite_vec.load(_memory_db_conn)
                    _memory_db_conn.enable_load_extension(False)
                else:
                    # Fallback: try to load sqlite_vec without extension loading
                    try:
                        sqlite_vec.load(_memory_db_conn)
                    except Exception:
                        log.debug("sqlite_vec unavailable; vector tables stay disabled",
                                                  exc_info=True)
            conn = _memory_db_conn
    else:
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        # Enable load extension if supported (not available in Apple's Python)
        if hasattr(conn, 'enable_load_extension'):
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
        else:
            # Fallback: try to load sqlite_vec without extension loading
            try:
                sqlite_vec.load(conn)
            except Exception:
                log.debug("sqlite_vec unavailable; vector tables stay disabled",
                                          exc_info=True)
    
    cursor = conn.cursor()
    

    # DDL runs in this exact order; the helpers are the original blocks,
    # split at the section banners that were already in this function.
    # Order matters: FTS triggers reference their base table, and the
    # migration ALTERs assume the table they extend exists.
    _schema_core(cursor)
    _schema_harness_compat(cursor)
    _schema_analytics(cursor)
    _schema_billing(cursor)
    _schema_recordings(cursor)
    _schema_monitors(cursor)
    _schema_qa(cursor)
    _schema_meshpay_anchors(cursor)
    _schema_x402(cursor)
    _schema_evidence(cursor)
    _schema_decentralized(cursor)
    _schema_meshpay_walleting(cursor)
    _schema_simulation(cursor)
    _schema_page_changes(cursor)
    _schema_crawl_jobs(cursor)
    conn.commit()
    return conn


def _schema_core(cursor: sqlite3.Cursor) -> None:
    """Documents, embeddings, missions, tools, vault, consensus, sessions."""

    # Standard table for raw text and URLs
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT,
            text TEXT,
            created_at REAL DEFAULT (julianday('now'))
        )
    """)
    
    # Try to create vector table for high-speed AI 'meaning' search
    # This will fail if sqlite-vec is not available
    _sqlite_vec_available = False
    try:
        cursor.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS vec_documents USING vec0(
                id INTEGER PRIMARY KEY,
                embedding float[384]
            )
        """)
        _sqlite_vec_available = True
    except Exception:
        # sqlite-vec not available, create a fallback table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS vec_documents (
                id INTEGER PRIMARY KEY,
                embedding BLOB
            )
        """)
    
    # Cache for embeddings to save computer power
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS embedding_cache (
            hash TEXT PRIMARY KEY,
            embedding BLOB
        )
    """)
    
    # Tables for background tasks and custom AI skills
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS missions (
            id TEXT PRIMARY KEY,
            query TEXT,
            status TEXT DEFAULT 'active',
            last_run REAL,
            next_run REAL,
            schedule TEXT,
            created_at REAL DEFAULT (julianday('now'))
        )
    """)
    
    # Migration: Add next_run column if missing (for existing databases)
    try:
        cursor.execute("SELECT next_run FROM missions LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE missions ADD COLUMN next_run REAL")
    
    # Migration: Add schedule column if missing (for existing databases)
    try:
        cursor.execute("SELECT schedule FROM missions LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE missions ADD COLUMN schedule TEXT")

    # Mission results — each run of a mission stores its collected result
    # text, success flag, and optional sources JSON. Without this table
    # the scheduler only kept a hash for dedup and threw away the actual
    # research output.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS mission_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mission_id TEXT NOT NULL,
            run_at REAL NOT NULL,
            result_text TEXT,
            success INTEGER DEFAULT 1,
            sources_json TEXT,
            FOREIGN KEY (mission_id) REFERENCES missions(id) ON DELETE CASCADE
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_mission_results_mission_id "
        "ON mission_results(mission_id, run_at DESC)"
    )

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS custom_tools (
            name TEXT PRIMARY KEY,
            description TEXT,
            file_path TEXT,
            created_at REAL DEFAULT (julianday('now'))
        )
    """)
    
    # Credential vault table (Phase 1: Foundation Hardening)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS credential_vault (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            domain TEXT NOT NULL,
            url_pattern TEXT,
            username TEXT,
            password_encrypted TEXT NOT NULL,
            metadata TEXT,
            created_at REAL DEFAULT (julianday('now')),
            last_used REAL,
            UNIQUE(domain, username)
        )
    """)
    
    # Consensus engine tables (Phase 4: Federated Sovereign Mesh)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS proposals (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT,
            options_json TEXT NOT NULL DEFAULT '[]',
            required_nodes INTEGER NOT NULL DEFAULT 3,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at REAL NOT NULL,
            decided_at REAL,
            winner TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS votes (
            id TEXT PRIMARY KEY,
            proposal_id TEXT NOT NULL,
            node_id TEXT NOT NULL,
            choice TEXT NOT NULL,
            confidence REAL NOT NULL DEFAULT 1.0,
            reasoning TEXT,
            created_at REAL NOT NULL,
            FOREIGN KEY (proposal_id) REFERENCES proposals(id),
            UNIQUE(proposal_id, node_id)
        )
    """)
    # Browser session persistence table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS browser_sessions (
            id TEXT PRIMARY KEY,
            name TEXT,
            cookies TEXT,
            local_storage TEXT,
            user_agent TEXT,
            proxy TEXT,
            created_at REAL DEFAULT (julianday('now')),
            last_used REAL
        )
    """)


def _schema_harness_compat(cursor: sqlite3.Cursor) -> None:
    """Memory store (FTS5) and session tables."""

    # ── Phase 1: Harness Gateway Compatibility ──────────────────────────
    # Memory entries (Harness-compatible FTS5 store)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS memory_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL DEFAULT 'general',
            key TEXT NOT NULL,
            value TEXT NOT NULL,
            importance REAL DEFAULT 0.5,
            created_at REAL DEFAULT (julianday('now')),
            last_accessed REAL,
            access_count INTEGER DEFAULT 0
        )
    """)

    # FTS5 virtual table for full-text memory search
    cursor.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
            category, key, value,
            content='memory_entries',
            content_rowid='id'
        )
    """)

    # Auto-sync triggers: keep FTS5 in sync with memory_entries
    cursor.execute("""
        CREATE TRIGGER IF NOT EXISTS memory_fts_insert AFTER INSERT ON memory_entries BEGIN
            INSERT INTO memory_fts(rowid, category, key, value)
            VALUES (new.id, new.category, new.key, new.value);
        END
    """)

    cursor.execute("""
        CREATE TRIGGER IF NOT EXISTS memory_fts_delete AFTER DELETE ON memory_entries BEGIN
            INSERT INTO memory_fts(memory_fts, rowid, category, key, value)
            VALUES ('delete', old.id, old.category, old.key, old.value);
        END
    """)

    cursor.execute("""
        CREATE TRIGGER IF NOT EXISTS memory_fts_update AFTER UPDATE ON memory_entries BEGIN
            INSERT INTO memory_fts(memory_fts, rowid, category, key, value)
            VALUES ('delete', old.id, old.category, old.key, old.value);
            INSERT INTO memory_fts(rowid, category, key, value)
            VALUES (new.id, new.category, new.key, new.value);
        END
    """)

    # Sessions table (Harness-compatible)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            name TEXT,
            created_at REAL DEFAULT (julianday('now')),
            last_active REAL,
            task_count INTEGER DEFAULT 0,
            total_duration_ms INTEGER DEFAULT 0,
            endpoints_used TEXT,
            status TEXT DEFAULT 'active'
        )
    """)


def _schema_analytics(cursor: sqlite3.Cursor) -> None:
    """Task metrics, tool usage, provider quota, session analytics."""

    # ── Phase 1: Analytics Engine ─────────────────────────────────────────
    # Task performance metrics
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS task_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            endpoint TEXT NOT NULL,
            method TEXT NOT NULL,
            status TEXT NOT NULL,
            duration_ms INTEGER,
            error_type TEXT,
            session_id TEXT,
            timestamp REAL DEFAULT (julianday('now'))
        )
    """)

    # Tool usage tracking
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS tool_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tool_name TEXT UNIQUE NOT NULL,
            call_count INTEGER DEFAULT 0,
            success_count INTEGER DEFAULT 0,
            failure_count INTEGER DEFAULT 0,
            total_duration_ms INTEGER DEFAULT 0,
            avg_duration_ms REAL DEFAULT 0.0,
            last_used REAL
        )
    """)

    # Provider quota tracking
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS provider_quota (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider TEXT UNIQUE NOT NULL,
            daily_limit INTEGER,
            daily_used INTEGER DEFAULT 0,
            reset_date TEXT
        )
    """)

    # Session analytics
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS session_analytics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            task_count INTEGER DEFAULT 0,
            total_duration_ms INTEGER DEFAULT 0,
            endpoints_used TEXT,
            started_at REAL,
            ended_at REAL,
            FOREIGN KEY (session_id) REFERENCES sessions(id)
        )
    """)


def _schema_billing(cursor: sqlite3.Cursor) -> None:
    """API keys, usage and audit-history tables."""

    # ── API Keys & Billing ─────────────────────────────────────────────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS api_keys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key_prefix TEXT NOT NULL,
            key_hash TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            tier TEXT NOT NULL DEFAULT 'free',
            owner TEXT NOT NULL DEFAULT 'default',
            created_at REAL DEFAULT (julianday('now')),
            last_used REAL,
            is_active INTEGER NOT NULL DEFAULT 1,
            monthly_audit_limit INTEGER NOT NULL DEFAULT 6
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS audit_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key_id INTEGER NOT NULL,
            audit_mode TEXT NOT NULL,
            url TEXT NOT NULL,
            findings_count INTEGER DEFAULT 0,
            duration_ms REAL DEFAULT 0.0,
            created_at REAL DEFAULT (julianday('now')),
            FOREIGN KEY (key_id) REFERENCES api_keys(id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS audit_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT NOT NULL,
            title TEXT,
            mode TEXT NOT NULL,
            total_findings INTEGER DEFAULT 0,
            critical_count INTEGER DEFAULT 0,
            high_count INTEGER DEFAULT 0,
            medium_count INTEGER DEFAULT 0,
            low_count INTEGER DEFAULT 0,
            info_count INTEGER DEFAULT 0,
            findings_json TEXT,
            share_token TEXT UNIQUE,
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL))
        )
    """)


def _schema_recordings(cursor: sqlite3.Cursor) -> None:
    """Session record/replay plus dismissed findings."""

    # ── Session record / replay ─────────────────────────────────────────
    # A "recording" captures every navigation + action of a scripted run
    # so a failed audit or agent run can be replayed step-by-step later.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS session_recordings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            start_url TEXT NOT NULL,
            steps_json TEXT NOT NULL DEFAULT '[]',
            step_count INTEGER DEFAULT 0,
            duration_ms REAL DEFAULT 0.0,
            status TEXT NOT NULL DEFAULT 'recording',
            error TEXT,
            created_at REAL DEFAULT (julianday('now')),
            updated_at REAL
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS teams (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            slug TEXT UNIQUE NOT NULL,
            owner TEXT NOT NULL DEFAULT 'default',
            plan TEXT NOT NULL DEFAULT 'team',
            created_at REAL DEFAULT (julianday('now'))
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS team_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            team_id INTEGER NOT NULL,
            email TEXT NOT NULL,
            name TEXT,
            role TEXT NOT NULL DEFAULT 'member',
            invited_at REAL DEFAULT (julianday('now')),
            joined_at REAL,
            FOREIGN KEY (team_id) REFERENCES teams(id),
            UNIQUE(team_id, email)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS finding_assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            audit_id INTEGER NOT NULL,
            finding_id TEXT NOT NULL,
            team_id INTEGER NOT NULL,
            assigned_to TEXT NOT NULL,
            assigned_by TEXT NOT NULL DEFAULT 'default',
            status TEXT NOT NULL DEFAULT 'open',
            notes TEXT,
            created_at REAL DEFAULT (julianday('now')),
            resolved_at REAL,
            FOREIGN KEY (audit_id) REFERENCES audit_history(id),
            FOREIGN KEY (team_id) REFERENCES teams(id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS team_activity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            team_id INTEGER NOT NULL,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            target TEXT,
            details TEXT,
            created_at REAL DEFAULT (julianday('now')),
            FOREIGN KEY (team_id) REFERENCES teams(id)
        )
    """)

    # ── Dismissed findings ─────────────────────────────────────────────────
    # Lets users mark a finding as a false-positive / not-applicable. The
    # "fingerprint" is the content_hash from the canonical JSON export
    # (employee + category + severity + title), so dismissal survives across
    # re-audits of the same URL even when the per-audit finding ID changes.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS dismissed_findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fingerprint TEXT NOT NULL,
            url TEXT NOT NULL,
            employee TEXT NOT NULL,
            category TEXT NOT NULL,
            severity TEXT NOT NULL,
            title TEXT NOT NULL,
            reason TEXT,
            dismissed_by TEXT NOT NULL DEFAULT 'default',
            dismissed_at REAL DEFAULT (julianday('now')),
            UNIQUE(fingerprint, url)
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_dismissed_url ON dismissed_findings(url)"
    )


def _schema_monitors(cursor: sqlite3.Cursor) -> None:
    """Audit monitors and flow monitors with their run tables."""

    # ── Audit monitors ─────────────────────────────────────────────────────
    # Recurring audits with regression alerting: a monitor re-runs the audit
    # pipeline on an interval and diffs the active findings against the
    # previous run. "Regressions" are new findings at or above `fail_on`.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS audit_monitors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT 'quick',
            interval_minutes INTEGER NOT NULL DEFAULT 1440,
            fail_on TEXT NOT NULL DEFAULT 'high',
            webhook_url TEXT,
            enabled INTEGER NOT NULL DEFAULT 1,
            visual_threshold_pct REAL DEFAULT 2.0,
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),
            last_run_at REAL,
            last_status TEXT,
            last_finding_count INTEGER,
            last_error TEXT
        )
    """)
    # Migration: visual regression threshold (for databases created before
    # visual diffing existed).
    try:
        cursor.execute("SELECT visual_threshold_pct FROM audit_monitors LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute(
            "ALTER TABLE audit_monitors ADD COLUMN visual_threshold_pct REAL DEFAULT 2.0"
        )
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS audit_monitor_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            monitor_id INTEGER NOT NULL,
            run_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),
            status TEXT NOT NULL,
            baseline INTEGER DEFAULT 0,
            total_findings INTEGER DEFAULT 0,
            new_findings INTEGER DEFAULT 0,
            resolved_findings INTEGER DEFAULT 0,
            by_severity TEXT,
            fingerprints TEXT,
            new_fingerprints TEXT,
            resolved_fingerprints TEXT,
            screenshot_b64 TEXT,
            visual_change_pct REAL,
            error TEXT,
            FOREIGN KEY (monitor_id) REFERENCES audit_monitors(id)
        )
    """)
    # Migration: screenshot + visual diff columns.
    for column, ddl in (
        ("screenshot_b64", "ALTER TABLE audit_monitor_runs ADD COLUMN screenshot_b64 TEXT"),
        ("visual_change_pct", "ALTER TABLE audit_monitor_runs ADD COLUMN visual_change_pct REAL"),
    ):
        try:
            cursor.execute(f"SELECT {column} FROM audit_monitor_runs LIMIT 1")
        except sqlite3.OperationalError:
            cursor.execute(ddl)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_monitor_runs ON audit_monitor_runs(monitor_id, run_at DESC)"
    )

    # ── Flow monitors: recurring agent test flows ──────────────────────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS flow_monitors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            url TEXT NOT NULL,
            steps TEXT NOT NULL,
            local INTEGER DEFAULT 1,
            approve INTEGER DEFAULT 0,
            network TEXT,
            interval_minutes INTEGER DEFAULT 1440,
            webhook_url TEXT,
            enabled INTEGER DEFAULT 1,
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),
            last_run_at REAL,
            last_status TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS flow_monitor_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            monitor_id INTEGER NOT NULL,
            run_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),
            status TEXT NOT NULL,
            ok INTEGER DEFAULT 0,
            passed INTEGER DEFAULT 0,
            failed INTEGER DEFAULT 0,
            total INTEGER DEFAULT 0,
            duration_ms INTEGER DEFAULT 0,
            failed_steps TEXT,
            console_errors TEXT,
            artifacts TEXT,
            error TEXT,
            FOREIGN KEY (monitor_id) REFERENCES flow_monitors(id)
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_flow_monitor_runs "
        "ON flow_monitor_runs(monitor_id, run_at DESC)"
    )


def _schema_qa(cursor: sqlite3.Cursor) -> None:
    """QA cases, runs, heal events, datasets, flake quarantine, viewport matrix."""

    # ── QA test cases (Milestone 1: AI QA team) ───────────────────────
    # Managed test-case model: suite → case → runs, plus heal events and
    # per-case procedural-learning pointers. Runs reuse the flow-report
    # vocabulary so every executor (run_test, monitors) persists verdicts.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS qa_cases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            url TEXT NOT NULL,
            goal TEXT DEFAULT '',
            kind TEXT DEFAULT 'smoke',
            steps TEXT NOT NULL,
            severity TEXT DEFAULT 'medium',
            owner TEXT DEFAULT '',
            enabled INTEGER DEFAULT 1,
            procedural_key TEXT DEFAULT '',
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),
            updated_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),
            last_run_at REAL,
            last_status TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS qa_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id INTEGER NOT NULL,
            run_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),
            status TEXT NOT NULL,
            ok INTEGER DEFAULT 0,
            passed INTEGER DEFAULT 0,
            failed INTEGER DEFAULT 0,
            total INTEGER DEFAULT 0,
            duration_ms INTEGER DEFAULT 0,
            healed_steps INTEGER DEFAULT 0,
            failed_steps TEXT,
            console_errors TEXT,
            healed_events TEXT,
            artifacts TEXT,
            report TEXT,
            error TEXT,
            FOREIGN KEY (case_id) REFERENCES qa_cases(id)
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_qa_runs "
        "ON qa_runs(case_id, run_at DESC)"
    )
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS qa_heal_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id INTEGER,
            run_id INTEGER,
            step_index INTEGER DEFAULT 0,
            old_target TEXT DEFAULT '',
            new_target TEXT DEFAULT '',
            new_ref TEXT DEFAULT '',
            strategy TEXT DEFAULT 'resnapshot',
            status TEXT DEFAULT 'proposed',
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),
            decided_at REAL,
            decided_by TEXT DEFAULT ''
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_qa_heal_events "
        "ON qa_heal_events(case_id, status)"
    )

    # ── QA datasets (Milestone 2: data-driven runs) ───────────────────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS qa_datasets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            rows_json TEXT NOT NULL,
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL))
        )
    """)
    for column, ddl in (
        ("dataset_id", "ALTER TABLE qa_cases ADD COLUMN dataset_id INTEGER"),
        ("dataset_rows", "ALTER TABLE qa_runs ADD COLUMN dataset_rows INTEGER DEFAULT 0"),
        ("dataset_index", "ALTER TABLE qa_runs ADD COLUMN dataset_index INTEGER"),
    ):
        try:
            cursor.execute(f"SELECT {column} FROM "
                           f"{'qa_cases' if column == 'dataset_id' else 'qa_runs'} LIMIT 1")
        except sqlite3.OperationalError:
            cursor.execute(ddl)

    # ── QA flake quarantine (Milestone 2: trustworthy gates) ──────────
    # A red gate nobody trusts is worse than no gate: flaky cases are
    # retried once, flagged, and auto-quarantined past a streak — then
    # auto-promoted back after a green streak.
    for table, column, ddl in (
        ("qa_cases", "quarantined",
         "ALTER TABLE qa_cases ADD COLUMN quarantined INTEGER DEFAULT 0"),
        ("qa_cases", "quarantine_reason",
         "ALTER TABLE qa_cases ADD COLUMN quarantine_reason TEXT"),
        ("qa_cases", "flaky_count",
         "ALTER TABLE qa_cases ADD COLUMN flaky_count INTEGER DEFAULT 0"),
        ("qa_cases", "consecutive_passes",
         "ALTER TABLE qa_cases ADD COLUMN consecutive_passes INTEGER DEFAULT 0"),
        ("qa_cases", "auto_retry",
         "ALTER TABLE qa_cases ADD COLUMN auto_retry INTEGER DEFAULT 1"),
        ("qa_runs", "attempt",
         "ALTER TABLE qa_runs ADD COLUMN attempt INTEGER DEFAULT 1"),
        ("qa_runs", "flaky",
         "ALTER TABLE qa_runs ADD COLUMN flaky INTEGER DEFAULT 0"),
        # ── QA × viewport matrix (Milestone 3) ─────────────────────────
        ("qa_runs", "variant",
         "ALTER TABLE qa_runs ADD COLUMN variant TEXT"),
    ):
        try:
            cursor.execute(f"SELECT {column} FROM {table} LIMIT 1")
        except sqlite3.OperationalError:
            cursor.execute(ddl)


def _schema_meshpay_anchors(cursor: sqlite3.Cursor) -> None:
    """Anchored receipt-epoch roots."""

    # ── MeshPay: anchored receipt-epoch roots ──────────────────────────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS meshpay_anchors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            epoch INTEGER NOT NULL,
            root TEXT NOT NULL,
            receipts INTEGER DEFAULT 0,
            cluster TEXT NOT NULL,
            transport TEXT NOT NULL,
            signature TEXT NOT NULL,
            memo TEXT NOT NULL,
            epoch_size INTEGER DEFAULT 50,
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL))
        )
    """)
    # Migration: anchor records must remember the epoch size they were
    # computed with, or later re-verification groups receipts differently
    # and reports a false "unavailable".
    try:
        cursor.execute("SELECT epoch_size FROM meshpay_anchors LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute(
            "ALTER TABLE meshpay_anchors ADD COLUMN epoch_size INTEGER DEFAULT 50"
        )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_meshpay_anchors ON meshpay_anchors(created_at DESC)"
    )


def _schema_x402(cursor: sqlite3.Cursor) -> None:
    """x402 paywall receipts and in-flight payment claims."""

    # ── x402 paywall receipts (HTTP-native agent payments) ─────────────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS x402_receipts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            resource TEXT NOT NULL,
            amount TEXT NOT NULL,
            asset TEXT NOT NULL,
            network TEXT NOT NULL,
            pay_to TEXT NOT NULL,
            payer TEXT,
            tx TEXT,
            nonce TEXT,
            status TEXT NOT NULL,
            facilitator TEXT NOT NULL,
            receipt_hash TEXT NOT NULL,
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL))
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_x402_receipts ON x402_receipts(created_at DESC)"
    )
    # In-flight payment claims: one authorisation can only be spent once, even
    # under concurrent requests (the receipt row is written after settlement).
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS x402_nonce_claims (
            nonce TEXT PRIMARY KEY,
            resource TEXT,
            status TEXT NOT NULL,
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL))
        )
    """)


def _schema_evidence(cursor: sqlite3.Cursor) -> None:
    """Signed evidence bundles."""

    # ── Evidence bundles (signed, third-party-verifiable claims) ───────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS evidence_bundles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            version INTEGER DEFAULT 1,
            algorithm TEXT DEFAULT 'ed25519',
            kind TEXT NOT NULL,
            subject_json TEXT,
            payload_canonical TEXT,
            payload_hash TEXT NOT NULL,
            statement_hash TEXT,
            signature TEXT NOT NULL,
            public_key TEXT NOT NULL,
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),
            anchor_signature TEXT,
            anchor_cluster TEXT,
            anchor_transport TEXT,
            anchored_at REAL
        )
    """)
    # Migration: the first cut of this table lacked version/algorithm, which
    # made stored bundles fail verification on reconstruction.
    for column, ddl in (
        ("version", "ALTER TABLE evidence_bundles ADD COLUMN version INTEGER DEFAULT 1"),
        ("algorithm", "ALTER TABLE evidence_bundles ADD COLUMN algorithm TEXT DEFAULT 'ed25519'"),
    ):
        try:
            cursor.execute(f"SELECT {column} FROM evidence_bundles LIMIT 1")
        except sqlite3.OperationalError:
            cursor.execute(ddl)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_evidence_bundles ON evidence_bundles(created_at DESC)"
    )
    # Append-only receipts archive (SIEM/audit export); evidence_bundle_id
    # links an archive to the signed bundle created from the same snapshot.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS browser_receipt_archives (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),
            step_count INTEGER NOT NULL,
            chain_valid INTEGER NOT NULL,
            chain_genesis TEXT,
            chain_head TEXT,
            merkle_root TEXT,
            payload_json TEXT NOT NULL,
            evidence_bundle_id INTEGER,
            webhook_status TEXT,
            webhook_attempts INTEGER DEFAULT 0,
            webhook_error TEXT,
            webhook_delivered_at REAL,
            webhook_signature TEXT
        )
    """)
    for column, ddl in (
        ("webhook_status", "ALTER TABLE browser_receipt_archives ADD COLUMN webhook_status TEXT"),
        ("webhook_attempts", "ALTER TABLE browser_receipt_archives ADD COLUMN webhook_attempts INTEGER DEFAULT 0"),
        ("webhook_error", "ALTER TABLE browser_receipt_archives ADD COLUMN webhook_error TEXT"),
        ("webhook_delivered_at", "ALTER TABLE browser_receipt_archives ADD COLUMN webhook_delivered_at REAL"),
        ("webhook_signature", "ALTER TABLE browser_receipt_archives ADD COLUMN webhook_signature TEXT"),
    ):
        try:
            cursor.execute(f"SELECT {column} FROM browser_receipt_archives LIMIT 1")
        except sqlite3.OperationalError:
            cursor.execute(ddl)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_browser_receipt_archives "
        "ON browser_receipt_archives(created_at DESC)"
    )
    from backend.core.browser_schema import ensure_browser_control_tables

    ensure_browser_control_tables(cursor)


def _schema_decentralized(cursor: sqlite3.Cursor) -> None:
    """A2A tasks and worker verdicts."""

    # ── A2A tasks (agent-to-agent hires) ───────────────────────────────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS a2a_tasks (
            id TEXT PRIMARY KEY,
            context_id TEXT,
            skill TEXT NOT NULL,
            state TEXT NOT NULL,
            message_json TEXT,
            artifacts_json TEXT,
            history_json TEXT,
            status_message TEXT,
            error TEXT,
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),
            updated_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL))
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_a2a_tasks ON a2a_tasks(updated_at DESC)"
    )

    # ── Worker verdicts (verification tiers for paid compute) ──────────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS worker_verdicts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            worker_id TEXT NOT NULL,
            verdict TEXT NOT NULL,
            tier TEXT NOT NULL,
            detail_json TEXT,
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL))
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_worker_verdicts ON worker_verdicts(created_at DESC)"
    )


def _schema_meshpay_walleting(cursor: sqlite3.Cursor) -> None:
    """Provider wallets and payout batches."""

    # ── MeshPay Stage 1: provider wallets + payout batches ─────────────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS meshpay_wallets (
            node_id TEXT PRIMARY KEY,
            wallet_address TEXT NOT NULL,
            source TEXT DEFAULT 'manual',
            updated_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL))
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS meshpay_payouts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            epoch_index INTEGER NOT NULL,
            epoch_size INTEGER NOT NULL,
            epoch_root TEXT,
            dct_usd_rate REAL,
            protocol_fee_pct REAL,
            status TEXT NOT NULL,
            cluster TEXT NOT NULL,
            transport TEXT NOT NULL,
            total_usdc REAL DEFAULT 0,
            payable_usdc REAL DEFAULT 0,
            instructions_json TEXT,
            unbound_json TEXT,
            tx TEXT,
            approved_by TEXT,
            approved_at REAL,
            executed_at REAL,
            error TEXT,
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),
            updated_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL))
        )
    """)
    for column, ddl in (
        ("dct_usd_rate", "ALTER TABLE meshpay_payouts ADD COLUMN dct_usd_rate REAL"),
        ("protocol_fee_pct", "ALTER TABLE meshpay_payouts ADD COLUMN protocol_fee_pct REAL"),
    ):
        try:
            cursor.execute(f"SELECT {column} FROM meshpay_payouts LIMIT 1")
        except sqlite3.OperationalError:
            cursor.execute(ddl)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_meshpay_payouts ON meshpay_payouts(created_at DESC)"
    )


def _schema_simulation(cursor: sqlite3.Cursor) -> None:
    """Decentralised simulation compute jobs."""

    # ── Decentralised simulation compute jobs ─────────────────────────
    # spec_hash is the frozen job definition (frozen before dispatch);
    # idempotency_key makes a retried submit return the original job
    # instead of charging for the same work twice.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS simulation_jobs (
            id TEXT PRIMARY KEY,
            idempotency_key TEXT,
            spec_hash TEXT NOT NULL,
            spec_json TEXT NOT NULL,
            status TEXT NOT NULL,
            tier TEXT,
            replicas INTEGER DEFAULT 1,
            quote_json TEXT,
            result_json TEXT,
            charged_dct REAL DEFAULT 0,
            error TEXT,
            created_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),
            updated_at REAL DEFAULT (CAST(strftime('%s','now') AS REAL))
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_simulation_jobs_created "
        "ON simulation_jobs(created_at DESC)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_simulation_jobs_spec_hash "
        "ON simulation_jobs(spec_hash)"
    )
    # Partial unique index: only submitted (keyed) jobs are deduplicated.
    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_simulation_jobs_idempotency
        ON simulation_jobs(idempotency_key) WHERE idempotency_key IS NOT NULL
    """)




@contextmanager
def get_db(db_path: str = None):
    """
    Context manager for database connections.

    Usage:
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT ...")

    Automatically commits on success, rolls back on exception.
    Does NOT close in-memory singleton connections (shared across requests).
    """
    path = db_path or DB_PATH
    is_memory = (path == ":memory:")
    conn = init_db(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        if not is_memory:
            conn.close()


@contextmanager
def get_db_cursor(db_path: str = None):
    """
    Context manager that provides a cursor directly.
    
    Usage:
        with get_db_cursor() as cursor:
            cursor.execute("SELECT ...")
            rows = cursor.fetchall()
    """
    with get_db(db_path) as conn:
        cursor = conn.cursor()
        try:
            yield cursor
        finally:
            cursor.close()


def clear_memory(db_path: str = None):
    """Wipes all saved research data. Use this for a fresh start."""
    with get_db(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM documents")
        cursor.execute("DELETE FROM vec_documents")
        # Don't clear missions, custom_tools, or credential_vault
        conn.commit()


def clear_all(db_path: str = None):
    """Wipes ALL data including missions, tools, and credentials."""
    with get_db(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM documents")
        cursor.execute("DELETE FROM vec_documents")
        cursor.execute("DELETE FROM embedding_cache")
        cursor.execute("DELETE FROM missions")
        cursor.execute("DELETE FROM custom_tools")
        cursor.execute("DELETE FROM credential_vault")
        cursor.execute("DELETE FROM browser_sessions")
        conn.commit()


def smart_chunking(text: str) -> list:
    """
    Splits text into overlapping semantic chunks for indexing.
    Uses paragraph breaks and sentence boundaries.
    
    Args:
        text: Raw text to chunk
        
    Returns:
        List of text chunks (max ~1000 chars each)
    """
    import re
    chunks = re.split(r'\n\n|\.\s', text)
    processed = []
    current = ""
    for c in chunks:
        if len(current) + len(c) < 1000:
            current += c + " "
        else:
            if current.strip():
                processed.append(current.strip())
            current = c + " "
    if current.strip():
        processed.append(current.strip())
    return processed if processed else [text[:1000]]


def get_stats(db_path: str = None) -> dict:
    """Returns statistics about the database contents."""
    with get_db_cursor(db_path) as cursor:
        cursor.execute("SELECT COUNT(*) FROM documents")
        doc_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM missions WHERE status = 'active'")
        mission_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM custom_tools")
        tool_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM credential_vault")
        cred_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM browser_sessions")
        session_count = cursor.fetchone()[0]
    
    return {
        "documents": doc_count,
        "active_missions": mission_count,
        "custom_tools": tool_count,
        "credentials": cred_count,
        "browser_sessions": session_count,
        "db_path": db_path or DB_PATH
    }


# ── Phase 1: Harness Gateway Compatibility Helpers ────────────────────────

def memory_add(category: str, key: str, value: str,
 importance: float = 0.5, db_path: str = None) -> int:
    """Add a memory entry. Returns the row ID."""
    with get_db(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO memory_entries (category, key, value, importance) VALUES (?, ?, ?, ?)",
            (category, key, value, importance)
        )
        return cursor.lastrowid


def memory_search(query: str, limit: int = 10, db_path: str = None) -> list:
    """
    FTS5 full-text search over memory entries.
    Uses bm25 ranking with importance weighting.
    """
    with get_db(db_path) as conn:
        cursor = conn.cursor()
        try:
            # Try bm25 ranking (SQLite FTS5)
            cursor.execute("""
                SELECT m.id, m.category, m.key, m.value, m.importance,
                       bm25(memory_fts) as rank,
                       CAST(m.importance * 40 + m.access_count * 3 AS REAL) / 100 AS relevance
 FROM memory_fts f
                JOIN memory_entries m ON m.id = f.rowid
                WHERE memory_fts MATCH ?
                ORDER BY relevance DESC, rank ASC
                LIMIT ?
            """, (query, limit))
        except Exception:
            # Fallback: LIKE search
            cursor.execute("""
                SELECT id, category, key, value, importance, 0 as rank, importance as relevance
                FROM memory_entries
                WHERE key LIKE ? OR value LIKE ?
                ORDER BY importance DESC
                LIMIT ?
            """, (f"%{query}%", f"%{query}%", limit))

        rows = cursor.fetchall()
        # Update access stats
        for row in rows:
            cursor.execute(
                "UPDATE memory_entries SET last_accessed = julianday('now'), access_count = access_count + 1 WHERE id = ?",
                (row[0],)
            )
        return [dict(row) for row in rows]


def memory_list(category: str = None, limit: int = 50, db_path: str = None) -> list:
    """List memory entries, optionally filtered by category."""
    with get_db(db_path) as conn:
        cursor = conn.cursor()
        if category:
            cursor.execute("""
                SELECT id, category, key, value, importance, created_at, access_count
                FROM memory_entries
                WHERE category = ?
                ORDER BY importance DESC, created_at DESC
                LIMIT ?
            """, (category, limit))
        else:
            cursor.execute("""
                SELECT id, category, key, value, importance, created_at, access_count
                FROM memory_entries
                ORDER BY importance DESC, created_at DESC
                LIMIT ?
            """, (limit,))
        return [dict(row) for row in cursor.fetchall()]


def memory_delete(entry_id: int, db_path: str = None) -> bool:
    """Delete a memory entry by ID."""
    with get_db(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM memory_entries WHERE id = ?", (entry_id,))
        return cursor.rowcount > 0


# ── Phase 1: Session Management ──────────────────────────────────────────

def session_create(session_id: str, name: str = None, db_path: str = None) -> dict:
    """Create a new session."""
    with get_db(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT OR IGNORE INTO sessions (id, name) VALUES (?, ?)",
            (session_id, name or f"Session {session_id[:8]}")
        )
        return {"id": session_id, "name": name}


def session_update(session_id: str, endpoints_used: list = None,
                   task_count_delta: int = 0, duration_ms: int = 0,
                   db_path: str = None) -> dict:
    """Update session stats after a task completes."""
    with get_db(db_path) as conn:
        cursor = conn.cursor()
        if endpoints_used:
            cursor.execute(
                "UPDATE sessions SET last_active = julianday('now'), "
                "task_count = task_count + ?, total_duration_ms = total_duration_ms + ?, "
                "endpoints_used = ? WHERE id = ?",
                (task_count_delta, duration_ms, ",".join(endpoints_used), session_id)
            )
        else:
            cursor.execute(
                "UPDATE sessions SET last_active = julianday('now'), "
                "task_count = task_count + ?, total_duration_ms = total_duration_ms + ? "
                "WHERE id = ?",
                (task_count_delta, duration_ms, session_id)
            )
        return {"id": session_id}


def session_list(limit: int = 20, db_path: str = None) -> list:
    """List recent sessions."""
    with get_db(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, name, created_at, last_active, task_count,
                   total_duration_ms, endpoints_used, status
            FROM sessions
            ORDER BY last_active DESC, created_at DESC
            LIMIT ?
        """, (limit,))
        return [dict(row) for row in cursor.fetchall()]


def session_get(session_id: str, db_path: str = None) -> dict:
    """Get session detail."""
    with get_db(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, name, created_at, last_active, task_count,
                   total_duration_ms, endpoints_used, status
            FROM sessions WHERE id = ?
        """, (session_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


# ── Phase 1: Analytics Helpers ───────────────────────────────────────────

def record_task_metric(endpoint: str, method: str, status: str,
                      duration_ms: int = None, error_type: str = None,
                      session_id: str = None, db_path: str = None):
    """Record a task execution metric."""
    with get_db(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO task_metrics (endpoint, method, status, duration_ms, error_type, session_id)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (endpoint, method, status, duration_ms, error_type, session_id))


def record_tool_usage(tool_name: str, success: bool, duration_ms: int = 0,
                      db_path: str = None):
    """Record tool usage, updating aggregate stats."""
    with get_db(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT call_count, total_duration_ms FROM tool_usage WHERE tool_name = ?",
 (tool_name,))
        row = cursor.fetchone()
        if row:
            new_count = row[0] + 1
            new_total = row[1] + (duration_ms or 0)
            new_avg = new_total / new_count
            success_col = "success_count" if success else "failure_count"
            cursor.execute(f"""
                UPDATE tool_usage SET call_count = ?, {success_col} = {success_col} + 1,
                total_duration_ms = ?, avg_duration_ms = ?, last_used = julianday('now')
                WHERE tool_name = ?
            """, (new_count, new_total, new_avg, tool_name))
        else:
            cursor.execute("""
                INSERT INTO tool_usage (tool_name, call_count, success_count, failure_count,
                                        total_duration_ms, avg_duration_ms, last_used)
                VALUES (?, 1, ?,0, ?, ?, julianday('now'))
            """, (tool_name, 1 if success else 0, duration_ms or 0, duration_ms or 0))


def get_analytics_summary(days: int = 7, db_path: str = None) -> dict:
    """Return analytics summary for the last N days."""
    with get_db(db_path) as conn:
        cursor = conn.cursor()

        # Task metrics by endpoint
        cursor.execute("""
            SELECT endpoint, status, COUNT(*) as count, AVG(duration_ms) as avg_ms
            FROM task_metrics
            WHERE timestamp > datetime('now', '-' || ? || ' days')
            GROUP BY endpoint, status""", (days,))
        task_metrics = [dict(row) for row in cursor.fetchall()]

        # Error rate
        cursor.execute("""
            SELECT COUNT(*) as total,
                   SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) as errors
            FROM task_metrics
            WHERE timestamp > datetime('now', '-' || ? || ' days')""", (days,))
        row = cursor.fetchone()
        error_rate = (row["errors"] / row["total"] * 100) if row["total"] > 0 else 0

        # Top endpoints
        cursor.execute("""
            SELECT endpoint, COUNT(*) as calls
            FROM task_metrics
            WHERE timestamp > datetime('now', '-' || ? || ' days')
            GROUP BY endpoint
            ORDER BY calls DESC
            LIMIT 10""", (days,))
        top_endpoints = [dict(row) for row in cursor.fetchall()]

        # Uptime
        cursor.execute("SELECT MIN(timestamp) FROM task_metrics")
        row = cursor.fetchone()
        uptime_s = int((sqlite3.Connection(db_path or DB_PATH)
                        .execute("SELECT julianday('now')").fetchone()[0]
                        - (row[0] or 0)) * 86400) if row[0] else 0

        return {
            "task_metrics": task_metrics,
            "error_rate_pct": round(error_rate, 2),
            "top_endpoints": top_endpoints,
            "uptime_s": uptime_s,
            "days": days,
        }


def _schema_page_changes(cursor: sqlite3.Cursor) -> None:
    """Content change tracking for watched URLs (see backend.modules.changes).

    One row per watched URL holding the latest snapshot, plus an append-only
    log of changes. Keeping the text in the snapshot row is what makes a diff
    possible on the next check; the log stores only hashes and line counts, so
    it stays small even for a frequently changing page.
    """
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS page_snapshots (
            url TEXT PRIMARY KEY,
            content_sha256 TEXT NOT NULL,
            text TEXT,
            bytes INTEGER DEFAULT 0,
            first_seen REAL,
            last_checked REAL,
            last_changed REAL,
            check_count INTEGER DEFAULT 0,
            change_count INTEGER DEFAULT 0
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS page_changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT NOT NULL,
            changed_at REAL,
            hash_before TEXT,
            hash_after TEXT,
            added_lines INTEGER DEFAULT 0,
            removed_lines INTEGER DEFAULT 0
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_page_changes_url "
        "ON page_changes(url, changed_at DESC)"
    )


def _schema_crawl_jobs(cursor: sqlite3.Cursor) -> None:
    """Durable crawl/batch job records (see backend.modules.crawl_jobs).

    Job metadata is small and written on every state change, so status survives
    a restart. Results are written once at the end and the stored text is capped:
    a 500-page crawl of long articles would otherwise put tens of megabytes into
    the database for data the caller has already retrieved.
    """
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS crawl_jobs (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            target TEXT,
            status TEXT NOT NULL,
            total INTEGER DEFAULT 0,
            completed INTEGER DEFAULT 0,
            error TEXT,
            meta TEXT,
            results TEXT,
            created_at REAL,
            started_at REAL,
            completed_at REAL,
            expires_at REAL
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_crawl_jobs_status ON crawl_jobs(status)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_crawl_jobs_created ON crawl_jobs(created_at DESC)"
    )
