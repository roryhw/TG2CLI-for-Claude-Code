#!/usr/bin/env python3
import asyncio
import json
import logging
import os
import secrets
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)

import db
import permissions
from logger import logger

load_dotenv()

# ── Config ────────────────────────────────────────────────────────────────────

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ALLOWED_USER_IDS: set[str] = set(filter(None, os.getenv("ALLOWED_USER_IDS", "").split(",")))
PERMISSION_PORT = int(os.getenv("PERMISSION_SERVER_PORT", "7432"))
PERMISSION_TOKEN = secrets.token_hex(32)  # in-memory only, never written to disk

CLAUDE_BIN = str(Path.home() / ".local/bin/claude")
WORKSPACE = str(Path(__file__).resolve().parent / "workspace")
CLAUDE_SETTINGS = str(Path(__file__).resolve().parent / "claude_settings.json")
TIMEOUT = 300  # seconds before killing a claude subprocess

# ── Markdown helpers ──────────────────────────────────────────────────────────

async def _send_md(chat_id: int, text: str):
    """Send a message with Markdown, falling back to plain text on any send failure."""
    try:
        return await application.bot.send_message(chat_id=chat_id, text=text, parse_mode="Markdown")
    except Exception as e:
        logger.debug(f"Markdown send failed, retrying plain: {e}")
        return await application.bot.send_message(chat_id=chat_id, text=text)


async def _edit_md(msg, text: str):
    """Edit a message with Markdown, falling back to plain text on any edit failure."""
    try:
        await msg.edit_text(text, parse_mode="Markdown")
    except Exception as e:
        if "Message is not modified" in str(e):
            return
        logger.debug(f"Markdown edit failed, retrying plain: {e}")
        try:
            await msg.edit_text(text)
        except Exception as e2:
            if "Message is not modified" not in str(e2):
                logger.debug(f"Plain edit also failed: {e2}")


# ── Per-user state ─────────────────────────────────────────────────────────────

user_queues: dict[str, asyncio.Queue] = {}
user_workers: dict[str, asyncio.Task] = {}
user_processing: set[str] = set()
active_procs: dict[str, asyncio.subprocess.Process] = {}
user_usage: dict[str, dict] = {}  # cumulative token counts per session
approval_tools: dict[str, str] = {}  # approval_id → tool_name for log enrichment
_rejected_cooldown: dict[str, float] = {}  # user_id → last alert timestamp

REJECTED_ALERT_COOLDOWN = 60  # seconds between Telegram alerts per unknown user_id

application: Application = None  # set in main()


# ── Helpers ───────────────────────────────────────────────────────────────────

def is_allowed(user_id: str) -> bool:
    return user_id in ALLOWED_USER_IDS


def make_env(user_id: str) -> dict:
    """Clean environment for claude subprocess — no inherited secrets."""
    env = {
        "HOME": str(Path.home()),
        "PATH": os.environ.get("PATH", f"/usr/local/bin:/usr/bin:/bin:{Path.home() / '.local/bin'}"),
        "LANG": "en_US.UTF-8",
        "TERM": "dumb",
        # Permission server credentials passed through to the hook
        "PERMISSION_TOKEN": PERMISSION_TOKEN,
        "PERMISSION_PORT": str(PERMISSION_PORT),
        "TG2CLI_USER_ID": user_id,
    }
    # macOS: pass through system identity vars required for Keychain access
    for key in ("USER", "LOGNAME", "SHELL", "TMPDIR", "__CF_USER_TEXT_ENCODING", "XPC_FLAGS"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def kill_proc(proc: asyncio.subprocess.Process):
    try:
        pgid = os.getpgid(proc.pid)
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass


# ── User identity helpers ─────────────────────────────────────────────────────

def _user_display(user) -> str:
    """Format a Telegram User object as a readable name string."""
    parts = [user.first_name or ""]
    if user.last_name:
        parts.append(user.last_name)
    name = " ".join(p for p in parts if p)
    if user.username:
        return f"{name} (@{user.username})" if name else f"@{user.username}"
    return name or f"id:{user.id}"


async def _record_user(user, is_approved: bool = True):
    """Upsert Telegram user metadata into the users table."""
    await db.upsert_user(
        str(user.id),
        user.first_name or "",
        user.last_name,
        user.username,
        is_approved,
    )


# ── Rejected-user logging + alerting ─────────────────────────────────────────

async def _handle_rejected(user, kind: str, content: str = ""):
    """Log and alert approved users when an unknown ID contacts the bot.
    Always logs; Telegram alert is rate-limited to once per minute per user_id.
    Never sends any response to the unapproved sender."""
    user_id = str(user.id)
    display = _user_display(user)
    logger.warning(f"rejected message from user_id={user_id} name={display!r} kind={kind}")
    log_content = f"{kind}: {content}" if content else kind
    await db.add_log(user_id, "in", "rejected", log_content)
    await _record_user(user, is_approved=False)

    now = time.monotonic()
    if now - _rejected_cooldown.get(user_id, 0) < REJECTED_ALERT_COOLDOWN:
        return
    _rejected_cooldown[user_id] = now

    snippet = content[:200].replace("`", "'") if content else "(no content)"
    text = (
        f"⚠️ *Rejected contact attempt*\n\n"
        f"User ID: `{user_id}`\n"
        f"Name: {display}\n"
        f"Type: {kind}\n"
        f"Content: `{snippet}`"
    )
    for uid in ALLOWED_USER_IDS:
        try:
            await application.bot.send_message(
                chat_id=int(uid),
                text=text,
                parse_mode="Markdown",
            )
        except Exception as e:
            logger.error(f"Failed to send rejection alert to {uid}: {e}")


# ── Permission approval (called by permissions.py) ────────────────────────────

async def send_approval(user_id: str, approval_id: str, tool_name: str, tool_input: dict):
    approval_tools[approval_id] = tool_name
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Approve", callback_data=f"approve::{approval_id}"),
        InlineKeyboardButton("❌ Deny",    callback_data=f"deny::{approval_id}"),
    ]])
    command = tool_input.get("command", json.dumps(tool_input, indent=2))
    # Truncate very long commands so the message doesn't explode
    if len(command) > 1500:
        command = command[:1500] + "\n… (truncated)"
    text = (
        f"🔐 *Permission Request*\n\n"
        f"Tool: `{tool_name}`\n\n"
        f"```\n{command}\n```"
    )
    await application.bot.send_message(
        chat_id=int(user_id),
        text=text,
        parse_mode="Markdown",
        reply_markup=keyboard,
    )


# ── Telegram handlers ─────────────────────────────────────────────────────────

async def approval_callback(update: Update, context):
    user_id = str(update.effective_user.id)
    if not is_allowed(user_id):
        query = update.callback_query
        await _handle_rejected(update.effective_user, "callback", query.data or "")
        return

    await _record_user(update.effective_user)
    query = update.callback_query
    await query.answer()

    parts = (query.data or "").split("::")
    if len(parts) != 2 or parts[0] not in ("approve", "deny"):
        return

    action, approval_id = parts
    approved = action == "approve"
    await permissions.resolve(approval_id, approved)

    outcome = "✅ Approved" if approved else "❌ Denied"
    try:
        await query.edit_message_text(
            (query.message.text or "") + f"\n\n{outcome}",
            parse_mode="Markdown",
        )
    except Exception:
        pass

    tool_name = approval_tools.pop(approval_id, "unknown")
    kind = "approval" if approved else "denial"
    await db.add_log(user_id, "in", kind, f"tool={tool_name} id={approval_id}")


async def message_handler(update: Update, context):
    user_id = str(update.effective_user.id)
    if not is_allowed(user_id):
        await _handle_rejected(update.effective_user, "text", (update.message.text or "").strip())
        return

    await _record_user(update.effective_user)
    text = (update.message.text or "").strip()
    if not text:
        return

    # Ensure queue + worker exist for this user
    if user_id not in user_queues:
        user_queues[user_id] = asyncio.Queue()
        user_workers[user_id] = asyncio.create_task(worker(user_id))

    is_busy = user_id in user_processing or not user_queues[user_id].empty()
    await user_queues[user_id].put(text)

    if is_busy:
        await update.message.reply_text("⏳ Queued — will process after current response.")


# ── Worker: sequential per-user message processing ────────────────────────────

async def worker(user_id: str):
    while True:
        text = await user_queues[user_id].get()
        user_processing.add(user_id)
        try:
            await process_message(user_id, text)
        except Exception as e:
            logger.error(f"Unhandled error processing message for {user_id}: {e}", exc_info=True)
            try:
                await application.bot.send_message(chat_id=int(user_id), text=f"❌ Internal error: {e}")
            except Exception:
                pass
        finally:
            user_processing.discard(user_id)
            user_queues[user_id].task_done()


async def _typing_loop(chat_id: int):
    """Keep the Telegram typing indicator alive until cancelled."""
    try:
        while True:
            await application.bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
            await asyncio.sleep(4)  # indicator lasts ~5s; refresh every 4s
    except asyncio.CancelledError:
        pass


async def process_message(user_id: str, text: str):
    session_id = await db.get_session(user_id)
    chat_id = int(user_id)
    logger.info(f"inbound message from {user_id}: {text[:80]!r}")
    await db.add_log(user_id, "in", "message", text, session_id)

    cmd = [
        CLAUDE_BIN, "-p", text,
        "--output-format", "stream-json",
        "--verbose",
        "--settings", CLAUDE_SETTINGS,
        "--permission-mode", "bypassPermissions",
    ]
    if session_id:
        cmd += ["--resume", session_id]

    # Show typing indicator while Claude is working
    typing_task = asyncio.create_task(_typing_loop(chat_id))

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=WORKSPACE,
            env=make_env(user_id),
            preexec_fn=os.setsid,  # own process group so we can killpg
            limit=10 * 1024 * 1024,  # 10MB line limit — default 64KB is too small for image output
        )
    except Exception as e:
        typing_task.cancel()
        logger.error(f"Failed to spawn claude: {e}")
        await application.bot.send_message(chat_id=chat_id, text=f"❌ Failed to start Claude: {e}")
        return

    active_procs[user_id] = proc

    # ── Streaming state ──────────────────────────────────────────────────────
    buffer = ""
    last_edit_at = 0.0
    last_edit_len = 0
    new_session_id = session_id
    total_input = 0
    total_output = 0
    sent_messages: list = []  # one Telegram message per 4096-char chunk, in order
    sent_contents: list[str] = []  # last content written into each sent_messages entry

    async def flush(force: bool = False):
        nonlocal last_edit_at, last_edit_len

        if not buffer:
            return

        now = asyncio.get_event_loop().time()
        if not force and (now - last_edit_at < 0.5) and (len(buffer) - last_edit_len < 300):
            return

        chunks = [buffer[i:i + 4096] for i in range(0, len(buffer), 4096)]

        for i, chunk in enumerate(chunks):
            if i < len(sent_messages):
                # Existing bubble for this chunk — edit only if its content changed
                if sent_contents[i] != chunk:
                    await _edit_md(sent_messages[i], chunk)
                    sent_contents[i] = chunk
            else:
                # New chunk — send a new bubble
                if not sent_messages:
                    # First content — stop typing indicator
                    typing_task.cancel()
                msg = await _send_md(chat_id, chunk)
                sent_messages.append(msg)
                sent_contents.append(chunk)

        last_edit_at = asyncio.get_event_loop().time()
        last_edit_len = len(buffer)

    # ── Read stream-json output ──────────────────────────────────────────────
    try:
        async with asyncio.timeout(TIMEOUT):
            async for raw in proc.stdout:
                line = raw.decode(errors="replace").strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue

                etype = event.get("type")

                if etype == "system":
                    sid = event.get("session_id") or event.get("sessionId")
                    if sid:
                        new_session_id = sid

                elif etype == "assistant":
                    for block in event.get("message", {}).get("content", []):
                        if block.get("type") == "text":
                            buffer += block["text"]
                    usage = event.get("message", {}).get("usage", {})
                    total_input += usage.get("input_tokens", 0)
                    total_output += usage.get("output_tokens", 0)
                    await flush()

                elif etype == "result":
                    sid = event.get("session_id") or event.get("sessionId")
                    if sid:
                        new_session_id = sid
                    usage = event.get("usage", {})
                    if usage:
                        total_input = usage.get("input_tokens", total_input)
                        total_output = usage.get("output_tokens", total_output)

    except asyncio.TimeoutError:
        buffer += "\n\n⏱ *Timed out after 5 minutes.*"
        kill_proc(proc)
        logger.warning(f"Claude timed out for user {user_id}")

    finally:
        typing_task.cancel()
        active_procs.pop(user_id, None)
        stderr_out = (await proc.stderr.read()).decode(errors="replace").strip()
        if stderr_out:
            logger.warning(f"Claude stderr for {user_id}: {stderr_out[:500]}")

    # Final flush
    await flush(force=True)
    logger.info(f"Claude buffer len={len(buffer)} for {user_id}")
    if not buffer.strip():
        await application.bot.send_message(chat_id=chat_id, text="*(no response)*")

    # Persist session ID if it changed
    if new_session_id and new_session_id != session_id:
        await db.set_session(user_id, new_session_id)

    # Accumulate token usage for /status
    if user_id not in user_usage:
        user_usage[user_id] = {"input_tokens": 0, "output_tokens": 0}
    user_usage[user_id]["input_tokens"] += total_input
    user_usage[user_id]["output_tokens"] += total_output

    await db.add_log(user_id, "out", "message", buffer[:8000], new_session_id)


# ── Commands ──────────────────────────────────────────────────────────────────

async def cmd_new(update: Update, context):
    user_id = str(update.effective_user.id)
    if not is_allowed(user_id):
        await _handle_rejected(update.effective_user, "cmd", "/new")
        return
    await _record_user(update.effective_user)
    await db.clear_session(user_id)
    user_usage.pop(user_id, None)
    await update.message.reply_text("🆕 New session started. Previous context cleared.")
    await db.add_log(user_id, "in", "system", "/new")


async def cmd_cancel(update: Update, context):
    user_id = str(update.effective_user.id)
    if not is_allowed(user_id):
        await _handle_rejected(update.effective_user, "cmd", "/cancel")
        return
    await _record_user(update.effective_user)
    proc = active_procs.get(user_id)
    if proc:
        kill_proc(proc)
        active_procs.pop(user_id, None)
        await update.message.reply_text("🛑 Cancelled.")
    else:
        await update.message.reply_text("Nothing is running.")
    await db.add_log(user_id, "in", "system", "/cancel")


async def cmd_status(update: Update, context):
    user_id = str(update.effective_user.id)
    if not is_allowed(user_id):
        await _handle_rejected(update.effective_user, "cmd", "/status")
        return
    await _record_user(update.effective_user)
    session_id = await db.get_session(user_id)
    usage = user_usage.get(user_id, {})
    inp = usage.get("input_tokens", 0)
    out = usage.get("output_tokens", 0)
    total = inp + out
    pct = round(total / 200_000 * 100, 1)
    running = "⚙️ Running" if user_id in user_processing else "💤 Idle"
    text = (
        f"📊 *Session Status*\n\n"
        f"State: {running}\n"
        f"Session ID: `{session_id or 'none'}`\n"
        f"Input tokens:  {inp:,}\n"
        f"Output tokens: {out:,}\n"
        f"Context used:  ~{total:,} / 200,000 ({pct}%)"
    )
    await update.message.reply_text(text, parse_mode="Markdown")


async def cmd_history(update: Update, context):
    user_id = str(update.effective_user.id)
    if not is_allowed(user_id):
        await _handle_rejected(update.effective_user, "cmd", "/history")
        return
    await _record_user(update.effective_user)
    n = 20
    if context.args:
        try:
            n = max(1, min(int(context.args[0]), 100))
        except ValueError:
            pass
    entries = await db.get_history(user_id, n)
    if not entries:
        await update.message.reply_text("No history found.")
        return
    lines = []
    for e in entries:
        arrow = "→" if e["direction"] == "in" else "←"
        ts = (e["ts"] or "")[:16]
        kind = e["kind"]
        snippet = (e["content"] or "").replace("\n", " ")[:120]
        lines.append(f"`{ts}` {arrow} [{kind}] {snippet}")
    text = "\n".join(lines)
    if len(text) > 4096:
        text = text[:4090] + "…"
    await update.message.reply_text(text, parse_mode="Markdown")


async def cmd_help(update: Update, context):
    user_id = str(update.effective_user.id)
    if not is_allowed(user_id):
        await _handle_rejected(update.effective_user, "cmd", "/help")
        return
    await _record_user(update.effective_user)
    text = (
        "*TG2CLI — Commands*\n\n"
        "Just send any message to talk to Claude.\n\n"
        "/new — Start a fresh session, clear context\n"
        "/cancel — Stop the current running task\n"
        "/status — Session ID, token usage, context %\n"
        "/history `[n]` — Last n log entries (default 20)\n"
        "/restart — Restart the bot process\n"
        "/help — Show this message\n\n"
        "_Shell commands Claude proposes will always require your approval before running._"
    )
    await update.message.reply_text(text, parse_mode="Markdown")


async def photo_handler(update: Update, context):
    user_id = str(update.effective_user.id)
    if not is_allowed(user_id):
        caption = (update.message.caption or "").strip()
        await _handle_rejected(update.effective_user, "photo", f"caption={caption}" if caption else "")
        return

    await _record_user(update.effective_user)
    photo = update.message.photo[-1]  # highest resolution
    caption = (update.message.caption or "").strip()

    now = datetime.now()
    upload_dir = Path(WORKSPACE) / "uploads" / now.strftime("%Y-%m-%d")
    upload_dir.mkdir(parents=True, exist_ok=True)
    filename = f"image_{now.strftime('%H%M%S')}.jpg"
    filepath = upload_dir / filename
    rel_path = f"workspace/uploads/{now.strftime('%Y-%m-%d')}/{filename}"

    try:
        tg_file = await context.bot.get_file(photo.file_id)
        await tg_file.download_to_drive(str(filepath))
    except Exception as e:
        logger.error(f"Failed to download photo: {e}")
        await update.message.reply_text(f"Failed to download image: {e}")
        return

    prompt = f"I have saved an image to {rel_path} — please read and analyse it."
    if caption:
        prompt += f"\n\n{caption}"

    if user_id not in user_queues:
        user_queues[user_id] = asyncio.Queue()
        user_workers[user_id] = asyncio.create_task(worker(user_id))

    is_busy = user_id in user_processing or not user_queues[user_id].empty()
    await user_queues[user_id].put(prompt)

    if is_busy:
        await update.message.reply_text("⏳ Queued — will process after current response.")


async def document_handler(update: Update, context):
    user_id = str(update.effective_user.id)
    if not is_allowed(user_id):
        doc = update.message.document
        caption = (update.message.caption or "").strip()
        name = doc.file_name or ""
        await _handle_rejected(update.effective_user, "document", f"{name} caption={caption}" if caption else name)
        return

    await _record_user(update.effective_user)
    doc = update.message.document
    caption = (update.message.caption or "").strip()

    now = datetime.now()
    upload_dir = Path(WORKSPACE) / "uploads" / now.strftime("%Y-%m-%d")
    upload_dir.mkdir(parents=True, exist_ok=True)
    original = doc.file_name or ""
    safe_name = "".join(c for c in original if c.isalnum() or c in "._-") or \
                f"file_{now.strftime('%H%M%S')}"
    filepath = upload_dir / safe_name
    rel_path = f"workspace/uploads/{now.strftime('%Y-%m-%d')}/{safe_name}"

    try:
        tg_file = await context.bot.get_file(doc.file_id)
        await tg_file.download_to_drive(str(filepath))
    except Exception as e:
        logger.error(f"Failed to download document: {e}")
        await update.message.reply_text(f"Failed to download file: {e}")
        return

    prompt = f"I have saved a file to {rel_path} — please read it."
    if caption:
        prompt += f"\n\n{caption}"

    if user_id not in user_queues:
        user_queues[user_id] = asyncio.Queue()
        user_workers[user_id] = asyncio.create_task(worker(user_id))

    is_busy = user_id in user_processing or not user_queues[user_id].empty()
    await user_queues[user_id].put(prompt)

    if is_busy:
        await update.message.reply_text("⏳ Queued — will process after current response.")


async def non_text_handler(update: Update, context):
    user_id = str(update.effective_user.id)
    if not is_allowed(user_id):
        await _handle_rejected(update.effective_user, "media", "unsupported media type")
        return
    await _record_user(update.effective_user)
    await update.message.reply_text("I can only process text, images, and documents — audio, video, and other media aren't supported.")


async def cmd_restart(update: Update, context):
    user_id = str(update.effective_user.id)
    if not is_allowed(user_id):
        await _handle_rejected(update.effective_user, "cmd", "/restart")
        return
    await _record_user(update.effective_user)
    # Kill any active subprocess first
    proc = active_procs.pop(user_id, None)
    if proc:
        kill_proc(proc)
    await update.message.reply_text("🔄 Restarting…")
    await db.add_log(user_id, "in", "system", "/restart")
    await asyncio.sleep(0.5)
    # Re-exec this process — systemd will see it restart cleanly
    os.execv(sys.executable, [sys.executable] + sys.argv)


# ── Main ──────────────────────────────────────────────────────────────────────

async def main():
    global application

    if not BOT_TOKEN:
        logger.error("BOT_TOKEN not set")
        sys.exit(1)
    if not ALLOWED_USER_IDS:
        logger.error("ALLOWED_USER_IDS not set")
        sys.exit(1)

    Path(__file__).parent.joinpath("data").mkdir(exist_ok=True)
    Path(WORKSPACE).mkdir(exist_ok=True)

    await db.init_db()

    permissions.init(PERMISSION_TOKEN, send_approval)
    perm_runner = await permissions.start_server(PERMISSION_PORT)

    application = Application.builder().token(BOT_TOKEN).build()
    application.add_handler(CommandHandler("new",     cmd_new))
    application.add_handler(CommandHandler("cancel",  cmd_cancel))
    application.add_handler(CommandHandler("status",  cmd_status))
    application.add_handler(CommandHandler("history", cmd_history))
    application.add_handler(CommandHandler("restart", cmd_restart))
    application.add_handler(CommandHandler("help",    cmd_help))
    application.add_handler(CallbackQueryHandler(approval_callback))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, message_handler))
    application.add_handler(MessageHandler(filters.PHOTO, photo_handler))
    application.add_handler(MessageHandler(filters.Document.ALL, document_handler))
    application.add_handler(MessageHandler(~filters.TEXT & ~filters.COMMAND & ~filters.PHOTO & ~filters.Document.ALL, non_text_handler))

    logger.info(f"TG2CLI starting — allowed users: {ALLOWED_USER_IDS}")
    await db.add_log("system", "out", "system", "Bot started")

    try:
        await application.initialize()
        await application.start()
        await application.updater.start_polling(drop_pending_updates=True)
        logger.info("Polling for updates")
        await asyncio.Event().wait()  # run forever
    finally:
        await application.updater.stop()
        await application.stop()
        await application.shutdown()
        await perm_runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
