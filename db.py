import aiosqlite
import logging
from datetime import datetime, timedelta
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "data" / "sessions.db"
logger = logging.getLogger("tg2cli.db")


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA journal_mode=WAL")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                telegram_user_id TEXT PRIMARY KEY,
                claude_session_id TEXT NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS log (
                id          INTEGER PRIMARY KEY,
                ts          DATETIME DEFAULT CURRENT_TIMESTAMP,
                user_id     TEXT,
                direction   TEXT,
                kind        TEXT,
                content     TEXT,
                session_id  TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                telegram_user_id TEXT PRIMARY KEY,
                first_name       TEXT,
                last_name        TEXT,
                username         TEXT,
                is_approved      INTEGER NOT NULL DEFAULT 0,
                last_seen        DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.commit()
    await _prune_logs()


async def _prune_logs():
    cutoff = (datetime.utcnow() - timedelta(days=120)).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("DELETE FROM log WHERE ts < ?", (cutoff,))
        await db.commit()
        if cursor.rowcount:
            logger.info(f"Pruned {cursor.rowcount} log entries older than 120 days")


async def get_session(user_id: str) -> str | None:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT claude_session_id FROM sessions WHERE telegram_user_id = ?",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else None


async def set_session(user_id: str, session_id: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """INSERT INTO sessions (telegram_user_id, claude_session_id, updated_at)
               VALUES (?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(telegram_user_id) DO UPDATE SET
                 claude_session_id = excluded.claude_session_id,
                 updated_at = excluded.updated_at""",
            (user_id, session_id),
        )
        await db.commit()


async def clear_session(user_id: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "DELETE FROM sessions WHERE telegram_user_id = ?", (user_id,)
        )
        await db.commit()


async def add_log(
    user_id: str,
    direction: str,
    kind: str,
    content: str,
    session_id: str | None = None,
):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO log (user_id, direction, kind, content, session_id) VALUES (?, ?, ?, ?, ?)",
            (user_id, direction, kind, content[:8000], session_id),
        )
        await db.commit()


async def upsert_user(
    user_id: str,
    first_name: str,
    last_name: str | None,
    username: str | None,
    is_approved: bool,
):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """INSERT INTO users (telegram_user_id, first_name, last_name, username, is_approved, last_seen)
               VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(telegram_user_id) DO UPDATE SET
                 first_name  = excluded.first_name,
                 last_name   = excluded.last_name,
                 username    = excluded.username,
                 is_approved = excluded.is_approved,
                 last_seen   = excluded.last_seen""",
            (user_id, first_name, last_name, username, 1 if is_approved else 0),
        )
        await db.commit()


async def get_history(user_id: str, n: int = 20) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """SELECT ts, direction, kind, content, session_id
               FROM log WHERE user_id = ?
               ORDER BY ts DESC LIMIT ?""",
            (user_id, n),
        ) as cursor:
            rows = await cursor.fetchall()
            return [dict(row) for row in reversed(rows)]
