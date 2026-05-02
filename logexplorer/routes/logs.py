from fastapi import APIRouter, Query

import logfile

router = APIRouter()

LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


@router.get("/logs")
async def get_logs(
    level: str | None = None,
    limit: int = Query(default=50, le=500),
    offset: int = 0,
):
    filter_level = level.upper() if level and level.upper() in LEVELS else None
    entries = logfile.read_all(level=filter_level)
    page = entries[offset: offset + limit]
    return [e.to_dict() for e in page]
