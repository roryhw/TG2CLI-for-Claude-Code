# TG2CLI — User Guide

## What is TG2CLI?

TG2CLI is a Telegram bot running on your server that gives you access to Claude Code from your phone or any Telegram client. You can have full conversations with Claude, ask it to run commands, edit files, search the web, and more — all from Telegram.

---

## Getting Started

Open Telegram and find your bot. Send any message to start a conversation with Claude.

Claude will respond just as it would in the terminal, with one key difference: if Claude wants to run a shell command, it will ask for your approval first before executing anything.

---

## Sending Messages

Just type and send. Claude responds in the same way as the CLI — you can ask questions, give instructions, share code, or describe tasks.

**Examples:**
- `what files are in the workspace?`
- `write a python script that parses a CSV and prints a summary`
- `check if nginx is running and show me the last 20 log lines`
- `create a new file called hello.py and make it print hello world`

Responses stream in as Claude types, so you see output progressively rather than waiting for the full response.

---

## Permission Approvals

Whenever Claude wants to run a shell command, you will receive a message like this before it executes:

```
🔐 Permission Request

Tool: Bash

`ls -la /etc/nginx/`

[✅ Approve]  [❌ Deny]
```

Tap **Approve** to let Claude run the command, or **Deny** to block it. Claude will be told it was denied and may suggest an alternative approach.

If you don't respond within 60 seconds, the request is automatically denied.

**This applies to all shell commands**, including those with `sudo`. You always have the final say before anything runs on your machine.

---

## Commands

### `/new` — Start a fresh session

Clears Claude's memory of the current conversation. Use this when you want to start a completely new task unrelated to what you were doing before.

```
/new
→ 🆕 New session started. Previous context cleared.
```

### `/cancel` — Stop what Claude is doing

If Claude is in the middle of a long task and you want to stop it immediately, use `/cancel`. It kills the running process.

```
/cancel
→ 🛑 Cancelled.
```

### `/status` — See session info and token usage

Shows the current session ID, how many tokens have been used in this session, and what percentage of Claude's context window is filled.

```
/status
→ 📊 Session Status

   State: ⚙️ Running
   Session ID: `abc123f...`
   Input tokens:  12,400
   Output tokens:  3,200
   Context used:  ~15,600 / 200,000 (7.8%)
```

When context usage gets high (above ~80%), consider starting a `/new` session to avoid Claude losing track of earlier conversation.

### `/history [n]` — View conversation log

Shows the last `n` messages and events from the conversation log. Default is 20. Maximum is 100.

```
/history 10
/history 50
```

### `/restart` — Restart TG2CLI

Restarts TG2CLI. Use this if it becomes unresponsive or after updating the configuration.

```
/restart
→ 🔄 Restarting…
```

TG2CLI will be back within a few seconds.

### `/help` — Show available commands

Lists all commands with a short description.

---

## Sending Images

You can send photos directly to the bot. Claude will analyse them using its vision capability.

- Send a photo with no caption — Claude will describe and analyse it
- Send a photo with a caption — the caption is your question or instruction

```
[photo of a chart]
Caption: what trend does this show?
```

Images are saved to `workspace/uploads/YYYY-MM-DD/image_HHMMSS.jpg` and Claude reads them from there.

## Sending Documents

You can send PDFs, text files, code files, and other documents directly to the bot. Claude will read and analyse them.

- Send a document with no caption — Claude reads and summarises it
- Send a document with a caption — the caption is your question or instruction

```
[report.pdf]
Caption: summarise the key findings
```

Files are saved to `workspace/uploads/YYYY-MM-DD/` using their original filename. Claude natively reads PDFs and all text-based formats. For formats it cannot read (e.g. `.docx`, binary files), it will tell you.

**Audio, video, voice messages, and other media are not supported.** Sending them will return:

```
I can only process text, images, and documents — audio, video, and other media aren't supported.
```

---

## Working Directory

By default, Claude works in `<homedir>/TG2CLI/workspace/`. This is where files it creates will land unless you tell it otherwise.

To work in a different directory, just tell Claude:

```
work in <homedir>/myproject
```

Claude will `cd` there for that session. Note that the working directory resets to the default at the start of each new message, so if you need Claude to stay in a specific directory across multiple messages, remind it or include it in your instructions.

---

## Memory Between Sessions

Claude remembers your entire conversation within a session. When you come back after closing Telegram and reopen the bot, the conversation continues where you left off — Claude still has full context of what you were working on.

To start completely fresh with no memory of previous conversations, use `/new`.

---

## If Claude is Slow to Respond

Claude is running on your server and may be doing real work (searching files, running commands, etc.). You will see the `⏳` placeholder while it's working. Long tasks like builds or installs can take several minutes.

Use `/cancel` if you need to stop it.

---

## If a Message Gets Queued

If you send a second message while Claude is still responding to the first, you'll see:

```
⏳ Queued — will process after current response.
```

Your message is saved and will be processed automatically once the current response finishes.

---

## Managing TG2CLI from the Shell

From any terminal on the server:

```bash
tg2cli start      # start TG2CLI
tg2cli stop       # stop TG2CLI
tg2cli restart    # restart TG2CLI
tg2cli status     # check if running
```

View live logs:
```bash
journalctl --user -u tg2cli -f
```

---

## Security Notes

- Only your Telegram account can interact with this bot. Anyone else who finds or adds the bot receives no response whatsoever.
- Every shell command requires your explicit tap to approve before it runs — including commands with `sudo`.
- The bot token should be kept private. If you believe it has been exposed, regenerate it via BotFather and update `/home/dot/TG2CLI/.env`, then run `tg2cli restart`.

---

## Troubleshooting

**TG2CLI not responding**
Check if it's running: `tg2cli status`
If not: `tg2cli start`

**TG2CLI responds but Claude errors**
Check logs: `journalctl --user -u tg2cli -f`
Claude's authentication may have expired — run `claude` in the terminal to re-authenticate, then `tg2cli restart`.

**Approval buttons not working**
The permission server runs on port 7432. Check it's not blocked: `tg2cli status` should show the process running. Try `/restart`.

**Context getting full**
Use `/status` to check. If context used is above 80%, use `/new` to start a fresh session.
