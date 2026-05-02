# TG2CLI Log Explorer — User Guide

## What is the Log Explorer?

The Log Explorer is a web interface for reviewing TG2CLI activity. It shows your full conversation history with Claude, permission approval events, TG2CLI errors, and a live feed of activity as it happens.

Access it from any device on your local network at:

```
http://192.168.50.251:8082
```

---

## The Four Views

Switch between views using the buttons in the top navigation bar. If there are unread errors or blocked contacts, a small count badge appears on the Errors or Security tab automatically.

### Conversations (default)

Shows your conversation history organised by session. A session is a continuous exchange with Claude — everything between one `/new` command and the next.

**Left sidebar** — sessions grouped by recency:
- **Today / Yesterday / This week / Older** — date buckets with a group label
- **System** — pinned at the bottom; holds events with no session (TG2CLI startup, etc.)

Each session entry shows the title (your first message) and a row of chips: date, message count, approval count (highlighted in blue if non-zero), and average approval response time.

**Thread header** — when a session is open, the header shows the title and a chip row with start time, end time, message count, approval count, and average response time.

**Thread panel** — the full conversation thread:
- Your messages appear on the right in blue
- Claude's responses appear on the left, rendered with full Markdown formatting
- Permission approval and denial events appear as centred pills showing the tool name and outcome
- System events appear as a full-width ruled divider with the event text centred between two lines

Click any session in the sidebar to load its thread.

### Errors

A full list of `ERROR` entries from the TG2CLI log, across all log rotation files. Ordered most recent first. The view header shows the total error count.

Each error entry shows:
- Timestamp
- Logger name badge (e.g. `tg2cli`, `tg2cli.permissions`)
- Error message summary
- Click to expand the full Python traceback

If there are no errors, the view confirms this.

### Live

A real-time feed of activity, pushed automatically without polling. New entries appear at the top as they happen.

Shows both:
- New conversation log entries (messages, approvals, system events)
- New TG2CLI log lines (including errors as they occur)

Each row is colour-coded by a left border:
- **Blue** — inbound message (user → bot)
- **Dim** — outbound message (bot → user)
- **Amber** — blocked contact attempt
- **Red** — log error

The green dot in the top left pulses while the connection is active. The browser reconnects automatically if the connection drops.

### Security

A table of Telegram user IDs that have contacted the bot but are not on the approved list. Shows at a glance who has tried to reach the bot and how often.

Columns: User ID · Name · Attempts · First seen · Last seen · Last message

Click any row to expand the full attempt history inline below it (scrollable, newest first). The view header shows the total count of blocked users.

---

## Search

The search box in the top-right of the navigation bar searches across all conversation content.

Type a word or phrase and either press Enter or wait for the results to appear automatically. Results show:
- Which session the match came from
- A snippet of the matching message
- The timestamp

Click any result to jump directly to that session in the Conversations view.

Press **Escape** or click **✕ Close** to dismiss the search results.

---

## Stats Strip

The thin bar below the navigation shows at a glance:
- **Sessions** — total session count (click to go to Conversations)
- **Msgs today** — messages sent today
- **Last active** — time since the last message
- **Errors** — error count, shown in red when non-zero (click to go to Errors view)
- **Blocked** — count of blocked contact attempts, shown in amber when non-zero (click to go to Security view)

The clickable chips are a quick shortcut to the relevant view. Stats refresh automatically every 30 seconds.

---

## Managing the Log Explorer from the Shell

```bash
logexplorer start      # start the web server
logexplorer stop       # stop the web server
logexplorer restart    # restart the web server
logexplorer status     # check if running
```

View live server logs:
```bash
journalctl --user -u tg2cli-web -f
```

The explorer starts automatically at boot and does not require you to be logged in
(systemd user lingering is enabled).

**On stop:** the server shuts down cleanly. Any open browser tabs will lose their live
feed connection and reconnect automatically when the server comes back up — no manual
page refresh needed.

**On restart:** same as stop then start. The Live view resets its baseline to the current
moment, so it will only show activity that happens after the restart. Conversation history
and the Errors view are unaffected — they read from the database and log files directly
each time you open them.

**Crash recovery:** if the server crashes unexpectedly, systemd restarts it automatically
within 5 seconds. A clean stop (via `logexplorer stop`) is not auto-restarted.

---

## Notes

**Session titles for old conversations** may show a Claude response instead of your message. This is a one-time data quality issue: before the v1.1.0 TG2CLI patch, inbound messages were stored without a session ID in the database. All new sessions will show your first message as the title.

**Timestamps** are displayed in your local browser time zone, regardless of the server's time zone.

**The viewer is read-only.** It cannot send messages, approve requests, or modify any data. It is a passive observer of TG2CLI activity.

**LAN only.** The explorer is accessible to any device on your local network. It has no authentication. Do not expose port 8082 to the internet.
