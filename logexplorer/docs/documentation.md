# TG2CLI Log Explorer — Technical Documentation

## Architecture Overview

The log explorer is a standalone FastAPI application that reads TG2CLI's data files in
read-only mode. It has no write path and no coupling to TG2CLI.

```
┌──────────────────────────────────────────────────────────┐
│                  tg2cli-web.service                       │
│                                                           │
│   ┌────────────┐   ┌──────────────┐   ┌───────────────┐  │
│   │  FastAPI   │   │   routes/    │   │  static/      │  │
│   │  main.py   │──▶│  convs       │   │  app.js       │  │
│   │            │   │  logs        │   │  style.css    │  │
│   │  Uvicorn   │   │  stream(SSE) │   └───────────────┘  │
│   └────────────┘   └──────┬───────┘                       │
│                            │                              │
│               ┌────────────┴────────────┐                 │
│               ▼                         ▼                 │
│          ┌─────────┐             ┌────────────┐           │
│          │  db.py  │             │ logfile.py │           │
│          │ (SQLite │             │ (tg2cli.log   │           │
│          │ read-   │             │  + rotated │           │
│          │  only)  │             │  files)    │           │
│          └────┬────┘             └─────┬──────┘           │
└───────────────┼───────────────────────┼──────────────────┘
                │ read-only             │ read-only
    ┌───────────▼───────┐    ┌──────────▼────────┐
    │  data/sessions.db │    │  data/tg2cli.log      │
    │  (WAL mode)       │    │  data/tg2cli.log.1–5  │
    └───────────────────┘    └────────────────────┘
```

---

## File Reference

### `config.py`

Single source of truth for all paths and server settings. Import this in any module that
needs a path or the port/host.

| Name | Value |
|---|---|
| `BASE_DIR` | Absolute path to `logexplorer/` |
| `DB_PATH` | `../data/sessions.db` (resolved absolute) |
| `LOG_PATH` | `../data/tg2cli.log` (resolved absolute) |
| `LOG_ROTATION_COUNT` | `5` |
| `HOST` | `0.0.0.0` |
| `PORT` | `8082` |
| `DB_URI` | Read-only SQLite URI string |

---

### `db.py`

All SQLite access. Every function opens and closes its own connection via `_conn()` which
returns an `aiosqlite` context manager opened with `?mode=ro` URI — the connection cannot
write.

**`get_stats() → dict`**
Returns `total_sessions`, `messages_today`, `last_active`, `rejected_count`. Error count is
computed by `logfile.count_errors()` and merged in the route. `rejected_count` is
`COUNT(*) WHERE kind = 'rejected'`.

**`get_sessions() → list[dict]`**
Groups the `log` table by `session_id`, excluding `kind = 'rejected'` rows (rows with NULL
session_id go under `"_system"`). For each session computes:
- `title` — first message for that session (prefers `direction = 'in'`; falls back to
  `direction = 'out'` for legacy data where inbound rows have NULL session_id)
- `message_count` — sum of inbound + outbound message rows
- `approval_count` — sum of `approval` and `denial` kind rows
- `avg_approval_seconds` — mean time between each outbound message and the next
  approval/denial event in the session; `null` if no approvals exist

**`get_messages(session_id, limit, before_id) → list[dict]`**
Returns log rows for a session in chronological order. `before_id` is a cursor for
backwards pagination. `"_system"` maps to `WHERE session_id IS NULL AND kind != 'rejected'`.

**`search_messages(q, limit, offset) → list[dict]`**
`LIKE '%q%'` search on the `content` column across all `message` kind rows. Returns rows
enriched with `session_title`.

**`get_max_log_id() → int`**
Returns the current maximum `id` in the `log` table. Used by the SSE stream to establish
a baseline before polling for new rows.

**`get_log_entries_after(after_id) → list[dict]`**
Returns all `log` rows with `id > after_id`. Called every 2 seconds by the SSE generator.

**`get_rejected_summary() → list[dict]`**
Grouped summary of `kind = 'rejected'` rows per `user_id`, most recent first. LEFT JOINs
the `users` table to include `first_name`, `last_name`, `username`.

**`get_rejected_by_user(user_id) → list[dict]`**
All individual rejected attempts for one user ID, newest first (max 200).

**`get_all_users() → list[dict]`**
All rows from the `users` table.

**`get_user(user_id) → dict | None`**
Single user row lookup by `telegram_user_id`.

---

### `logfile.py`

Parses TG2CLI's rotating log files into `LogEntry` dataclass objects.

**Log line format:**
```
2026-04-07 21:45:08,152 tg2cli ERROR Unhandled error processing message for …
```
Regex: `^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})\s+(\S+)\s+(LEVEL)\s+(.*)`

Lines that do not match the timestamp pattern are treated as traceback continuations and
appended to the most recent entry's `traceback` field.

**`LogEntry` fields:** `ts`, `logger`, `level`, `message`, `traceback`

**`_rotation_files() → list[Path]`**
Returns `[tg2cli.log, tg2cli.log.1, …, tg2cli.log.5]` (existing files only), newest first.

**`read_all(level=None) → list[LogEntry]`**
Reads all rotation files, merges, sorts descending by `ts` string (lexicographic, valid
because timestamp format is ISO-like). Optionally filters to a single level.

**`count_errors() → int`**
Convenience wrapper: `len([e for e in read_all() if e.level == "ERROR"])`.

**`tail_new_entries() → list[LogEntry]`**
Module-level state: `_tail_position` (seek offset) and `_tail_buffer` (incomplete line
accumulator). On each call:
1. Detects log rotation (file size shrank) → resets position
2. Seeks to `_tail_position`, reads new bytes, advances position
3. Parses only complete lines (up to the last `\n`); incomplete trailing line held in buffer
4. Returns any new `LogEntry` objects

**`reset_tail()`**
Called at startup (in `main.py` lifespan) to initialise tail position to the current end
of the file, so the live view only shows entries that arrive after the server starts.

---

### `main.py`

FastAPI application factory.

- Creates the `FastAPI` instance with a `lifespan` context manager that calls
  `logfile.reset_tail()` at startup
- Mounts `static/` at `/static`
- Includes the three route routers under `/api`
- Single `GET /` route renders `templates/index.html` via Jinja2

The app is run by Uvicorn as specified in the systemd service. No internal startup/shutdown
logic beyond the tail reset.

---

### `routes/conversations.py`

| Endpoint | Handler |
|---|---|
| `GET /api/stats` | Calls `db.get_stats()` + `logfile.count_errors()`; returns `rejected_count` |
| `GET /api/sessions` | Calls `db.get_sessions()` (excludes `kind='rejected'` rows) |
| `GET /api/messages` | Calls `db.get_messages(session_id, limit, before_id)` |
| `GET /api/search` | Calls `db.search_messages(q, limit, offset)` |
| `GET /api/rejected` | Summary list or `?user_id=<id>` detail; LEFT JOINs `users` table |
| `GET /api/users` | All users or `?user_id=<id>` single lookup from `users` table |

All parameters validated by FastAPI query param declarations. `/api/search` returns `[]`
for blank queries without hitting the database.

---

### `routes/logs.py`

| Endpoint | Handler |
|---|---|
| `GET /api/logs` | Calls `logfile.read_all(level)`, paginates with `offset`/`limit` |

`level` is uppercased and validated against the known set before passing to `read_all`.

---

### `routes/stream.py`

`GET /api/stream` returns a `StreamingResponse` with `media_type="text/event-stream"`.

The async generator `_event_generator()`:
1. Establishes `max_id` via `db.get_max_log_id()` before entering the loop
2. Every `POLL_INTERVAL` (2s): calls `db.get_log_entries_after(max_id)` and
   `logfile.tail_new_entries()`; emits `log_entry` and `app_log` events respectively
3. Every `HEARTBEAT_INTERVAL` (30s): emits a `heartbeat` event to keep the connection alive

`X-Accel-Buffering: no` header disables Nginx proxy buffering if a reverse proxy is in
front.

---

### `static/app.js`

Vanilla JS — no framework, no build step. Structured as self-contained functions with a
shared `state` object.

**State:**
```js
{ currentView, currentSession, sessions, errors, liveConnected, liveEs, users }
```
`users` is a `telegram_user_id → display string` map populated at boot from `/api/users`.

**Key functions:**

`init()` — boot sequence: wires nav buttons, search, stat chip click handlers; loads
stats, sessions, and users in parallel; kicks off 30s stats refresh timer.

`showView(name)` — switches the active view; triggers lazy loading for `errors`, `live`,
and `security`.

`loadStats()` — fetches `/api/stats`; updates stat chips using CSS class toggling
(`.stat-chip-error`, `.stat-chip-warn`); shows/hides nav badges (`nav-badge-errors`,
`nav-badge-security`).

`loadUsers()` — fetches `/api/users`; populates `state.users` map used by `renderThread`
to label inbound bubbles with the user's real name.

`loadSessions()` → `groupByDate()` + `renderSessionItem()` → `renderSessions()` — fetches
`/api/sessions`; groups sessions into Today / Yesterday / This week / Older date buckets;
`_system` pinned at bottom. Each item renders a title + chip row (date, msg count,
approval count, avg response time).

`loadSession(sessionId)` → `renderThread(rows)` — fetches `/api/messages`; rebuilds thread
header as `.thread-header-title` + `.thread-header-chips` chip row. Claude `out` messages
are passed through `marked.parse()`. Approval/denial rows parsed for `tool=<name>` and
rendered as coloured pills. System events rendered as full-width ruled dividers via the
`.system-event` class (CSS `::before`/`::after` pseudo-elements draw the lines).

`loadErrors()` → `renderErrors()` — fetches `/api/logs?level=ERROR`; updates
`#errors-summary` in the view header; renders expandable error entries with a
`.error-logger` badge and a `.errors-inner` max-width wrapper. No error bar.

`loadSecurity()` → `renderSecurity()` → `loadSecurityDetail(uid, idx)` — fetches
`/api/rejected`; renders as an HTML `<table>` with sticky column headers. Clicking a row
expands an inline `<tr class="security-detail">` below it containing the attempt history
fetched on demand.

`startLive()` — opens an `EventSource` to `/api/stream`. Handles `log_entry`, `app_log`,
and `heartbeat` events. Browser reconnects automatically on disconnect. Guards against
duplicate connections with `state.liveConnected`. `buildLiveDbRow` and `buildLiveLogRow`
produce rows with a single `.live-row-kind` label and a left-border colour class
(`border-in`, `border-out`, `border-warn`, `border-err`) instead of badge clusters.

`initSearch()` — debounced input (400ms) calls `runSearch(q)`, which fetches
`/api/search` and renders result cards. Enter key bypasses debounce. Escape clears and
dismisses.

**Markdown rendering:** `marked.parse(content)` is used only for `direction = 'out'`
(Claude) messages. User `in` messages are HTML-escaped and shown as plain text.
`marked.js` is loaded from CDN in `index.html`.

**Timestamp rendering:** All `ts` values from the API are UTC strings without timezone
indicator. `localTs()` appends `Z` before passing to `new Date()`, ensuring correct local
time display regardless of server timezone.

---

### `templates/index.html`

Semantic HTML shell with no inline styles or scripts. Contains:
- Navbar with brand, four nav buttons (each with an optional `nav-badge` count span),
  and search input
- Stats strip with five `.stat-chip` buttons; Errors and Security chips have `data-nav`
  attributes for click-to-navigate behaviour
- Five view containers: `#view-conversations`, `#view-errors`, `#view-live`,
  `#view-security`, `#view-search`
- `<link>` to Google Fonts (Inter + JetBrains Mono)
- `<script>` for `marked.js` CDN
- `<script>` for `static/app.js`

---

### `static/style.css`

All visual styling. No styles in HTML or JS. Uses CSS custom properties (`--var`) defined
on `:root` for the design token set. Key tokens:

| Token | Value |
|---|---|
| `--bg` | `#0d0f14` |
| `--panel-fill` | `rgba(255,255,255,0.04)` |
| `--panel-border` | `rgba(255,255,255,0.08)` |
| `--blur` | `blur(14px)` |
| `--accent` | `#6c8fff` |
| `--error` | `#ff6b6b` |
| `--success` | `#4caf82` |
| `--denial` | `#e05353` |
| `--warn` | `#ffc800` |
| `--text-micro` | `0.75rem` |
| `--text-small` | `0.82rem` |
| `--text-body` | `0.88rem` |
| `--text-head` | `1.00rem` |

**4-step typography scale** applied consistently — `--text-micro` for timestamps and badges,
`--text-small` for meta rows and table cells, `--text-body` for bubble content, `--text-head`
for view and thread titles.

Glass effect applied to navbar, stats strip, thread header, and view headers via
`backdrop-filter: blur(14px)` with a semi-transparent fill and 1px border.

**New component classes:** `.nav-badge`, `.nav-badge-error/warn` — count pills on nav tabs;
`.stat-chip`, `.stat-chip-error/warn` — stat strip chips with colour state; `.session-group-label`,
`.session-chips`, `.session-chip`, `.session-chip-accent` — sidebar grouping; `.thread-header-title`,
`.thread-header-chips`, `.thread-chip` — thread header chip row; `.system-event` with
`::before`/`::after` ruled divider lines; `.view-header`, `.view-header-title/sub` — shared
view header bar; `.errors-inner` — max-width wrapper for error list; `.error-logger` badge;
`.live-row-kind` and `.border-in/out/warn/err` — live row kind label and left-border colour;
`.security-table`, `.security-row`, `.security-detail`, `.sec-*` column classes,
`.security-attempts-inner` — Security table and inline expand structure.

Responsive breakpoint at `900px`: sidebar stacks above thread panel; bubble max-width
expands to 90%; search box hidden; security table min-width set for horizontal scroll.

---

## Data Flow

### Page load
```
Browser → GET /
  → index.html
Browser → GET /api/stats, GET /api/sessions, GET /api/users (parallel)
  → stats strip populated (with nav badges), session sidebar rendered (date-grouped),
    users map populated for display name resolution
```

### Selecting a session
```
User clicks session → GET /api/messages?session_id=<id>
  → thread rendered (Markdown parsed client-side)
```

### Live view
```
User clicks Live → EventSource(/api/stream) opened
Server polls DB every 2s → emits log_entry events
Server tails tg2cli.log every 2s → emits app_log events
Server emits heartbeat every 30s
Browser prepends new rows to feed
```

### Search
```
User types (400ms debounce or Enter) → GET /api/search?q=<term>
  → results rendered; click navigates to session
```

---

## Service Management

**Service file:** `~/.config/systemd/user/tg2cli-web.service`
**Wrapper:** `~/.local/bin/logexplorer` → `systemctl --user "$@" tg2cli-web`

```bash
logexplorer start|stop|restart|status
journalctl --user -u tg2cli-web -f
```

### Start

`logexplorer start` → `systemctl --user start tg2cli-web`. Systemd reads the service file
and executes Uvicorn from `WorkingDirectory=/home/dot/TG2CLI/logexplorer`. Uvicorn imports
`main.py`, which runs the `lifespan` context manager — `logfile.reset_tail()` is called to
set the SSE tail position to the current end of `tg2cli.log`, ensuring the Live view only
streams entries that arrive after the server starts. Uvicorn then begins accepting
connections on `0.0.0.0:8082`.

The service is enabled (`WantedBy=default.target`) and the `dot` user has lingering
enabled (`loginctl enable-linger dot`), so it starts automatically at boot without a
login session.

### Stop

`logexplorer stop` → systemd sends **SIGTERM** to the Uvicorn process. Uvicorn drains
in-flight requests, closes SSE connections, and exits cleanly. Any browsers with an open
`/api/stream` connection see the connection drop; the browser's native `EventSource` API
reconnects automatically with backoff until the server is available again.

### Restart

`logexplorer restart` → systemd stops then immediately starts. The sequence is:

1. SIGTERM sent to Uvicorn — exits cleanly
2. Fresh Uvicorn process launched
3. `lifespan` runs again — `logfile.reset_tail()` resets the tail position to the
   **current** end of `tg2cli.log`

After a restart the Live view baseline resets: reconnecting SSE clients will only receive
log lines written after the restart, not a replay from before.

`Restart=on-failure` means systemd restarts the process automatically after a crash
(5 second delay), but does **not** restart it after a clean stop. This differs from
TG2CLI (`Restart=always`) which must restart even after a clean exit because `/restart` uses
`os.execv` to replace itself.

| | `tg2cli` (TG2CLI) | `tg2cli-web` (log explorer) |
|---|---|---|
| Restart policy | `always` | `on-failure` |
| Auto-restart on crash | Yes | Yes |
| Auto-restart on clean stop | Yes | No |
| State effect of restart | Reconnects Telegram, resumes session | Live tail baseline resets |
| In-flight work lost | Active Claude subprocess killed | SSE streams drop, auto-reconnect |

---

## Dependencies

| Package | Version | Purpose |
|---|---|---|
| fastapi | 0.115.12 | Web framework |
| uvicorn[standard] | 0.34.0 | ASGI server |
| aiosqlite | 0.21.0 | Async SQLite (already in bot's venv) |
| jinja2 | 3.1.6 | HTML template rendering |
| python-multipart | 0.0.20 | FastAPI form support |

CDN: `marked.js` (latest) — Markdown rendering, loaded in browser only.

Python 3.14 — shared venv at `/home/dot/TG2CLI/.venv`.

---

## Known Limitations

- **Search box hidden on mobile** (`< 900px`). The mobile layout has no search entry
  point yet. Can be added in a future patch (dedicated search button or inline input).
- **Session titles for pre-v1.1.0 data** show Claude's first response rather than the
  user's first message, because inbound messages were logged without `session_id` before
  the v1.1.0 TG2CLI patch.
- **`read_all()` reads all rotation files on every `/api/logs` and `/api/stats` call.**
  For modest log volume this is fine; for high-volume use a persistent parsed cache would
  be more efficient.
- **SSE tail replays the full `tg2cli.log` on first connection** (from the reset position at
  server startup, not at client connection time). A client connecting long after the server
  started will not see entries emitted between server start and their connection.
