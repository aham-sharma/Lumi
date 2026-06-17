"""
jarvis/core/db.py - SQLite database migrations for Jarvis.

Production features:
  - Schema versioning
  - Migration tracking
  - Backup before migration
  - Rollback support

Usage:
  db = Database()
  db.migrate()  # Run pending migrations
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger("jarvis.db")

_DB_VERSION_KEY = "_schema_version"
_MIGRATIONS_LOCK = threading.Lock()


class Migration:
    """Represents a single database migration."""

    def __init__(self, version: int, description: str, up_sql: str, down_sql: str = ""):
        self.version = version
        self.description = description
        self.up_sql = up_sql
        self.down_sql = down_sql

    def up(self, conn: sqlite3.Connection):
        """Apply migration."""
        logger.info(f"Applying migration v{self.version}: {self.description}")
        conn.executescript(self.up_sql)
        conn.execute("INSERT OR REPLACE INTO _migrations (version, description, applied_at) VALUES (?, ?, ?)",
                     (self.version, self.description, datetime.now().isoformat()))

    def down(self, conn: sqlite3.Connection):
        """Revert migration."""
        if not self.down_sql:
            logger.warning(f"Migration v{self.version} has no down SQL")
            return
        logger.info(f"Reverting migration v{self.version}: {self.description}")
        conn.executescript(self.down_sql)


# Registry of all migrations
MIGRATIONS: list[Migration] = []


def register_migration(version: int, description: str, up_sql: str, down_sql: str = ""):
    """Register a migration."""
    MIGRATIONS.append(Migration(version, description, up_sql, down_sql))


# Register migrations here
# Version 1: Initial schema
register_migration(
    version=1,
    description="Initial memory schema",
    up_sql="""
        CREATE TABLE IF NOT EXISTS facts (
            key TEXT PRIMARY KEY,
            value TEXT,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS contacts (
            name TEXT PRIMARY KEY,
            phone TEXT NOT NULL,
            label TEXT,
            created_at TEXT
        );
    """,
)

# Version 2: Add conversation history
register_migration(
    version=2,
    description="Add conversation history",
    up_sql="""
        CREATE TABLE IF NOT EXISTS conversation_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            role TEXT NOT NULL,
            content TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_history_created ON conversation_history(created_at);
    """,
)

# Version 3: Add reminders table
register_migration(
    version=3,
    description="Add reminders table",
    up_sql="""
        CREATE TABLE IF NOT EXISTS reminders (
            id TEXT PRIMARY KEY,
            text TEXT NOT NULL,
            remind_at TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            completed INTEGER DEFAULT 0,
            repeat TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_reminders_remind_at ON reminders(remind_at);
    """,
)

# Version 4: Add autoreply rules
register_migration(
    version=4,
    description="Add autoreply rules table",
    up_sql="""
        CREATE TABLE IF NOT EXISTS autoreply_rules (
            id TEXT PRIMARY KEY,
            rule_name TEXT NOT NULL,
            keyword TEXT NOT NULL,
            reply_message TEXT NOT NULL,
            enabled INTEGER DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
    """,
)


class Database:
    """SQLite database with migrations support."""

    def __init__(self, db_path: str | None = None):
        if db_path is None:
            db_path = str(Path.home() / ".jarvis" / "jarvis.db")

        self.db_path = Path(db_path)
        self._conn: sqlite3.Connection | None = None
        self._local = threading.local()

    def _get_connection(self) -> sqlite3.Connection:
        """Get thread-local connection."""
        if not hasattr(self._local, "conn") or self._local.conn is None:
            self._local.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            self._local.conn.row_factory = sqlite3.Row
        return self._local.conn

    @property
    def conn(self) -> sqlite3.Connection:
        """Get database connection."""
        return self._get_connection()

    def close(self):
        """Close thread-local connection."""
        if hasattr(self._local, "conn") and self._local.conn:
            self._local.conn.close()
            self._local.conn = None

    def init(self):
        """Initialize database and run migrations."""
        # Ensure directory exists
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        # Create migrations tracking table
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS _migrations (
                version INTEGER PRIMARY KEY,
                description TEXT,
                applied_at TEXT
            )
        """)

        # Create settings table
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS _settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)

        self.conn.commit()
        self.migrate()

    def migrate(self):
        """Run pending migrations."""
        with _MIGRATIONS_LOCK:
            # Get current version
            cursor = self.conn.execute(
                f"SELECT version FROM _migrations ORDER BY version DESC LIMIT 1"
            )
            row = cursor.fetchone()
            current_version = row["version"] if row else 0

            # Sort migrations by version
            sorted_migrations = sorted(MIGRATIONS, key=lambda m: m.version)

            # Apply pending migrations
            for migration in sorted_migrations:
                if migration.version > current_version:
                    self._backup_before_migration()
                    try:
                        migration.up(self.conn)
                        self.conn.commit()
                        logger.info(f"Migration v{migration.version} applied successfully")
                    except Exception as e:
                        logger.error(f"Migration v{migration.version} failed: {e}")
                        raise

    def _backup_before_migration(self):
        """Create backup before migration."""
        if self.db_path.exists():
            backup_path = self.db_path.with_suffix(".db.bak")
            shutil.copy2(str(self.db_path), str(backup_path))
            logger.debug(f"Database backed up to {backup_path}")

    def get_setting(self, key: str, default: str = "") -> str:
        """Get a setting value."""
        row = self.conn.execute(
            "SELECT value FROM _settings WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str):
        """Set a setting value."""
        self.conn.execute(
            "INSERT OR REPLACE INTO _settings (key, value) VALUES (?, ?)",
            (key, value)
        )
        self.conn.commit()

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        """Execute a SQL statement."""
        return self.conn.execute(sql, params)

    def executemany(self, sql: str, params: list):
        """Execute a SQL statement with multiple parameter sets."""
        return self.conn.executemany(sql, params)

    def commit(self):
        """Commit transaction."""
        self.conn.commit()

    def vacuum(self):
        """Vacuum database to reclaim space."""
        logger.info("Vacuuming database...")
        self.conn.execute("VACUUM")
        logger.info("Database vacuum complete")


# Singleton instance
_db_instance: Database | None = None


def get_db() -> Database:
    """Get the database singleton."""
    global _db_instance
    if _db_instance is None:
        _db_instance = Database()
        _db_instance.init()
    return _db_instance


def close_db():
    """Close the database connection."""
    global _db_instance
    if _db_instance is not None:
        _db_instance.close()
        _db_instance = None
