from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

import db
import logfile

router = APIRouter()


@router.get("/stats")
async def stats():
    data = await db.get_stats()
    data["error_count"] = logfile.count_errors()
    return data


@router.get("/sessions")
async def sessions():
    return await db.get_sessions()


@router.get("/messages")
async def messages(
    session_id: str,
    limit: int = Query(default=100, le=500),
    before_id: int | None = None,
):
    return await db.get_messages(session_id, limit=limit, before_id=before_id)


@router.get("/search")
async def search(
    q: str,
    limit: int = Query(default=50, le=200),
    offset: int = 0,
):
    if not q.strip():
        return []
    return await db.search_messages(q.strip(), limit=limit, offset=offset)


@router.get("/users")
async def users(user_id: str | None = None):
    if user_id:
        result = await db.get_user(user_id)
        return result or {}
    return await db.get_all_users()


@router.get("/rejected")
async def rejected(user_id: str | None = None):
    if user_id:
        return await db.get_rejected_by_user(user_id)
    return await db.get_rejected_summary()
