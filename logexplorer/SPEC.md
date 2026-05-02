# TG2CLI Log Explorer — Specification

## Purpose

A standalone web-based log viewer for TG2CLI. Reads the SQLite conversation log and
rotating `tg2cli.log` files produced by TG2CLI. Runs as a separate process and systemd
service — zero coupling to the TG2CLI runtime.

---

## Non-Goals

- No write operations to any TG2CLI data
- No authentication (LAN-only, trusted network)
- Not embedded in or imported by TG2CLI
- Token usage is ephemeral in TG2CLI (in-memory, resets on restart) — not tracked or displayed

---

## Filesystem Layout

```
/home/dot/TG2CLI/logexplorer/
├── SPEC.md                     # This file
├── main.py                     # FastAPI app factory, lifespan, router registration
├── config.py                   # All settings: paths, port, bind host
├── db.py                       # Read-only async SQLite queries
├── logfile.py                  # tg2cli.log parsing, rotation handling, tailing
├── routes/
│   ├── __init__.py
│   ├── conversations.py        # GET /api/sessions, /api/messages, /api/stats, /api/search
│   ├── logs.py                 # GET /api/logs (parsed tg2cli.log entries)
│   └── stream.py               # GET /api/stream (Server-Sent Events)
├── static/
│   ├── app.js                  # All client-side logic (vanilla JS, no framework)
│   └── style.css               # Aeroglass dark theme, responsive layout
├── templates/
│   └── index.html              # HTML shell — links static assets + marked.js CDN
└── requirements.txt            # fastapi, uvicorn[standard], aiosqlite
```

---

## Server

### Binding

- Host: `0.0.0.0` — listens on all interfaces, accessible anywhere on the LAN
- Port: `8082` (configurable in `config.py`)
- Current LAN IP at time of spec: `192.168.50.251` → access via `http://192.168.50.251:8082`
- No authentication — LAN-only, single trusted user

### Process model

- FastAPI + Uvicorn (async, single worker sufficient for personal use)
- Read-only access to `../data/sessions.db` via SQLite URI `?mode=ro` — cannot accidentally write
- Read-only access to `../data/tg2cli.log` and rotated files `tg2cli.log.1` … `tg2cli.log.5`
- No connection pool: each DB query opens/closes its own connection

### Service

Runs as a second systemd user service: `tg2cli-web.service`

```ini
[Unit]
Description=TG2CLI Log Explorer
After=network.target tg2cli.service

[Service]
WorkingDirectory=/home/dot/TG2CLI/logexplorer
ExecStart=/home/dot/TG2CLI/.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8082
Restart=on-failure
RestartSec=5
TimeoutStopSec=5

[Install]
WantedBy=default.target
```

Shell wrapper at `~/.local/bin/logexplorer` mirroring the `tg2cli` wrapper:
```bash
#!/bin/bash
systemctl --user "$@" tg2cli-web
```

Usage: `logexplorer start | stop | restart | status`

---

## Required Changes to `main.py` / `db.py`

These are approved changes to the bot — necessary for the viewer to work correctly.

### 1. SQLite WAL mode (`db.py`)

Add `PRAGMA journal_mode=WAL` to `init_db()`. WAL allows the log explorer to read the
database concurrently with the bot writing to it, without `database is locked` errors.

```python
await db.execute("PRAGMA journal_mode=WAL")
```

### 2. Log `session_id` on inbound messages (`main.py`)

Currently `message_handler` calls `db.add_log` with no `session_id`, so all inbound rows
have `session_id = NULL`. This makes session grouping impossible in the viewer.

Fix: at the top of `process_message`, after `session_id = await db.get_session(user_id)`,
pass the session_id back to the caller for inclusion in the inbound log entry. The inbound
`add_log` call in `message_handler` should become a call in `process_message` (before
spawning claude) so the session_id is available.

Result: all rows for a conversation share the same `session_id`.

### 3. Log tool name on approval/denial (`main.py`)

The `approval_callback` currently logs only the UUID:
```python
await db.add_log(user_id, "in", "approval" if approved else "denial", approval_id)
```

The tool name must be included. Store it in the callback data or retrieve it from the
`pending` map before resolving. Content format:
```
tool=Bash id=2406af2b-e9f5-4bb3-9606-7d23e28254cc
```

---

## Data Sources

### SQLite `users` table

Populated/updated on every user contact — both approved and rejected. Used to display human-readable names alongside numeric IDs throughout the UI.

| Column | Type | Notes |
|---|---|---|
| `telegram_user_id` | TEXT PK | Numeric Telegram ID |
| `first_name` | TEXT | Always present |
| `last_name` | TEXT | Nullable |
| `username` | TEXT | Nullable — not all users set one |
| `is_approved` | INTEGER | `1` if in `ALLOWED_USER_IDS`, `0` if rejected |
| `last_seen` | DATETIME | Updated on every contact |

### SQLite `log` table (primary)

| Column | Type | Values |
|---|---|---|
| `id` | INTEGER | Auto-increment primary key |
| `ts` | DATETIME | UTC timestamp (SQLite `CURRENT_TIMESTAMP`) |
| `user_id` | TEXT | Telegram user ID or `"system"` |
| `direction` | TEXT | `"in"` (user→bot) / `"out"` (bot→user) |
| `kind` | TEXT | `"message"`, `"approval"`, `"denial"`, `"system"`, `"rejected"` |
| `content` | TEXT | Up to 8000 chars |
| `session_id` | TEXT | Claude session UUID — all rows in a conversation share one |

`kind = "rejected"` rows always have `session_id = NULL` and `direction = "in"`. They are excluded from session grouping and the `_system` pseudo-session. The Security view is their dedicated display surface.

### `tg2cli.log` + rotated files (secondary)

Files read newest-to-oldest: `tg2cli.log`, `tg2cli.log.1`, `tg2cli.log.2` … `tg2cli.log.5`

Line format: `{datetime} {logger} {level} {message}`

Example lines:
```
2026-04-07 21:25:55,327 tg2cli INFO TG2CLI starting — allowed users: {'8541714969'}
2026-04-07 21:26:57,433 tg2cli.permissions INFO Approval 2406af2b-...: approved
2026-04-07 21:45:08,152 tg2cli ERROR Unhandled error processing message for 8541714969: ...
  Traceback (most recent call last):
    ...
```

Parsed fields per entry:
- `ts` — datetime (UTC)
- `logger` — `tg2cli` or `tg2cli.permissions`
- `level` — `DEBUG` / `INFO` / `WARNING` / `ERROR`
- `message` — remainder of first line
- `traceback` — all subsequent lines until the next timestamp line (ERROR entries only)

`logfile.py` is responsible for reading all rotation files and presenting a unified
chronological stream. For the live SSE tail, only `tg2cli.log` is monitored (by seek
position); rotated files are historical only.

---

## API Endpoints

All endpoints under `/api/`. No server-side HTML rendering for data — all rendering is
client-side.

### `GET /api/stats`

Stats strip summary:
```json
{
  "total_sessions": 12,
  "messages_today": 8,
  "last_active": "2026-04-09T05:16:04",
  "error_count": 2,
  "rejected_count": 5
}
```

`error_count` is derived from `tg2cli.log` (all rotation files) — count of `ERROR` level lines.
`rejected_count` is the all-time count of `kind = 'rejected'` rows in the `log` table.

### `GET /api/sessions`

List of sessions, most recent first:
```json
[
  {
    "session_id": "abc123",
    "title": "Can you read tailscale config to see if access is allowed?",
    "started": "2026-04-09T05:10:39",
    "last_ts": "2026-04-09T05:16:04",
    "message_count": 6,
    "approval_count": 2,
    "avg_approval_seconds": 4.8
  }
]
```

- `title` — first inbound `message` content for this session, truncated to 80 chars
- `approval_count` — number of approval/denial events in the session
- `avg_approval_seconds` — mean time between an outbound approval-request and its
  inbound approval/denial; computed from adjacent log timestamps

Rows with `session_id IS NULL` are grouped under a synthetic `"_system"` session for
system startup events and pre-session messages.

### `GET /api/messages?session_id=abc123&limit=100&before_id=<int>`

Log entries for a session, chronological, paginated via `before_id` cursor:
```json
[
  {
    "id": 42,
    "ts": "2026-04-09T05:10:39",
    "direction": "in",
    "kind": "message",
    "content": "Can you read tailscale config?",
    "session_id": "abc123"
  },
  {
    "id": 43,
    "ts": "2026-04-09T05:10:47",
    "direction": "in",
    "kind": "approval",
    "content": "tool=Bash id=ea462085-567f-...",
    "session_id": "abc123"
  }
]
```

### `GET /api/logs?level=ERROR&limit=50&offset=<int>`

Parsed `tg2cli.log` entries across all rotation files, newest first. Optional `level` filter.
Errors include `traceback` field with the full stack trace as a single string.

```json
[
  {
    "ts": "2026-04-07T21:45:08",
    "logger": "tg2cli",
    "level": "ERROR",
    "message": "Unhandled error processing message for 8541714969: Separator is not found...",
    "traceback": "Traceback (most recent call last):\n  File ..."
  }
]
```

### `GET /api/rejected`

Summary of all rejected contact attempts, grouped by unknown user ID, most recent first. LEFT JOINs the `users` table for identity fields:
```json
[
  {
    "user_id": "123456789",
    "first_name": "Jane",
    "last_name": "Doe",
    "username": "janedoe",
    "attempt_count": 7,
    "first_seen": "2026-04-10T14:23:11",
    "last_seen":  "2026-04-10T14:28:03",
    "last_content": "text: hello"
  }
]
```

`first_name`, `last_name`, `username` may be `null` if the user was never enriched.

### `GET /api/rejected?user_id=<id>`

All individual attempts for one user ID, newest first (max 200):
```json
[
  { "id": 99, "ts": "2026-04-10T14:28:03", "content": "text: hello" }
]
```

### `GET /api/users`

All rows from the `users` table:
```json
[
  {
    "telegram_user_id": "8541714969",
    "first_name": "John",
    "last_name": "Doe",
    "username": "johndoe",
    "is_approved": 1,
    "last_seen": "2026-04-10T15:00:00"
  }
]
```

### `GET /api/users?user_id=<id>`

Single user lookup — returns the same object as above, or `null` if not found.

### `GET /api/search?q=<text>&limit=50&offset=<int>`

Full-text search across `content` column of the `log` table. Returns matching rows with
session context, ordered by recency:
```json
[
  {
    "id": 38,
    "ts": "2026-04-09T05:13:11",
    "direction": "in",
    "kind": "message",
    "session_id": "abc123",
    "session_title": "Can you read tailscale config?",
    "content": "Can you read tailscale config to see if access is allowed?"
  }
]
```

Implemented as `WHERE content LIKE '%q%'` — sufficient for personal use volume.

### `GET /api/stream`

Server-Sent Events. Keeps a persistent connection and pushes new data as it appears.

Polling interval: every 2 seconds for DB rows (tracks max `id` seen); `tg2cli.log` tailed
by seek position.

```
event: log_entry
data: {"id": 99, "ts": "...", "direction": "in", "kind": "message", ...}

event: app_log
data: {"ts": "...", "level": "INFO", "message": "...", "traceback": null}

event: heartbeat
data: {}
```

Heartbeat every 30 seconds. Client reconnects automatically on disconnect (native SSE
behaviour).

---

## Frontend

Single HTML shell (`templates/index.html`) loading:
- `static/style.css`
- `static/app.js`
- `marked.js` via CDN (`https://cdn.jsdelivr.net/npm/marked/marked.min.js`) for Markdown rendering

All data fetched via the `/api/` endpoints. No server-side templating for content.

### Views

Four views toggled via the navbar. Nav badges (small count pills on the tab label) appear automatically when errors or blocked contacts are present:

1. **Conversations** (default) — session sidebar + conversation thread
2. **Errors** — full-page list of `tg2cli.log` ERROR entries with expandable tracebacks; error count badge on tab
3. **Live** — real-time SSE tail of both DB log and `tg2cli.log`, newest at top
4. **Security** — table of unknown user IDs that have contacted the bot; blocked count badge on tab

### Layout

```
┌───────────────────────────────────────────────────────────────────────┐
│ ◈ TG2CLI  [Conversations] [Errors 2] [Live] [Security 5]  🔍 search  │  ← navbar (glass, sticky)
├───────────────────────────────────────────────────────────────────────┤
│  12 sessions  · 8 msgs today · last active 2m ago · 2 errors · 5 blocked │  ← stats strip (clickable chips)
├──────────────┬────────────────────────────────────────────────────────┤
│  Today       │  Can you read tailscale config?                        │  ← thread header: title + chips
│  ▶ Can you   │  Apr 9, 05:10  →  Apr 9, 05:16  ·  6 msgs  ·  2 approvals │
│    read tai… │                                                        │
│    Apr 9     │  ┌─────────────────────────────────────────────────┐  │
│    6 msgs    │  │                       John Doe  05:10:39        │  │  ← right-aligned bubble
│    2 approvals│ │  Can you read tailscale config?                 │  │
│              │  └─────────────────────────────────────────────────┘  │
│  Yesterday   │                                                        │
│    …         │  ────── Apr 9 05:10:39 — session started ──────────── │  ← ruled system divider
│              │                                                        │
│  System      │         ●  🔐 Bash  ✅ approved                       │  ← centered pill
│    _system   │                                                        │
│              │  ┌─────────────────────────────────────────────────┐  │
│              │  │ Claude  05:10:52                                │  │  ← left-aligned bubble
│              │  │ Good news — SSH is accessible via …            │  │  ← Markdown rendered
│              │  └─────────────────────────────────────────────────┘  │
└──────────────┴────────────────────────────────────────────────────────┘
```

### Conversation thread details

- **Timestamps** displayed in browser local time (JS `new Date(ts + 'Z').toLocaleString()`)
- **Markdown rendered** for `out` message bubbles via `marked.parse(content)` — inline HTML
  set on the bubble element
- **User `in` messages**: right-aligned, accent-blue tint, plain text; label shows resolved display name from `state.users` map
- **Claude `out` messages**: left-aligned, dim panel fill, Markdown rendered
- **Approval/denial pills**: centred badge — `🔐 <tool> ✅ approved` / `🔐 <tool> ❌ denied`, green or red
- **System events**: full-width ruled divider — text centred between two `1px` lines via CSS `::before`/`::after` pseudo-elements; no bubble
- **Rejected kind** (defensive, for future context): centred amber pill `⛔ <user_id> · <snippet>`
- **Session header**: title line + chip row (start/end timestamps, message count, approval count, avg response time)
- **Long responses**: shown in full (DB stores up to 8000 chars)
- **Session title** shown as heading, derived from first inbound message

### Session sidebar grouping

Sessions are grouped client-side into date buckets: **Today**, **Yesterday**, **This week**, **Older**. Each group has an uppercase muted group label. The `_system` pseudo-session is pinned at the bottom under a **System** group label, regardless of its timestamps.

Each session item shows:
- Title (first inbound message, truncated)
- Chip row: date · msg count · approval count (accent colour if > 0) · avg response time

### Search

Search box in the navbar. On submit: calls `GET /api/search?q=...`, renders results as a
flat list of matching messages with session title and timestamp. Clicking a result opens
that session in the Conversations view.

### Stats strip navigation

Each stat chip is clickable when it has a `data-nav` attribute:
- **Sessions** chip → Conversations view
- **Errors** chip → Errors view
- **Blocked** chip → Security view

### Visual Design

**Theme:** Dark aeroglass

| Token | Value |
|---|---|
| Background | `#0d0f14` |
| Panel fill | `rgba(255,255,255,0.05)` |
| Panel border | `1px solid rgba(255,255,255,0.08)` |
| Backdrop blur | `backdrop-filter: blur(12px)` |
| Navbar bg | `rgba(13,15,20,0.72)` + blur |
| Accent blue | `#6c8fff` |
| Error red | `#ff6b6b` |
| Approval green | `#4caf82` |
| Denial red | `#e05353` |
| Muted text | `rgba(255,255,255,0.35)` |

**Typography:**

- UI font: `Inter` — loaded from Google Fonts (400/500/600)
- Monospace: `JetBrains Mono` — loaded from Google Fonts; used for timestamps, IDs, code
  blocks inside rendered Markdown
- Base: `15px / 1.6`
- 4-step type scale via CSS variables:

| Token | Size | Usage |
|---|---|---|
| `--text-micro` | `0.75rem` | Timestamps, badges, chips, column headers |
| `--text-small` | `0.82rem` | Sidebar meta, session chips, live rows, error entries |
| `--text-body` | `0.88rem` | Bubble text, view body copy |
| `--text-head` | `1.00rem` | View header titles, thread header title |

**Responsive breakpoints:**

- `>= 900px` — sidebar + thread panel side by side
- `< 900px` — sidebar stacks above thread; search box hidden; security table horizontally scrollable

---

## Module Responsibilities

| File | Responsibility |
|---|---|
| `config.py` | DB path, log path, host, port — single source of truth, no logic |
| `db.py` | All SQLite read queries; search; session grouping logic; rejected summaries |
| `logfile.py` | Parse log lines; stitch tracebacks; read rotation files; tail by seek |
| `routes/conversations.py` | `/api/stats`, `/api/sessions`, `/api/messages`, `/api/search` |
| `routes/logs.py` | `/api/logs` |
| `routes/stream.py` | `/api/stream` SSE — polls `db.py` and `logfile.py` |
| `main.py` | App factory: create FastAPI, mount static, include routers, lifespan |
| `static/app.js` | Fetch calls, DOM rendering, SSE client, view switching, search |
| `static/style.css` | All visual styling — no inline styles in HTML or JS |
| `templates/index.html` | HTML shell: semantic structure, asset links, no logic |

---

## Decisions Log

| Decision | Choice |
|---|---|
| Port | `8082` |
| Bind host | `0.0.0.0` (LAN-accessible, no auth) |
| Live updates | SSE auto-push |
| Shell wrapper | `logexplorer` → `systemctl --user ... tg2cli-web` |
| Tool name in approvals | Log `tool=<name> id=<uuid>` in content field |
| Session grouping | Requires `session_id` logged on inbound messages (`main.py`) |
| WAL mode | Enabled in `db.py` `init_db()` |
| Rotated logs | All rotation files read for history; live tail on `tg2cli.log` only |
| Search | Included in v1 via `LIKE` query |
| Markdown rendering | `marked.js` via CDN in `index.html` |
| Session titles | First inbound message content, truncated to 80 chars |
| Approval timing | Computed and surfaced in session list and thread pills |
| Token usage | Ephemeral in TG2CLI (in-memory) — not tracked or displayed |
