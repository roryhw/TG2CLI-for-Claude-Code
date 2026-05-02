import asyncio
import json

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

import db
import logfile

router = APIRouter()

POLL_INTERVAL = 2.0    # seconds between DB + log checks
HEARTBEAT_INTERVAL = 30  # seconds between heartbeat events


async def _event_generator():
    max_id = await db.get_max_log_id()
    last_heartbeat = asyncio.get_event_loop().time()

    while True:
        await asyncio.sleep(POLL_INTERVAL)

        # New DB log entries
        new_rows = await db.get_log_entries_after(max_id)
        for row in new_rows:
            data = json.dumps(row)
            yield f"event: log_entry\ndata: {data}\n\n"
        if new_rows:
            max_id = new_rows[-1]["id"]

        # New tg2cli.log lines
        new_log = logfile.tail_new_entries()
        for entry in new_log:
            data = json.dumps(entry.to_dict())
            yield f"event: app_log\ndata: {data}\n\n"

        # Heartbeat
        now = asyncio.get_event_loop().time()
        if now - last_heartbeat >= HEARTBEAT_INTERVAL:
            yield "event: heartbeat\ndata: {}\n\n"
            last_heartbeat = now


@router.get("/stream")
async def stream():
    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
