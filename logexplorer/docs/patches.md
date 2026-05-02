# TG2CLI Log Explorer — Patches

Patch history for the log explorer (`logexplorer/`). Changes to TG2CLI itself are
tracked in `docs/patches.md`.

---

## v1.0.5 — 2026-04-10

### Change: UI overhaul — structure, typography, and navigation

Comprehensive redesign of all views for a more structured, scannable interface.

**Conversations sidebar:**
- Sessions now grouped into date buckets: Today / Yesterday / This week / Older, with `_system` pinned at the bottom under "System"
- Session metadata replaced flat text with chip rows (date, msg count, approval count with accent colour, avg response time)

**Thread header:**
- Replaced free-form text with title + chip row showing start time, end time, message count, approval count, avg response time

**Stats strip:**
- Stat chips now use CSS class toggling (`.stat-chip-error`, `.stat-chip-warn`) instead of inline `style.color`

**Nav badges:**
- Error count badge (`nav-badge-errors`) and blocked count badge (`nav-badge-security`) now auto-show/hide beside their respective nav tabs, driven by stats poll

**Errors view:**
- Added `errors-summary` count in the view header
- Error entries now show a `.error-logger` badge (logger name from the log file)
- Error list wrapped in `.errors-inner` for max-width + centered layout
- Error bar (bottom footer) **removed entirely**

**Live view:**
- Replaced per-row badge cluster with a single `.live-row-kind` label and left-border colour coding: blue = in, dim = out, amber = blocked/warn, red = error
- Removed `warn-row` / `error-row` background for log rows (border-only differentiation)

**Security view:**
- Rebuilt as an HTML `<table>` with sticky column headers
- Inline expand: clicking a row reveals attempt history in a detail `<tr>` directly below it, scrollable at max 260px
- Summary count added to view header

**CSS:**
- New 4-step typography scale via `--text-micro/small/body/head` CSS variables applied consistently across all components
- Nav badge, stat chip colour, session group label, session chip, thread chip, system-event ruled divider, errors-inner, error-logger badge, live-row-kind, security table — all new components

**Files changed:** `static/app.js`, `static/style.css`, `templates/index.html`

---

## v1.0.4 — 2026-04-10

### Fix: Conversation thread shows user's real name instead of "You"

The inbound bubble label in the thread was hardcoded to "You". It now shows the user's resolved display name (e.g. "John Doe (@johndoe)") looked up from the `users` table.

- `db.py`: new `get_all_users()` — returns all rows from `users` table
- `routes/conversations.py`: new `GET /api/users` endpoint (no params = all users, `?user_id=x` = single lookup)
- `app.js`: `state.users` map (user_id → display string) populated at startup via `loadUsers()`; `renderThread` uses `state.users[row.user_id]` as the inbound bubble label

**Files changed:** `db.py`, `routes/conversations.py`, `static/app.js`

---

## v1.0.3 — 2026-04-10

### Change: Telegram user identity enrichment

The bot now records Telegram user metadata (first name, last name, username) into a `users` table for both approved and rejected contacts. The log explorer surfaces this data in the Security view.

**TG2CLI (`db.py`):**
- New `users` table: `telegram_user_id`, `first_name`, `last_name`, `username`, `is_approved`, `last_seen` — upserted on every contact
- New `upsert_user()` function

**TG2CLI (`main.py`):**
- New `_user_display(user)` — formats a `User` object as `"First Last (@username)"`
- New `_record_user(user, is_approved)` — calls `upsert_user` with the Telegram User object
- `_handle_rejected()` now accepts the `User` object instead of `user_id` string; records the user into `users` table; includes name in file log warning and Telegram alert
- All 11 approved handlers call `await _record_user(update.effective_user)` after the allowlist guard

**Log explorer (`db.py`):**
- `get_rejected_summary()` LEFT JOINs the `users` table — returns `first_name`, `last_name`, `username` alongside each entry
- New `get_user(user_id)` lookup function

**Log explorer (`static/app.js`):**
- New `userDisplay(row)` helper — builds display string from name/username fields
- Security view entries show the resolved display name below the numeric user ID

**Log explorer (`static/style.css`):**
- `.security-name` style for the display name element

**Files changed (TG2CLI):** `db.py`, `main.py`
**Files changed (logexplorer):** `db.py`, `static/app.js`, `static/style.css`, `SPEC.md`

---

## v1.0.2 — 2026-04-10

### Change: Security view for rejected contact attempts

Surfaces the new `kind="rejected"` log rows introduced in bot v1.1.1.

**Backend (`db.py`):**
- `get_stats()` gains a `rejected_count` field (all-time count of `kind = 'rejected'` rows)
- `get_sessions()` excludes `kind = 'rejected'` from session grouping — rejected rows no longer pollute the `_system` pseudo-session
- `get_messages()` for `_system` excludes `kind = 'rejected'`
- New `get_rejected_summary()` — per-user grouped summary: attempt count, first/last seen, last content
- New `get_rejected_by_user(user_id)` — all attempts for a specific user, newest first (max 200)

**Routes (`routes/conversations.py`):**
- `GET /api/rejected` — returns summary list; `GET /api/rejected?user_id=<id>` returns detail for one user

**Frontend:**
- Stats strip: new **"N blocked"** stat in amber when > 0, muted when 0
- New **Security** nav tab — table of unknown user IDs with attempt counts, first/last seen, last message snippet; clicking a row expands to show full attempt history fetched on demand
- `renderThread`: new `rejected` kind renders as a centered amber pill `⛔ {user_id} · {content}` (defensive, for any future context where rejected rows appear in a thread)
- `buildLiveDbRow`: rejected rows get amber `warn-row` background and `badge-warn` + `blocked` badge
- New amber color tokens in CSS: `--warn`, `--warn-dim`, `--warn-border`; `.pill.rejected`; `.live-row.warn-row`

**Files changed:** `db.py`, `routes/conversations.py`, `templates/index.html`, `static/app.js`, `static/style.css`, `SPEC.md`

---

## v1.0.1 — 2026-04-10

### Fix: Conversation thread and other views not scrolling

**Symptom:** Content that ran past the bottom of the viewport was clipped rather than
scrollable. Views did not open at the most recent content.

**Root cause:** The layout mixed `position: fixed` for the navbar and stats strip with a
flex `margin-top + height: calc()` approach for `.main`. This created an ambiguous
computed height — browsers could not reliably bound the inner scroll containers, so
`overflow-y: auto` never activated.

**Fix:** Replaced `.main` with `position: fixed; top: 88px; left: 0; right: 0; bottom: 0`
and the view containers with `position: absolute; inset: 0`. This gives every scroll
container an explicit, unambiguous height from the outset.

Also added `min-height: 0` to all flex children that contain scrollable regions
(`.thread-panel`, `.thread`, `.sidebar`, `.live-feed`, `#view-errors`, `#view-live`,
`#view-search`, `.search-results`) to prevent the flexbox `min-height: auto` default from
overriding the bounded height.

Deferred the scroll-to-bottom call in `renderThread` into `requestAnimationFrame` so it
runs after browser layout completes and `scrollHeight` is accurate.

**Files changed:** `static/style.css`, `static/app.js`

---

## v1.0.0 — 2026-04-10

### Initial release

Full log explorer web application. Reads `data/sessions.db` and `data/tg2cli.log` (plus
rotation files) in read-only mode. Runs as a separate `tg2cli-web` systemd user service,
fully isolated from TG2CLI.

**Features:**
- Conversations view: session sidebar with titles, full thread rendering with Markdown,
  approval/denial pills with tool name and response time, system event lines
- Errors view: all `ERROR` entries across `tg2cli.log` and rotation files with expandable
  Python tracebacks
- Live view: Server-Sent Events tail of both the SQLite log and `tg2cli.log` in real-time
- Search: debounced full-text search across message content, results link to sessions
- Stats strip: session count, messages today, last active time, error count
- Error bar: collapsible footer in Conversations view showing recent errors
- Aeroglass dark theme: `backdrop-filter: blur`, Inter + JetBrains Mono fonts, responsive
  down to 900px

**Files added:**
```
logexplorer/
├── main.py
├── config.py
├── db.py
├── logfile.py
├── routes/__init__.py
├── routes/conversations.py
├── routes/logs.py
├── routes/stream.py
├── static/app.js
├── static/style.css
├── templates/index.html
├── requirements.txt
└── docs/
    ├── patches.md      (this file)
    ├── userguide.md
    └── documentation.md
~/.config/systemd/user/tg2cli-web.service
~/.local/bin/logexplorer
```

**TG2CLI patches required (tracked in docs/patches.md v1.1.0):**
- WAL mode on SQLite to allow concurrent reads
- Session ID logged on inbound messages so sessions are groupable
- Tool name included in approval/denial log content

**Known issue at release:**
Session titles for data created before the v1.1.0 TG2CLI patch show Claude's first response
instead of the user's first message. The title query falls back to the first available
message of either direction, so existing sessions are still usable.
