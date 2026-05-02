"""Read-only async SQLite queries for the log explorer."""

from datetime import datetime

import aiosqlite
from config import DB_PATH

_RO_URI = f"file:{DB_PATH}?mode=ro"


def _conn():
    """Return an aiosqlite context manager for a read-only connection."""
    return aiosqlite.connect(_RO_URI, uri=True)


async def get_stats() -> dict:
    async with _conn() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT COUNT(DISTINCT session_id) FROM log WHERE session_id IS NOT NULL"
        ) as cur:
            total_sessions = (await cur.fetchone())[0]

        async with db.execute(
            "SELECT COUNT(*) FROM log WHERE kind = 'message' AND direction = 'in'"
            " AND date(ts) = date('now')"
        ) as cur:
            messages_today = (await cur.fetchone())[0]

        async with db.execute(
            "SELECT MAX(ts) FROM log WHERE kind = 'message'"
        ) as cur:
            last_active = (await cur.fetchone())[0]

        async with db.execute(
            "SELECT COUNT(*) FROM log WHERE kind = 'rejected'"
        ) as cur:
            rejected_count = (await cur.fetchone())[0]

    return {
        "total_sessions": total_sessions,
        "messages_today": messages_today,
        "last_active": last_active,
        "rejected_count": rejected_count,
    }


async def get_sessions() -> list[dict]:
    async with _conn() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT
                COALESCE(session_id, '_system') AS session_id,
                MIN(ts)  AS started,
                MAX(ts)  AS last_ts,
                SUM(CASE WHEN kind = 'message' AND direction = 'in'  THEN 1 ELSE 0 END) AS msg_in,
                SUM(CASE WHEN kind = 'message' AND direction = 'out' THEN 1 ELSE 0 END) AS msg_out,
                SUM(CASE WHEN kind IN ('approval','denial')           THEN 1 ELSE 0 END) AS approval_count
            FROM log
            WHERE kind != 'rejected'
            GROUP BY COALESCE(session_id, '_system')
            ORDER BY last_ts DESC
        """) as cur:
            rows = [dict(r) for r in await cur.fetchall()]

        # Fetch title (first inbound message) per session
        titles: dict[str, str] = {}
        for row in rows:
            sid = row["session_id"]
            if sid == "_system":
                titles[sid] = "System events"
                continue
            # Prefer the first inbound message; fall back to first outbound
            async with db.execute(
                """SELECT content FROM log
                   WHERE session_id = ? AND kind = 'message'
                   ORDER BY direction ASC, ts ASC LIMIT 1""",
                (sid,),
            ) as cur2:
                r2 = await cur2.fetchone()
                titles[sid] = (r2[0] or "")[:80] if r2 else sid[:16]

        # Compute average approval response time
        avg_approval: dict[str, float | None] = {}
        for row in rows:
            sid = row["session_id"]
            if sid == "_system" or row["approval_count"] == 0:
                avg_approval[sid] = None
                continue
            async with db.execute(
                """SELECT ts, kind FROM log
                   WHERE session_id = ? AND (
                       (kind = 'message' AND direction = 'out') OR
                       kind IN ('approval', 'denial')
                   )
                   ORDER BY ts ASC""",
                (sid,),
            ) as cur3:
                events = [(r["ts"], r["kind"]) for r in await cur3.fetchall()]

            deltas = []
            for i, (ts, kind) in enumerate(events):
                if kind in ("approval", "denial") and i > 0:
                    prev_ts, prev_kind = events[i - 1]
                    if prev_kind == "message":
                        try:
                            fmt = "%Y-%m-%d %H:%M:%S"
                            t1 = datetime.strptime(prev_ts[:19], fmt)
                            t2 = datetime.strptime(ts[:19], fmt)
                            deltas.append((t2 - t1).total_seconds())
                        except Exception:
                            pass
            avg_approval[sid] = round(sum(deltas) / len(deltas), 1) if deltas else None

    return [
        {
            "session_id": row["session_id"],
            "title": titles.get(row["session_id"], row["session_id"][:16]),
            "started": row["started"],
            "last_ts": row["last_ts"],
            "message_count": row["msg_in"] + row["msg_out"],
            "approval_count": row["approval_count"],
            "avg_approval_seconds": avg_approval.get(row["session_id"]),
        }
        for row in rows
    ]


async def get_messages(
    session_id: str,
    limit: int = 100,
    before_id: int | None = None,
) -> list[dict]:
    async with _conn() as db:
        db.row_factory = aiosqlite.Row
        if session_id == "_system":
            where = "session_id IS NULL AND kind != 'rejected'"
            params: list = []
        else:
            where = "session_id = ?"
            params = [session_id]

        if before_id is not None:
            where += " AND id < ?"
            params.append(before_id)

        async with db.execute(
            f"SELECT id, ts, user_id, direction, kind, content, session_id"
            f" FROM log WHERE {where} ORDER BY ts DESC LIMIT ?",
            params + [limit],
        ) as cur:
            rows = [dict(r) for r in await cur.fetchall()]

    rows.reverse()
    return rows


async def search_messages(q: str, limit: int = 50, offset: int = 0) -> list[dict]:
    async with _conn() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """SELECT l.id, l.ts, l.direction, l.kind, l.content,
                      COALESCE(l.session_id, '_system') AS session_id
               FROM log l
               WHERE l.content LIKE ? AND l.kind = 'message'
               ORDER BY l.ts DESC
               LIMIT ? OFFSET ?""",
            (f"%{q}%", limit, offset),
        ) as cur:
            rows = [dict(r) for r in await cur.fetchall()]

        titles: dict[str, str] = {}
        for row in rows:
            sid = row["session_id"]
            if sid not in titles:
                if sid == "_system":
                    titles[sid] = "System events"
                else:
                    async with db.execute(
                        """SELECT content FROM log
                           WHERE session_id = ? AND kind = 'message'
                           ORDER BY direction ASC, ts ASC LIMIT 1""",
                        (sid,),
                    ) as cur2:
                        r2 = await cur2.fetchone()
                        titles[sid] = (r2[0] or "")[:80] if r2 else sid[:16]
            row["session_title"] = titles[sid]

    return rows


async def get_max_log_id() -> int:
    async with _conn() as db:
        async with db.execute("SELECT COALESCE(MAX(id), 0) FROM log") as cur:
            return (await cur.fetchone())[0]


async def get_log_entries_after(after_id: int) -> list[dict]:
    async with _conn() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT id, ts, user_id, direction, kind, content, session_id"
            " FROM log WHERE id > ? ORDER BY id ASC",
            (after_id,),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def get_rejected_summary() -> list[dict]:
    """Per-user summary of all rejected contact attempts, most recent first."""
    async with _conn() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT
                l.user_id,
                COUNT(*)   AS attempt_count,
                MIN(l.ts)  AS first_seen,
                MAX(l.ts)  AS last_seen,
                (SELECT content FROM log l2
                 WHERE l2.user_id = l.user_id AND l2.kind = 'rejected'
                 ORDER BY l2.ts DESC LIMIT 1) AS last_content,
                u.first_name,
                u.last_name,
                u.username
            FROM log l
            LEFT JOIN users u ON u.telegram_user_id = l.user_id
            WHERE l.kind = 'rejected'
            GROUP BY l.user_id
            ORDER BY last_seen DESC
        """) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def get_all_users() -> list[dict]:
    async with _conn() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT telegram_user_id, first_name, last_name, username, is_approved"
            " FROM users ORDER BY last_seen DESC"
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def get_user(user_id: str) -> dict | None:
    """Look up stored Telegram user metadata by ID."""
    async with _conn() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT telegram_user_id, first_name, last_name, username, is_approved, last_seen"
            " FROM users WHERE telegram_user_id = ?",
            (user_id,),
        ) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def get_rejected_by_user(user_id: str) -> list[dict]:
    """All rejected attempts for a specific user ID, newest first."""
    async with _conn() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT id, ts, content FROM log"
            " WHERE kind = 'rejected' AND user_id = ?"
            " ORDER BY ts DESC LIMIT 200",
            (user_id,),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]
