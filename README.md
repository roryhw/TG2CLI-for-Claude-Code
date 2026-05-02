# TG2CLI

A Telegram bot that gives you full access to [Claude Code](https://docs.anthropic.com/en/docs/claude-code) from your phone. Run on your own server — send messages via Telegram, Claude responds and executes tasks, and every shell command it wants to run requires your explicit tap to approve before anything happens.

---

## What it does

You send a message to your private Telegram bot. TG2CLI passes it to the Claude Code CLI running on your server, streams the response back to Telegram as Claude types, and surfaces any shell command approvals as inline buttons before they execute. Sessions persist across messages — Claude remembers the full conversation until you start a new one.

You can send text, images, and documents (PDFs, code files, etc.). Claude handles them natively.

---

## How it works

```
Telegram  →  main.py  →  claude CLI subprocess (stream-json)
                              ↓ PreToolUse hook (any Bash command)
                         permissions.py  →  Telegram approval buttons
                              ↓ user taps Approve / Deny
                         claude proceeds or aborts
```

- `main.py` — Telegram bot, per-user async queues, response streaming
- `permissions.py` — localhost HTTP server (port 7432) that holds the hook open until you respond
- `hooks/pre_tool_use.py` — Claude Code `PreToolUse` hook; called before every shell command
- `logexplorer/` — optional read-only web UI for conversation history, logs, and live activity

---

## Features

- **Full Claude Code conversations** from Telegram — same capability as the CLI
- **Permission approvals** — every `Bash` tool call gets an ✅ / ❌ button before execution; auto-denied after 60 seconds if unanswered
- **Session continuity** — Claude resumes the same conversation across messages via `--resume`; `/new` clears it
- **Streaming responses** — edits the Telegram message as Claude types, throttled to Telegram's rate limits
- **Image and document support** — send photos or files with an optional caption as your instruction
- **Message queue** — if you send while Claude is working, your message is queued and processed next
- **Rejected-user alerting** — any unknown Telegram user ID that contacts the bot triggers a Telegram alert to you; they receive no response whatsoever
- **`/cancel`** — kills the running Claude subprocess immediately
- **`/status`** — shows current session ID, token usage, and context window percentage
- **Log Explorer** (optional) — dark-themed web UI at port 8082 with conversation browser, error viewer, live feed, and security table

---

## Prerequisites

- A Linux or macOS server (always-on — VPS, home server, or desktop)
- Python 3.11 or newer
- [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) installed and authenticated (`claude -p "say hi"` should work)
- A Telegram bot token from [@BotFather](https://t.me/BotFather)
- Your numeric Telegram user ID (get it from [@userinfobot](https://t.me/userinfobot))

---

## Quick start

Full step-by-step instructions are in [`docs/install-instructions.md`](docs/install-instructions.md). The short version:

```bash
# 1. Clone
git clone <repo-url> ~/TG2CLI
cd ~/TG2CLI

# 2. Substitute your home directory into the config files
sed "s|<homedir>|$HOME|g" claude_settings.json > /tmp/cs.json && mv /tmp/cs.json claude_settings.json

# 3. Create .env
cp .env.example .env
nano .env   # set BOT_TOKEN and ALLOWED_USER_IDS

# 4. Install dependencies
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 5. Make the hook executable
chmod +x hooks/pre_tool_use.py

# 6. Install and start the systemd service (Linux)
sed "s|<homedir>|$HOME|g" tg2cli.service > ~/.config/systemd/user/tg2cli.service
systemctl --user daemon-reload && systemctl --user enable --now tg2cli
```

See the install guide for the shell wrapper (`tg2cli start|stop|restart|status`), macOS launchd setup, sudo configuration, and the optional log explorer.

---

## Commands

| Command | Action |
|---|---|
| `/new` | Clear session and start fresh |
| `/cancel` | Kill the running task immediately |
| `/status` | Session ID, token usage, context % |
| `/history [n]` | Last n log entries (default 20, max 100) |
| `/restart` | Restart TG2CLI |
| `/help` | List commands |

---

## Security

- **Allowlist only.** Only Telegram user IDs listed in `ALLOWED_USER_IDS` get any response. Everyone else is silently ignored.
- **Approval required for every shell command.** Claude cannot run bash without an inline button tap from you. Auto-denied after 60 seconds.
- **Subprocess isolation.** Claude runs in a clean environment — no inherited secrets from the parent process.
- **LAN-only log explorer.** The web UI has no authentication. Do not expose port 8082 to the internet.
- **Keep `.env` private.** It contains your bot token. The file is gitignored.

---

## Documentation

| File | Contents |
|---|---|
| [`docs/install-instructions.md`](docs/install-instructions.md) | Full installation guide — Linux and macOS |
| [`docs/userguide.md`](docs/userguide.md) | How to use TG2CLI from Telegram |
| [`docs/spec.md`](docs/spec.md) | Full technical specification |
| [`docs/documentation.md`](docs/documentation.md) | Code-level reference |
| [`logexplorer/docs/userguide.md`](logexplorer/docs/userguide.md) | Log explorer user guide |
