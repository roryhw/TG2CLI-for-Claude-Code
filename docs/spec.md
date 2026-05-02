# TG2CLI — Full Technical Specification

## Overview

TG2CLI is a Telegram bot that provides interactive access to the Claude Code CLI from any device. It runs on the `dot` user account, spawns `claude` as a subprocess per message in non-interactive print mode, maintains conversation continuity via `--resume`, and surfaces permission approvals as Telegram inline buttons before any shell command is executed.

---

## Filesystem Layout

```
/home/dot/TG2CLI/
├── main.py                   # Telegram bot: handlers, streaming, commands
├── permissions.py           # Localhost HTTP permission server
├── db.py                    # SQLite: sessions + conversation log
├── logger.py                # Rotating file log setup
├── claude_settings.json     # Hook configuration passed to claude via --settings
├── requirements.txt         # Python dependencies
├── .env                     # BOT_TOKEN, ALLOWED_USER_IDS, PERMISSION_SERVER_PORT
├── .venv/                   # Python virtual environment
├── hooks/
│   └── pre_tool_use.py      # Claude Code PreToolUse hook script
└── data/
    ├── sessions.db          # SQLite database (sessions + log)
    └── tg2cli.log              # Rotating file log

/home/dot/TG2CLI/workspace/  # Claude's working directory
/home/dot/.claude/           # Claude's session files (existing, untouched)
~/.config/systemd/user/tg2cli.service
~/.local/bin/tg2cli          # Shell wrapper: tg2cli start|stop|restart|status
```

---

## Security Model

### User Allowlist

- `ALLOWED_USER_IDS` in `.env` — comma-separated Telegram user IDs
- Every incoming update (messages, button callbacks, commands) is checked before any processing
- Non-allowlisted users receive zero response — no acknowledgment, no error. The bot is invisible to them
- `.env` permissions: mode `600`

### Rejected-User Logging and Alerting

When an unapproved user ID contacts the bot, `_handle_rejected()` is called before the early `return` in every handler. It:

1. **File log:** emits `WARNING rejected message from user_id=<id> kind=<kind>` to `data/tg2cli.log`
2. **SQLite log:** inserts a row into the `log` table with `direction="in"`, `kind="rejected"`, `content="<kind>: <snippet>"`
3. **Telegram alert:** sends a message to every ID in `ALLOWED_USER_IDS`:
   ```
   ⚠️ Rejected contact attempt

   User ID: `123456789`
   Type: text
   Content: `hello there...`
   ```
   Content is truncated to 200 characters; backticks in the content are replaced with single quotes to prevent Markdown breakage.

**Rate limiting:** Telegram alerts are throttled to at most one per minute per unknown user ID (`REJECTED_ALERT_COOLDOWN = 60` seconds, tracked in the in-memory `_rejected_cooldown` dict). SQLite and file logging happen on every attempt regardless.

**Coverage:** All 11 handlers — `message_handler`, `photo_handler`, `document_handler`, `non_text_handler`, `approval_callback`, and all 6 command handlers — call `_handle_rejected` before returning.

### Sudo Access

- `/etc/sudoers.d/tg2cli`: `dot ALL=(ALL) NOPASSWD: ALL`
- Claude can invoke any sudo command; every Bash command (including sudo) still requires explicit Telegram button approval before execution

### Subprocess Environment

- Claude subprocess receives an explicitly constructed clean environment — it does not inherit the full `dot` shell environment
- Prevents exposure of secrets (`AWS_SECRET_KEY`, etc.) that may be present in the parent environment
- Clean env contains: `HOME`, `PATH`, `LANG`, `TERM`, `PERMISSION_TOKEN`, `PERMISSION_PORT`, `TG2CLI_USER_ID`

### Process Isolation

- Subprocess called with argument list only — never `shell=True`
- Each subprocess runs in its own process group (`os.setsid`) so the entire group (including any child processes Claude spawns) can be killed atomically via `os.killpg`
- Per-process timeout: 5 minutes

---

## Claude Invocation

```bash
claude -p "<message>" \
  --output-format stream-json \
  --verbose \
  --settings /home/dot/TG2CLI/claude_settings.json \
  --permission-mode bypassPermissions \
  [--resume <session_id>]
```

- `cwd`: `/home/dot/TG2CLI/workspace`
- `HOME`: `/home/dot`
- `--verbose` is required when combining `-p` with `--output-format stream-json` (Claude Code 2.1.94+)
- `--settings` must be an absolute path — resolved via `Path(__file__).resolve()` in code
- Spawned per message; exits when done — no idle LLM process

**Note on cwd:** The working directory resets to `/home/dot/TG2CLI/workspace` on every new message (new subprocess). If Claude `cd`s somewhere during a session, that is not persisted to the next message. Tell Claude explicitly which directory to work in if needed.

---

## Session Memory

**SQLite table:** `sessions(telegram_user_id TEXT PRIMARY KEY, claude_session_id TEXT, updated_at DATETIME)`

- First message for a user: no `--resume`; Claude creates a new session
- Session ID extracted from `stream-json` output (`system` init event or `result` event)
- Subsequent messages: `--resume <session_id>` restores the full conversation history
- Session cleared on `/new` command

---

## Permission Approval Flow

Claude is invoked with `--settings claude_settings.json` which configures a `PreToolUse` hook for all `Bash` tool calls. Before Claude executes any shell command, the hook fires.

### Hook → Permission Server → Telegram

1. Claude decides to run a Bash command
2. Claude Code fires the `PreToolUse` hook: `python3 /home/dot/TG2CLI/hooks/pre_tool_use.py`
3. Hook receives JSON on stdin: `{"tool_name": "Bash", "tool_input": {"command": "..."}}`
4. Hook POSTs to `http://127.0.0.1:7432/ask` with `X-Permission-Token` header
5. Permission server validates token and payload, generates a UUID `approval_id`
6. Permission server sends Telegram message to the user:
   ```
   🔐 Permission Request
   Tool: Bash
   `<command>`
   [✅ Approve]  [❌ Deny]
   ```
7. Permission server holds the HTTP request open awaiting an `asyncio.Future`
8. User taps a button → Telegram callback → future resolved with `true`/`false`
9. Permission server returns `{"approved": true/false}` to the hook
10. Hook exits `0` (allow) or `2` (block)
11. Claude proceeds or aborts and informs the user

**Timeout:** 60 seconds. If no button is tapped, the future auto-denies and the hook exits `2`.

### HTTP Server Security

| Control | Implementation |
|---|---|
| Network binding | `127.0.0.1` only — unreachable from outside the machine |
| Shared secret | `secrets.token_hex(32)` generated at startup, held in memory only, never written to disk |
| Token validation | `secrets.compare_digest` (constant-time comparison) |
| Payload validation | Strict JSON schema check; missing fields return `400` |
| One-time approval IDs | UUID per request; invalidated after resolution; replayed IDs are rejected |
| Fixed port | Defined in `.env` as `PERMISSION_SERVER_PORT` (default: `7432`) |

---

## Response Rendering

Claude responses are sent with `parse_mode="Markdown"` to render bold, italic, inline code, and code blocks. If Telegram rejects the formatting (malformed or unbalanced markdown in Claude's output), the message is automatically resent as plain text — content is never lost due to a parse failure.

---

## Streaming

- While Claude is working, Telegram's native typing indicator (`...`) is shown — a background coroutine sends `ChatAction.TYPING` every 4 seconds to keep it alive
- No placeholder message is sent upfront
- `stream-json` output read line by line as it arrives
- On first content chunk: typing indicator cancelled, content sent as a new message
- Subsequent chunks edit that message; throttled to every **500ms** or every **300 characters**, whichever comes first (Telegram rate limit: ~1 edit/second)
- Final forced flush on subprocess exit
- Responses exceeding Telegram's 4096-character limit are split; overflow is sent as new messages with continued streaming into the last

---

## Concurrency

Each user has an `asyncio.Queue` and a single worker coroutine. Only one Claude subprocess runs per user at a time. Messages arriving while a subprocess is active are queued and the user is notified. Messages are processed strictly sequentially per user; multiple users are handled independently and concurrently.

---

## Commands

| Command | Action |
|---|---|
| `/new` | Clear session ID from SQLite; reset token usage counters; start fresh |
| `/cancel` | Kill the active Claude subprocess process group (`SIGKILL` via `os.killpg`) |
| `/status` | Show session ID, cumulative input/output token counts, context window % |
| `/history [n]` | Show last n conversation log entries from SQLite (default 20, max 100) |
| `/restart` | Kill any active subprocess, send "Restarting…", re-exec TG2CLI via `os.execv` |
| `/help` | List all commands with descriptions |

**Photo messages** and **document messages** (PDFs, text files, code files, and any other Telegram document) are both supported. All uploads are saved to `workspace/uploads/YYYY-MM-DD/` — photos as `image_HHMMSS.jpg`, documents preserving their original sanitised filename. Date subfolders are created automatically. Claude is told the exact path and uses its `Read` tool to access the file. Captions are appended as the user's instruction.

Claude's `Read` tool natively handles images, PDFs, and all text-based formats. Binary formats it cannot parse will be reported as unreadable by Claude itself.

Non-supported message types (audio, video, voice, etc.) receive an unsupported notice. Allowlist check applies to all message types.

---

## Logging

### SQLite Conversation Log (`data/sessions.db` — `log` table)

```sql
CREATE TABLE log (
    id          INTEGER PRIMARY KEY,
    ts          DATETIME DEFAULT CURRENT_TIMESTAMP,
    user_id     TEXT,
    direction   TEXT,    -- 'in' | 'out'
    kind        TEXT,    -- 'message' | 'tool_call' | 'approval' | 'denial' | 'system'
    content     TEXT,
    session_id  TEXT
);
```

Every inbound message, outbound response, approval, denial, and system event is recorded. Auto-pruned on startup: entries older than **120 days** are deleted.

**Approval/denial content format:** `tool=<tool_name> id=<approval_uuid>` — the tool name
is included so the log explorer can display it without cross-referencing `tg2cli.log`.

**Session ID on inbound messages:** All `log` rows share the same `session_id` for a
given conversation. The `session_id` (from `db.get_session`) is written on the inbound
message row at the start of `process_message`, before spawning claude.

**WAL mode:** `init_db()` sets `PRAGMA journal_mode=WAL` to allow concurrent reads from
the log explorer process without locking conflicts.

### Rotating File Log (`data/tg2cli.log`)

- 10 MB per file, 5 backups (50 MB total)
- DEBUG level to file, INFO level to stdout (captured by journald)
- Covers subprocess events, permission server activity, errors, startup/shutdown

---

## Shell Wrapper

`~/.local/bin/tg2cli`:
```bash
#!/bin/bash
systemctl --user "$@" tg2cli
```

Usage from any shell: `tg2cli start | stop | restart | status`

`~/.local/bin` added to `$PATH` in `~/.bashrc`.

---

## Systemd Service

`~/.config/systemd/user/tg2cli.service`:

```ini
[Unit]
Description=TG2CLI Telegram Bot
After=network.target

[Service]
WorkingDirectory=/home/dot/TG2CLI
EnvironmentFile=/home/dot/TG2CLI/.env
ExecStart=/home/dot/TG2CLI/.venv/bin/python main.py
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
```

- `Restart=always`: service restarts on any exit, including clean exits (used by `/restart`)
- Boot persistence via `loginctl enable-linger dot`
- Managed with `tg2cli start | stop | restart | status`

---

## Dependencies

| Package | Version | Purpose |
|---|---|---|
| python-telegram-bot | 22.7 | Telegram Bot API client (async) |
| aiosqlite | 0.22.1 | Async SQLite access |
| aiohttp | 3.13.5 | Async HTTP server (permission server) |
| python-dotenv | 1.2.2 | `.env` file loading |

Python: 3.14.3 — system venv at `/home/dot/TG2CLI/.venv`

---

## Log Explorer

A separate web-based log viewer runs as its own process and systemd service (`tg2cli-web`).
It reads `data/sessions.db` and `data/tg2cli.log` in read-only mode — zero coupling to the
TG2CLI runtime.

Full specification: `/home/dot/TG2CLI/logexplorer/SPEC.md`

Key facts:
- FastAPI + Uvicorn, binds `0.0.0.0:8082` (LAN-accessible, no auth)
- All files under `/home/dot/TG2CLI/logexplorer/`
- Shares TG2CLI's `.venv`
- Dark aeroglass UI, vanilla JS, SSE for live updates

---

## Known Limitations

- **cwd resets per message**: Claude's working directory returns to `/home/dot/TG2CLI/workspace` on each new message (new subprocess). Mid-session `cd` is not persisted.
- **Bash hook only**: Only `Bash` tool calls require Telegram approval. File operations (`Write`, `Edit`, etc.) are auto-approved within OS permission limits.
- **Token counts are estimates**: Cumulative token display in `/status` is derived from `stream-json` usage fields and resets on `/new`.
- **Bot token exposed**: The bot token was shared during setup and should be regenerated via BotFather.
