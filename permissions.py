"""
Localhost HTTP permission server.

Claude's PreToolUse hook POSTs here before executing any Bash command.
The server sends a Telegram approval message, blocks until the user taps
Approve or Deny, then returns the result to the hook.
"""
import asyncio
import json
import logging
import secrets
import uuid
from typing import Awaitable, Callable

from aiohttp import web

logger = logging.getLogger("tg2cli.permissions")

# Pending approvals: approval_id -> Future[bool]
pending: dict[str, asyncio.Future] = {}

_token: str = ""
_send_approval_fn: Callable[..., Awaitable] = None


def init(token: str, send_approval_fn: Callable[..., Awaitable]):
    global _token, _send_approval_fn
    _token = token
    _send_approval_fn = send_approval_fn


async def handle_ask(request: web.Request) -> web.Response:
    # 1. Validate shared secret
    provided = request.headers.get("X-Permission-Token", "")
    if not secrets.compare_digest(provided.encode(), _token.encode()):
        logger.warning("Permission request rejected: invalid token")
        return web.Response(status=403, text="Forbidden")

    # 2. Validate content type
    if request.content_type != "application/json":
        logger.warning("Permission request rejected: wrong content-type")
        return web.Response(status=400, text="Bad Request")

    # 3. Parse and validate payload
    try:
        data = await request.json()
        tool_name = str(data["tool_name"])
        tool_input = data["tool_input"]
        user_id = str(data["user_id"])
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        logger.warning(f"Permission request rejected: invalid payload ({e})")
        return web.Response(status=400, text="Bad Request")

    # 4. Create one-time approval future
    approval_id = str(uuid.uuid4())
    loop = asyncio.get_event_loop()
    future: asyncio.Future = loop.create_future()
    pending[approval_id] = future

    logger.info(f"Permission request user={user_id} tool={tool_name} id={approval_id}")

    # 5. Send Telegram approval message
    try:
        await _send_approval_fn(user_id, approval_id, tool_name, tool_input)
    except Exception as e:
        logger.error(f"Failed to send Telegram approval message: {e}")
        pending.pop(approval_id, None)
        return web.Response(status=500, text="Internal Server Error")

    # 6. Wait for user response (60s timeout → auto-deny)
    try:
        approved = await asyncio.wait_for(asyncio.shield(future), timeout=60)
    except asyncio.TimeoutError:
        pending.pop(approval_id, None)
        logger.info(f"Approval {approval_id} timed out — denied")
        approved = False

    logger.info(f"Approval {approval_id}: {'approved' if approved else 'denied'}")
    return web.json_response({"approved": approved})


async def resolve(approval_id: str, approved: bool):
    """Called by the Telegram callback handler when a button is tapped."""
    future = pending.pop(approval_id, None)
    if future and not future.done():
        future.set_result(approved)


async def start_server(port: int) -> web.AppRunner:
    app = web.Application()
    app.router.add_post("/ask", handle_ask)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", port)
    await site.start()
    logger.info(f"Permission server listening on 127.0.0.1:{port}")
    return runner
