# TG2CLI — Patches

---

## v0.02 — 2026-05-02

### Fix: streaming overflow corrupted later message bubbles for long responses

**Symptom:** When Claude's response exceeded 4096 characters (Telegram's per-message limit) and the bot continued streaming, later message bubbles were progressively overwritten with duplicates of the start of the response. The user saw the opening of the response repeated 2–3 times in stale bubbles, followed by the actual end.

**Root cause:** In `process_message`'s `flush()`, `current_msg` was reassigned to point to the most recently sent message after every overflow split. On the next flush, the code edited that single `current_msg` with `chunks[0]` — the *first* 4096 chars — instead of editing each chunk's existing bubble independently. Since `current_msg` after an overflow flush pointed to the last (tail) bubble, the tail kept getting overwritten with the head of the response.

**Fix:** Replaced the single `current_msg` reference with two parallel lists, `sent_messages` and `sent_contents`, indexed by chunk position. Each flush walks the chunk list:

- If a bubble already exists for that index, edit it only if the content changed
- If no bubble exists yet, send a new one and append to the lists

Once a bubble is full (4096 chars), further flushes leave it alone — only the trailing bubble grows. This also reduces unnecessary edit calls to Telegram for chunks that have stopped changing.

**Files changed:** `main.py`

---

## v1.1.5 — 2026-04-19

### Fix: macOS Keychain auth failure in subprocess environment

**Symptom:** Bot responded with `*(no response)*` on macOS. Claude subprocess returned `"Not logged in · Please run /login"` with `"error":"authentication_failed"`.

**Root cause:** On macOS, Claude Code stores its auth token in the macOS Keychain rather than as a plain file. The Keychain security framework requires certain macOS system identity environment variables to be present in the calling process. `make_env()` built a minimal clean environment that stripped these variables, causing Keychain access to fail silently.

The missing variables are: `USER`, `LOGNAME`, `SHELL`, `TMPDIR`, `__CF_USER_TEXT_ENCODING`, `XPC_FLAGS`.

This bug does not affect Linux, where Claude stores auth credentials as plain files under `~/.claude/`.

**Fix:** `make_env()` now passes through macOS system identity variables from `os.environ` when present:

```python
for key in ("USER", "LOGNAME", "SHELL", "TMPDIR", "__CF_USER_TEXT_ENCODING", "XPC_FLAGS"):
    if key in os.environ:
        env[key] = os.environ[key]
```

These variables contain no secrets and are safe to pass to the subprocess.

**Files changed:** `main.py`, `docs/install-instructions.md`

---

## v1.1.4 �� 2026-04-19

### Fix: Stale session ID when copying installation from another host

**Symptom:** Bot responded with `*(no response)*` immediately after setup. Claude stderr contained: `No conversation found with session ID: <uuid>`.

**Root cause:** When the project directory is copied from an existing installation (e.g. via `scp` or `cp -r`), the `data/sessions.db` is included. This database contains Claude session IDs that are valid only on the originating host. On the new host, Claude cannot resume those sessions, outputs nothing, and TG2CLI returns `*(no response)*`.

**Fix:** After copying project files to a new host, always clear the sessions database before starting the bot for the first time:

```bash
python3 -c "
import sqlite3
con = sqlite3.connect('data/sessions.db')
con.execute('DELETE FROM sessions')
con.commit()
con.close()
"
```

Or simply delete the entire data directory and let TG2CLI recreate it fresh:

```bash
rm -rf data/
mkdir data/
```

This is now documented as a mandatory step in the install instructions.

**Files changed:** `docs/install-instructions.md`

---

## v1.1.3 — 2026-04-10

### Change: Telegram user identity enrichment

Both approved and rejected Telegram contacts now have their identity (first name, last name, @username) recorded in a new `users` SQLite table on every interaction. This enriches the rejected-user alert messages and the log explorer Security view.

**Alert messages** now include `Name: First Last (@username)` below the user ID.
**File log warnings** now include `name='First Last (@username)'`.
**Security view** shows resolved display names alongside numeric user IDs.

See `logexplorer/docs/patches.md` v1.0.3 for full implementation details.

**Files changed:** `db.py`, `main.py`, `logexplorer/db.py`, `logexplorer/static/app.js`, `logexplorer/static/style.css`, `logexplorer/SPEC.md`

---

## v1.1.2 — 2026-04-10

### Change: Log explorer Security view

Log explorer updated to surface `kind="rejected"` rows from bot v1.1.1.
See `logexplorer/docs/patches.md` v1.0.2 for full details.

**Files changed:** `logexplorer/db.py`, `logexplorer/routes/conversations.py`, `logexplorer/templates/index.html`, `logexplorer/static/app.js`, `logexplorer/static/style.css`, `logexplorer/SPEC.md`

---

## v1.1.1 — 2026-04-10

### Change: Rejected-user logging and alerting

Previously, messages from non-allowlisted Telegram IDs were silently discarded with no trace — no file log entry, no SQLite row, no notification to the operator.

A new `_handle_rejected(user_id, kind, content)` helper is now called in all 11 handlers immediately before the early `return`. It:

- Writes `WARNING rejected message from user_id=<id> kind=<kind>` to `data/tg2cli.log` on every attempt
- Inserts a `kind="rejected"` row into the SQLite `log` table on every attempt
- Sends a Telegram alert to all `ALLOWED_USER_IDS` (rate-limited to once per minute per unknown user ID via `_rejected_cooldown`)

Alert format:
```
⚠️ Rejected contact attempt

User ID: `123456789`
Type: text
Content: `hello there...`
```

Content is truncated to 200 characters. Backticks in the content are replaced with single quotes to prevent Markdown parse failures. The unapproved sender receives zero response in all cases.

**Files changed:** `main.py`, `docs/spec.md`

---

## v1.1.0 — 2026-04-10

### Change: SQLite WAL mode for concurrent read access

`PRAGMA journal_mode=WAL` added to `init_db()` in `db.py`. WAL mode allows the log
explorer process to read `sessions.db` at the same time as the bot writes to it, without
causing `database is locked` errors.

**Files changed:** `db.py`

---

### Change: Session ID now logged on inbound messages

Previously `message_handler` called `db.add_log` with no `session_id`, so all user
messages were stored with `session_id = NULL`. This made session grouping impossible in
the log explorer.

The inbound `add_log` call has been moved from `message_handler` into `process_message`,
where `session_id` has already been fetched from the database. All rows for a conversation
now share the same `session_id`.

**Effect on existing data:** Rows created before this patch retain `session_id = NULL`.
The log explorer handles this gracefully by grouping them under `_system`.

**Files changed:** `main.py`

---

### Change: Tool name included in approval/denial log content

Previously `approval_callback` logged only the `approval_id` UUID as the content of
approval and denial entries. This made it impossible for the log explorer to display which
tool was approved or denied.

An `approval_tools` dict (`approval_id → tool_name`) is now populated in `send_approval`
and consumed in `approval_callback`. The log content is now:

```
tool=Bash id=2406af2b-e9f5-4bb3-9606-7d23e28254cc
```

**Files changed:** `main.py`

---

## v1.0.9 — 2026-04-07

### Change: All uploads unified under `workspace/uploads/YYYY-MM-DD/`

Images and documents now share a single `workspace/uploads/YYYY-MM-DD/` structure. Previously images used `workspace/images/YYYY-MM-DD/` and documents were dumped flat into `workspace/`. Existing images moved to `workspace/uploads/2026-04-07/`.

**Files changed:** `main.py`, `docs/spec.md`, `docs/userguide.md`

---

## v1.0.8 — 2026-04-07

### Change: Images stored in `workspace/images/YYYY-MM-DD/` subfolders

Superseded by v1.0.9.

---

## v1.0.7 — 2026-04-07

### Fix: Image responses causing `❌ Internal error: Separator is not found, and chunk exceed the limit`

**Symptom:** Sending a photo crashed with an internal error instead of returning Claude's analysis.

**Root cause:** asyncio's `StreamReader` has a default line buffer limit of 64KB. When Claude processes an image, the `stream-json` output can contain a single line far exceeding this (image data embedded in the JSON). `readline()` raises `LimitOverrunError` which propagates as an unhandled `ValueError` through `process_message` to the worker.

The v1.0.7a fix attempt (broadening `_send_md`/`_edit_md` error handling) addressed the wrong layer — the error was in subprocess stdout reading, not Telegram message sending.

**Fix:** Pass `limit=10 * 1024 * 1024` (10MB) to `asyncio.create_subprocess_exec`. Python 3.11+ supports this parameter directly on the subprocess stdout `StreamReader`.

```python
proc = await asyncio.create_subprocess_exec(
    *cmd,
    ...
    limit=10 * 1024 * 1024,  # 10MB — default 64KB too small for image output
)
```

The `_send_md`/`_edit_md` fallback broadening from the first fix attempt is retained as a defensive improvement regardless.

**Files changed:** `main.py`

---

## v1.0.6 — 2026-04-07

### Change: Document and PDF support

The bot now accepts documents (PDFs, text files, code files, and any other file type Telegram delivers as a document). Files are downloaded to `workspace/` preserving the original filename (sanitised), and Claude is instructed to read them. Claude's `Read` tool natively supports PDFs and all text-based formats; binary formats it cannot parse will be reported as unreadable by Claude.

Captions attached to documents are passed as the user's instruction.

The non-text rejection message is updated to reflect that documents are now supported alongside text and images.

**Files changed:** `main.py`

---

## v1.0.5 — 2026-04-07

### Change: Image (photo) support

The bot now accepts photos sent via Telegram. When a photo is received:

1. The highest-resolution version is downloaded to `workspace/image_YYYYMMDD_HHMMSS.jpg`
2. A prompt is constructed telling Claude where the file is, including any caption the user attached
3. Claude uses its `Read` tool to view and analyse the image

Photos with captions work as expected — the caption is appended to the prompt as the user's question or instruction.

The non-text rejection message is updated to reflect that images are now supported: audio, video, documents, and other file types still return an unsupported notice.

**Files changed:** `main.py`

---

## v1.0.4 — 2026-04-07

### Change: Added `/help` command

Displays all available commands with a brief description of each, discoverable from within Telegram without consulting external documentation.

**Files changed:** `main.py`

---

### Change: Non-text message handler

Photos, files, voice messages, and other non-text content previously received no response. The bot now replies: "Text only — I can't process files, images, or other media."

**Files changed:** `main.py`

---

## v1.0.3 — 2026-04-07

### Change: Markdown rendering for Claude responses

Claude responses now render with Markdown formatting (bold, italic, code blocks, inline code). A `parse_mode="Markdown"` fallback pattern is used: if Telegram rejects the formatting due to malformed markdown in Claude's output, the message is automatically resent as plain text so content is never lost.

Two helpers added to `main.py`: `_send_md()` and `_edit_md()`. All response message sends and edits in `flush()` now go through these helpers.

**Files changed:** `main.py`

---

### Change: Systemd service template added to project

`tg2cli.service` added to the project root with `<homedir>` as a placeholder. Install instructions updated to reference this file directly rather than asking users to create it manually.

**Files changed:** `tg2cli.service` (new), `docs/install-instructions.md`

---

### Change: `.gitignore` added

Excludes `.env`, `.venv/`, `data/`, and Python cache files from version control.

**Files changed:** `.gitignore` (new)

---

## v1.0.2 — 2026-04-07

### Change: Replace ⏳ placeholder message with typing indicator

**Reason:** The egg-timer message sent on every user input was visually noisy. The native Telegram typing indicator (`...` animation in the chat) is cleaner and less intrusive.

**What changed:** Removed the initial `send_message("⏳")` placeholder. Instead, a background coroutine (`_typing_loop`) sends `ChatAction.TYPING` every 4 seconds to keep the indicator alive (Telegram's indicator expires after ~5 seconds). When the first chunk of real content arrives, the typing task is cancelled and the response is sent as a new message. Subsequent chunks edit that message as before.

**Behaviour differences:**
- No placeholder message appears when a message is sent
- Telegram shows its native typing animation (`...`) while Claude is working
- First response content arrives as a fresh message rather than an edit
- If Claude returns nothing, `*(no response)*` is sent as a new message (previously it edited the placeholder)

**Files changed:** `main.py`

```python
# Added
async def _typing_loop(chat_id: int):
    try:
        while True:
            await application.bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
            await asyncio.sleep(4)
    except asyncio.CancelledError:
        pass
```

---

## v1.0.1 — 2026-04-07

### Bug: Relative path to `claude_settings.json` caused settings file not found error

**Symptom:** Bot responded with `*(no response)*` to every message.

**Root cause:** `Path(__file__).parent` resolves relative to the process working directory, not the script's location. The claude subprocess was spawned with `cwd=workspace/`, so `--settings claude_settings.json` resolved to `/home/dot/TG2CLI/workspace/claude_settings.json`, which does not exist. Claude exited with:

```
Error: Settings file not found: claude_settings.json
```

**Fix:** Added `.resolve()` to force absolute path resolution on all `Path(__file__)` usages in `main.py`, `db.py`, and `logger.py`.

```python
# Before
CLAUDE_SETTINGS = str(Path(__file__).parent / "claude_settings.json")

# After
CLAUDE_SETTINGS = str(Path(__file__).resolve().parent / "claude_settings.json")
```

Files changed: `main.py`, `db.py`, `logger.py`

---

### Bug: `--output-format stream-json` requires `--verbose` in print mode

**Symptom:** Same `*(no response)*` symptom (masked by above bug; discovered when testing the fix).

**Root cause:** Claude Code 2.1.94 requires `--verbose` when combining `--print` (`-p`) with `--output-format stream-json`. Without it, claude exits with:

```
Error: When using --print, --output-format=stream-json requires --verbose
```

**Fix:** Added `--verbose` to the claude subprocess command in `process_message()`.

```python
# Before
cmd = [CLAUDE_BIN, "-p", text, "--output-format", "stream-json", "--settings", ...]

# After
cmd = [CLAUDE_BIN, "-p", text, "--output-format", "stream-json", "--verbose", "--settings", ...]
```

Files changed: `main.py`
