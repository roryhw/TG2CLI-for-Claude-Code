# TG2CLI — Technical Documentation

## Architecture Overview

TG2CLI is a single-process Python application with four internal components sharing one `asyncio` event loop:

```
┌─────────────────────────────────────────────────────┐
│                   main.py (TG2CLI process)            │
│                                                      │
│  ┌─────────────┐   ┌──────────────┐                 │
│  │  Telegram   │   │  Permission  │                 │
│  │  Polling    │   │  HTTP Server │                 │
│  │  (ptb)      │   │  (aiohttp)   │                 │
│  └──────┬──────┘   └──────┬───────┘                 │
│         │                 │                          │
│  ┌──────▼─────────────────▼───────┐                 │
│  │        asyncio event loop       │                 │
│  └──────┬─────────────────┬───────┘                 │
│         │                 │                          │
│  ┌──────▼──────┐   ┌──────▼──────┐                 │
│  │   db.py     │   │  Per-user   │                 │
│  │  (aiosqlite)│   │  workers    │                 │
│  └─────────────┘   └──────┬──────┘                 │
│                            │                         │
└────────────────────────────┼─────────────────────────┘
                             │ subprocess
                    ┌────────▼────────┐
                    │   claude CLI    │
                    │  (per message)  │
                    └────────┬────────┘
                             │ PreToolUse hook
                    ┌────────▼────────┐
                    │ pre_tool_use.py │
                    │  (HTTP → 7432)  │
                    └─────────────────┘
```

---

## File Reference

### `main.py`

Main entry point. Owns the Telegram `Application` instance and all handlers.

**Key globals:**

| Name | Type | Purpose |
|---|---|---|
| `PERMISSION_TOKEN` | `str` | `secrets.token_hex(32)` — generated at startup, never persisted |
| `user_queues` | `dict[str, Queue]` | Per-user asyncio message queue |
| `user_workers` | `dict[str, Task]` | Per-user coroutine processing the queue |
| `user_processing` | `set[str]` | User IDs with an active subprocess |
| `active_procs` | `dict[str, Process]` | Live claude subprocess per user |
| `user_usage` | `dict[str, dict]` | Cumulative token counts per session |
| `application` | `Application` | Telegram application, set in `main()` |

**Key functions:**

`make_env(user_id) -> dict`
Constructs the clean environment dict for the claude subprocess. Only includes `HOME`, `PATH`, `LANG`, `TERM`, plus the three TG2CLI-specific vars (`PERMISSION_TOKEN`, `PERMISSION_PORT`, `TG2CLI_USER_ID`). Does not inherit parent environment.

`send_approval(user_id, approval_id, tool_name, tool_input)`
Called by `permissions.py` when a hook request arrives. Sends a Telegram message with `[✅ Approve] [❌ Deny]` inline keyboard. Callback data format: `"approve::<uuid>"` / `"deny::<uuid>"`.

`approval_callback(update, context)`
Handles inline keyboard button taps. Validates the user is in the allowlist, parses the
callback data, calls `permissions.resolve()`, edits the approval message to show the
outcome, and logs the event with content `tool=<tool_name> id=<approval_id>` so the log
explorer can display which tool was approved or denied.

`photo_handler(update, context)`
Handles incoming Telegram photos. Downloads the highest-resolution `PhotoSize` (`update.message.photo[-1]`) to `workspace/image_YYYYMMDD_HHMMSS.jpg`. Constructs a prompt pointing Claude to the file, appending any caption as the user's instruction. Queues the prompt through the normal worker pipeline — Claude's `Read` tool handles image files natively, no special invocation needed.

`document_handler(update, context)`
Handles incoming Telegram documents (PDFs, text files, code files, etc.). Downloads to `workspace/` preserving the original filename, sanitised to remove unsafe characters. Falls back to a timestamped name if no filename is present. Constructs a prompt pointing Claude to the file with any caption appended. Claude's `Read` tool natively handles PDFs and text-based formats; binary formats it cannot parse are reported as unreadable by Claude.

`non_text_handler(update, context)`
Catches remaining non-text, non-photo, non-document messages (audio, video, voice, etc.) and replies with an unsupported notice.

`worker(user_id)`
Long-running coroutine per user. Pulls messages from the user's queue and calls `process_message()` sequentially. Created on first message, runs indefinitely.

`_send_md(chat_id, text)` / `_edit_md(msg, text)`
Markdown-aware send/edit helpers. Both attempt `parse_mode="Markdown"` first. If Telegram returns a parse error (malformed markdown in Claude's output), they automatically retry with plain text. This ensures Claude's formatted output (code blocks, bold, etc.) renders correctly when valid, and always delivers content even when it doesn't.

`_typing_loop(chat_id)`
Background coroutine that sends `ChatAction.TYPING` every 4 seconds to keep Telegram's native typing indicator (`...`) alive while Claude is working. Cancelled as soon as the first content chunk is ready to send. Telegram's indicator expires after ~5 seconds, hence the 4-second refresh interval.

`process_message(user_id, text)`
Core function. Loads `session_id` via `db.get_session`, logs the inbound message to the
`log` table (with `session_id` so all rows in a conversation are grouped), builds the
claude command, spawns the subprocess, starts `_typing_loop`, reads `stream-json` output
line by line, flushes content to Telegram on a throttled schedule, extracts the session
ID, persists it, and accumulates token usage.

**Note:** The inbound message is logged here (not in `message_handler`) so the current
`session_id` is available for the log entry.

**Streaming throttle logic** (inside `flush()`):
- `current_msg` starts as `None` — no placeholder message is sent upfront
- On first content: cancels `_typing_loop`, sends content as a new message, sets `current_msg`
- Subsequent flushes edit `current_msg`
- Skips edit if `< 500ms` since last edit AND `< 300` new characters — whichever threshold is crossed triggers an edit
- `flush(force=True)` called at the end to ensure final content is always sent
- Chunks responses at 4096 chars; overflow sent as additional messages

**Claude command:**
```python
[CLAUDE_BIN, "-p", text,
 "--output-format", "stream-json",
 "--verbose",                        # required with stream-json in -p mode
 "--settings", CLAUDE_SETTINGS,      # absolute path via Path(__file__).resolve()
 "--permission-mode", "bypassPermissions",
 "--resume", session_id]             # omitted on first message
```

> **Note:** `CLAUDE_SETTINGS`, `WORKSPACE`, and all `Path(__file__)` references use `.resolve()` to produce absolute paths. Without this, paths resolve relative to the subprocess `cwd` (`workspace/`) rather than the script's directory, causing settings file not found errors.

`kill_proc(proc)`
Kills the entire process group of a subprocess using `os.killpg(os.getpgid(proc.pid), SIGKILL)`. Handles `ProcessLookupError` silently for already-dead processes.

`cmd_restart(update, context)`
Kills any active subprocess, sends the "Restarting…" message, waits 500ms, then calls `os.execv(sys.executable, [sys.executable] + sys.argv)` to replace the current process with a fresh instance. `systemd` sees the restart via `Restart=always`.

---

### `permissions.py`

Lightweight `aiohttp` HTTP server bound to `127.0.0.1:PERMISSION_SERVER_PORT`.

**Module-level state:**

| Name | Purpose |
|---|---|
| `pending: dict[str, Future]` | Maps `approval_id` → unresolved asyncio Future |
| `_token: str` | Shared secret (set by `init()`) |
| `_send_approval_fn` | Callback into `main.py` to send the Telegram approval message |

**`init(token, send_approval_fn)`**
Must be called before `start_server()`. Wires in the shared secret and the Telegram send callback.

**`handle_ask(request)`**
Single POST endpoint at `/ask`. Validation pipeline:
1. `X-Permission-Token` header — `secrets.compare_digest` (constant-time)
2. `Content-Type: application/json`
3. JSON payload fields: `tool_name`, `tool_input`, `user_id`

On valid request: creates a UUID, stores a `Future` in `pending`, calls `_send_approval_fn`, awaits the future with a 60-second timeout, returns `{"approved": bool}`.

**`resolve(approval_id, approved)`**
Called by the callback handler in `main.py`. Pops the future from `pending` and sets its result. If the approval_id is unknown (e.g. already timed out), does nothing safely.

**`start_server(port)`**
Creates and starts the `aiohttp` runner. Returns the runner so `main()` can call `runner.cleanup()` on shutdown.

---

### `db.py`

All database operations are async via `aiosqlite`. Each function opens and closes its own connection — no persistent connection pool.

**Tables:**

`sessions` — one row per Telegram user, stores the current Claude session ID.

`log` — append-only event log. `direction` is `'in'` (user→bot) or `'out'` (bot→user). `kind` values: `message`, `tool_call`, `approval`, `denial`, `system`.

**`init_db()`**
Creates tables if they don't exist, sets `PRAGMA journal_mode=WAL` (enables concurrent
reads from the log explorer without lock contention), then calls `_prune_logs()`.

**`_prune_logs()`**
Deletes log rows older than 120 days. Runs once at startup.

**`get_history(user_id, n)`**
Returns the last `n` log entries in chronological order (fetched descending, reversed in Python). Returns `list[dict]`.

---

### `logger.py`

Configures the `tg2cli` logger with two handlers:
- `RotatingFileHandler`: `data/tg2cli.log`, 10 MB × 5 files, DEBUG level
- `StreamHandler`: stdout, INFO level (captured by journald when running under systemd)

The module-level `logger = setup_logging()` is imported by other modules via `from logger import logger`.

---

### `hooks/pre_tool_use.py`

Standalone stdlib-only script — no venv, no imports outside stdlib. Invoked by Claude Code as a `PreToolUse` hook for `Bash` tool calls.

**Stdin format** (provided by Claude Code):
```json
{"tool_name": "Bash", "tool_input": {"command": "ls -la"}}
```

**Flow:**
1. Parse stdin JSON
2. Read `PERMISSION_TOKEN`, `PERMISSION_PORT`, `TG2CLI_USER_ID` from environment
3. If any are absent: exit `0` (not running under TG2CLI — allow transparently)
4. POST to `http://127.0.0.1:{port}/ask` with `X-Permission-Token` header
5. `urlopen` timeout: 70 seconds (slightly above server's 60-second wait)
6. Parse response `{"approved": bool}`
7. Exit `0` (approved) or `2` (denied/error)

Exit code `2` is Claude Code's signal to block the tool call and inform the model it was denied.

---

### `claude_settings.json`

Passed to claude via `--settings`. Configures the `PreToolUse` hook for `Bash` tool calls only. Loaded as *additional* settings (merged with, not replacing, `~/.claude/settings.json`).

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [{"type": "command", "command": "python3 /home/dot/TG2CLI/hooks/pre_tool_use.py"}]
      }
    ]
  }
}
```

---

## Data Flow: Message to Response

```
User sends Telegram message
        │
        ▼
message_handler()
  └─ allowlist check → silent drop if not allowed
  └─ enqueue text in user_queues[user_id]
  └─ notify "Queued" if user_processing or queue non-empty
        │
        ▼
worker(user_id) picks up from queue
        │
        ▼
process_message(user_id, text)
  └─ load session_id from SQLite
  └─ send "⏳" placeholder to Telegram
  └─ spawn claude subprocess (clean env, workspace cwd)
        │
        ├─── [if Claude wants to run Bash]
        │         PreToolUse hook fires
        │         hook POSTs to 127.0.0.1:7432/ask
        │         TG2CLI sends Telegram approval message
        │         user taps Approve/Deny
        │         hook exits 0 or 2
        │
        └─── stream-json output read line by line
               assistant events → buffer text
               system/result events → capture session_id, usage
               flush() → edit Telegram message (throttled)
        │
        ▼
Final flush, persist session_id, accumulate usage
Log response to SQLite
```

---

## Environment Variables (`.env`)

| Variable | Description |
|---|---|
| `BOT_TOKEN` | Telegram bot token from BotFather |
| `ALLOWED_USER_IDS` | Comma-separated Telegram user IDs |
| `PERMISSION_SERVER_PORT` | Port for the local HTTP permission server (default: `7432`) |

---

## Maintenance

**View live logs:**
```bash
journalctl --user -u tg2cli -f
```

**View file logs:**
```bash
tail -f /home/dot/TG2CLI/data/tg2cli.log
```

**Query conversation log:**
```bash
sqlite3 /home/dot/TG2CLI/data/sessions.db \
  "SELECT ts, direction, kind, substr(content,1,80) FROM log ORDER BY ts DESC LIMIT 20;"
```

**Update dependencies:**
```bash
cd /home/dot/TG2CLI
.venv/bin/pip install -r requirements.txt --upgrade
tg2cli restart
```

**Regenerate bot token** (after token exposure): revoke via BotFather, update `.env`, restart.
```bash
tg2cli restart
```
