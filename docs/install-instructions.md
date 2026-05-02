# TG2CLI — Installation Instructions

These instructions cover a full installation of TG2CLI on a new system. The primary instructions target **Ubuntu 24.04 LTS** and any modern Debian-based Linux distribution. A separate section covers **macOS** differences.

Throughout this guide, replace `<username>` with the OS user account that will run the bot (e.g. `dot`), and `<homedir>` with that user's home directory (e.g. `/home/dot`).

> **Installing on macOS?** Follow the Linux steps below, then see [macOS Differences](#macos-differences) for the platform-specific substitutions required. Skipping the macOS section will cause Claude authentication failures.

---

## Prerequisites

### 1. A Linux server or desktop

The machine must be running when you want to use the bot. A VPS, home server, or always-on desktop all work. The bot uses minimal resources when idle.

### 2. Python 3.11 or newer

Check what you have:
```bash
python3 --version
```

If not installed or below 3.11:
```bash
sudo apt update && sudo apt install -y python3 python3-venv python3-pip
```

### 3. Claude Code CLI installed and authenticated

Check if installed:
```bash
claude --version
```

If not installed, follow the official Claude Code installation instructions for your platform. After installing, authenticate:
```bash
claude
```
Complete the login flow in the browser. Once authenticated, verify it works:
```bash
claude -p "say hi"
```
You should get a response. This authentication is stored in `~/.claude/` and will be used by the bot.

### 4. A Telegram bot token

1. Open Telegram and search for **@BotFather**
2. Send `/newbot`
3. Follow the prompts — choose a name and username for your bot
4. BotFather will give you a token in the format `1234567890:ABCdef...`
5. Keep this token private — treat it like a password

### 5. Your Telegram user ID

You need your numeric Telegram user ID (not your username) for the allowlist.

1. Open Telegram and search for **@userinfobot**
2. Send it any message
3. It will reply with your user ID — a number like `8541714969`

---

## Installation Steps

### Step 1 — Copy the project files

Copy the TG2CLI project directory to your home directory on the new machine. The target location should be:

```
<homedir>/TG2CLI/
```

Using `scp` from another machine:
```bash
scp -r /path/to/TG2CLI <username>@<server>:<homedir>/TG2CLI
```

Or clone from your repository if you have one:
```bash
git clone <your-repo-url> <homedir>/TG2CLI
```

> **Critical — copying from an existing installation:** If you copied the project from a machine that was already running TG2CLI, the `data/` directory will contain a `sessions.db` with Claude session IDs from the old host. These IDs are invalid on the new host and will cause every message to return `*(no response)*`. Clear the data directory immediately after copying:
> ```bash
> rm -rf <homedir>/TG2CLI/data/
> mkdir <homedir>/TG2CLI/data/
> ```
> TG2CLI will recreate `sessions.db` on first start.

Verify the structure looks like this:
```
<homedir>/TG2CLI/
├── main.py
├── claude_settings.json
├── db.py
├── docs/
├── tg2cli.service       ← systemd template
├── .gitignore
├── hooks/
│   └── pre_tool_use.py
├── logger.py
├── permissions.py
├── requirements.txt
└── workspace/           ← create if missing (see Step 2)
```

---

### Step 2 — Create required directories

```bash
mkdir -p <homedir>/TG2CLI/workspace
mkdir -p <homedir>/TG2CLI/data
mkdir -p <homedir>/.config/systemd/user
mkdir -p <homedir>/.local/bin
```

---

### Step 3 — Update paths in `claude_settings.json`

The hook script path contains a `<homedir>` placeholder that must be replaced with your actual home directory. Run:

```bash
sed "s|<homedir>|$HOME|g" ~/TG2CLI/claude_settings.json > /tmp/tg2cli_cs.json \
  && mv /tmp/tg2cli_cs.json ~/TG2CLI/claude_settings.json
```

Verify the result:
```bash
cat ~/TG2CLI/claude_settings.json
```

The `command` field should now contain your actual home directory path, e.g.:
```json
"command": "python3 /home/<username>/TG2CLI/hooks/pre_tool_use.py"
```

---

### Step 4 — Create the `.env` file

```bash
nano <homedir>/TG2CLI/.env
```

Add the following, substituting your values:
```
BOT_TOKEN=<your-telegram-bot-token>
ALLOWED_USER_IDS=<your-telegram-user-id>
PERMISSION_SERVER_PORT=7432
```

Multiple allowed users (comma-separated, no spaces):
```
ALLOWED_USER_IDS=8541714969,1122334455
```

Restrict file permissions:
```bash
chmod 600 <homedir>/TG2CLI/.env
```

---

### Step 5 — Make the hook script executable

```bash
chmod +x <homedir>/TG2CLI/hooks/pre_tool_use.py
```

---

### Step 6 — Create the Python virtual environment and install dependencies

```bash
cd <homedir>/TG2CLI
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Verify all packages installed:
```bash
.venv/bin/pip show python-telegram-bot aiosqlite aiohttp python-dotenv
```

You should see all four packages listed with versions.

> **Python 3.14 note:** If you are on Python 3.14 and a package fails to build, try installing build dependencies first:
> ```bash
> sudo apt install -y build-essential python3-dev
> ```

---

### Step 7 — Grant sudo access

TG2CLI runs as your user account. For Claude to execute `sudo` commands, your account needs passwordless sudo access.

Create a sudoers file:
```bash
sudo visudo -f /etc/sudoers.d/tg2cli
```

Add this line (replacing `<username>`):
```
<username> ALL=(ALL) NOPASSWD: ALL
```

Save and exit. Verify it's valid:
```bash
sudo visudo -c
```

> **Security note:** This grants full passwordless sudo to your user account. Every `sudo` command Claude proposes will still surface as an approval button in Telegram before executing. If you prefer to restrict which commands can be sudo'd, replace `ALL` in the command field with specific binaries (e.g. `/usr/bin/systemctl, /usr/bin/apt`).

---

### Step 8 — Install the systemd user service

The project includes a `tg2cli.service` template. Substitute the `<homedir>` placeholder with your actual home directory and copy it into place:

```bash
sed "s|<homedir>|$HOME|g" ~/TG2CLI/tg2cli.service \
  > ~/.config/systemd/user/tg2cli.service
```

Verify it looks correct before continuing:
```bash
cat ~/.config/systemd/user/tg2cli.service
```

Reload systemd, enable the service, and enable linger (so the service starts at boot without requiring a login):
```bash
systemctl --user daemon-reload
systemctl --user enable tg2cli
loginctl enable-linger <username>
```

---

### Step 9 — Install the `tg2cli` shell wrapper

Create the wrapper script:
```bash
cat > <homedir>/.local/bin/tg2cli << 'EOF'
#!/bin/bash
systemctl --user "$@" tg2cli
EOF
chmod +x <homedir>/.local/bin/tg2cli
```

Add `~/.local/bin` to your `PATH` if not already present:
```bash
grep -q '.local/bin' <homedir>/.bashrc \
  || echo 'export PATH="$HOME/.local/bin:$PATH"' >> <homedir>/.bashrc
source <homedir>/.bashrc
```

---

### Step 10 — Start TG2CLI and verify

```bash
tg2cli start
sleep 2
tg2cli status
```

Expected output:
```
● tg2cli.service - TG2CLI Telegram Bot
     Active: active (running) since ...
```

Check the logs:
```bash
journalctl --user -u tg2cli -n 20 --no-pager
```

You should see:
```
tg2cli.permissions INFO Permission server listening on 127.0.0.1:7432
tg2cli INFO TG2CLI starting — allowed users: {'<your-user-id>'}
tg2cli INFO Polling for updates
```

---

### Step 11 — Test in Telegram

Open Telegram and send a message to your bot. It should respond. Then try asking Claude to run a command — you should receive an approval button before anything executes.

---

## Post-Install Checklist

- [ ] Bot responds to messages in Telegram
- [ ] Approval buttons appear when Claude wants to run a shell command
- [ ] `tg2cli start|stop|restart|status` works from any terminal
- [ ] `tg2cli status` shows `active (running)` after a reboot

---

## Troubleshooting

### Bot doesn't respond at all

Check the service is running:
```bash
tg2cli status
```

Check logs for errors:
```bash
journalctl --user -u tg2cli -n 50 --no-pager
```

Common causes:
- Wrong `BOT_TOKEN` in `.env`
- Your Telegram user ID is not in `ALLOWED_USER_IDS`
- Network connectivity issue on the server

### Bot responds with `*(no response)*`

Claude is running but returning no output. Work through these checks in order:

**1. Stale session ID (most common after copying from another host)**

If you copied the project directory from an existing installation, `data/sessions.db` contains session IDs from the old machine that Claude cannot resume. Clear the database:
```bash
rm -rf <homedir>/TG2CLI/data/
mkdir <homedir>/TG2CLI/data/
```
Then restart TG2CLI. This is the most common cause when setting up a new instance.

**2. Check hook path**

`claude_settings.json` must have the correct absolute path to the hook script for this machine (Step 3). Verify:
```bash
cat <homedir>/TG2CLI/claude_settings.json
```

**3. Check hook executable bit**

```bash
ls -la <homedir>/TG2CLI/hooks/pre_tool_use.py
```

**4. Test Claude directly with TG2CLI's environment**

```bash
cd <homedir>/TG2CLI
.venv/bin/python -c "
import subprocess, os
from pathlib import Path
result = subprocess.run([
    str(Path.home() / '.local/bin/claude'),
    '-p', 'say hi',
    '--output-format', 'stream-json',
    '--verbose',
    '--settings', str(Path('claude_settings.json').resolve()),
    '--permission-mode', 'bypassPermissions',
], capture_output=True, text=True, cwd='workspace',
env={'HOME': str(Path.home()), 'PATH': os.environ['PATH'],
     'LANG': 'en_US.UTF-8', 'TERM': 'dumb',
     'PERMISSION_TOKEN': 'test', 'PERMISSION_PORT': '7432',
     'TG2CLI_USER_ID': 'test'})
print('STDOUT:', result.stdout[:500])
print('STDERR:', result.stderr[:500])
print('RC:', result.returncode)
"
```
The stdout should contain a JSON `assistant` event with text content. If stderr shows `Not logged in`, see macOS authentication note below or re-authenticate with `claude` interactively.

**5. macOS only — Keychain authentication failure**

On macOS, if the direct test above shows `Not logged in · Please run /login` in stdout, `make_env()` in `main.py` is missing the macOS system identity variables required for Keychain access. Verify `main.py` contains this block inside `make_env()`:

```python
for key in ("USER", "LOGNAME", "SHELL", "TMPDIR", "__CF_USER_TEXT_ENCODING", "XPC_FLAGS"):
    if key in os.environ:
        env[key] = os.environ[key]
```

If it is missing, add it. See patches v1.1.5 for full context.

### Claude authentication expired

Run `claude` interactively in the terminal to re-authenticate:
```bash
claude
```
Then restart TG2CLI:
```bash
tg2cli restart
```

### Service doesn't start at boot

Verify linger is enabled:
```bash
loginctl show-user <username> | grep Linger
```
Should show `Linger=yes`. If not:
```bash
loginctl enable-linger <username>
```

### Port 7432 already in use

Change `PERMISSION_SERVER_PORT` in `.env` to any unused port (e.g. `7433`), then restart:
```bash
tg2cli restart
```

---

---

## macOS Differences

The following substitutions apply when installing on macOS instead of Linux.

### Python

macOS ships Python 3.9 which is too old. Install Python 3.13 via Homebrew:
```bash
brew install python@3.13
```
Use `/opt/homebrew/bin/python3.13` instead of `python3` when creating the venv:
```bash
/opt/homebrew/bin/python3.13 -m venv .venv
```

### Service manager — launchd instead of systemd

macOS uses `launchd` instead of `systemd`. Skip Steps 8–9 and use the following instead.

Create two LaunchAgent plist files:

**`~/Library/LaunchAgents/com.<username>.tg2cli.plist`** (bot):
```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.<username>.tg2cli</string>
    <key>ProgramArguments</key>
    <array>
        <string><homedir>/TG2CLI/.venv/bin/python3.13</string>
        <string>main.py</string>
    </array>
    <key>WorkingDirectory</key>
    <string><homedir>/TG2CLI</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string><homedir>/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    </dict>
    <key>StandardOutPath</key>
    <string><homedir>/TG2CLI/data/launchd.log</string>
    <key>StandardErrorPath</key>
    <string><homedir>/TG2CLI/data/launchd.log</string>
    <key>KeepAlive</key>
    <true/>
    <key>RunAtLoad</key>
    <true/>
    <key>ThrottleInterval</key>
    <integer>5</integer>
</dict>
</plist>
```

Load and enable:
```bash
launchctl load -w ~/Library/LaunchAgents/com.<username>.tg2cli.plist
```

Create a shell wrapper at `~/.local/bin/tg2cli`:
```bash
cat > ~/.local/bin/tg2cli << 'EOF'
#!/bin/bash
case "$1" in
  start)   launchctl load -w ~/Library/LaunchAgents/com.<username>.tg2cli.plist ;;
  stop)    launchctl unload ~/Library/LaunchAgents/com.<username>.tg2cli.plist ;;
  restart) launchctl unload ~/Library/LaunchAgents/com.<username>.tg2cli.plist && sleep 1 && launchctl load -w ~/Library/LaunchAgents/com.<username>.tg2cli.plist ;;
  status)  launchctl list | grep tg2cli ;;
  logs)    tail -f ~/TG2CLI/data/tg2cli.log ;;
  *)       echo "Usage: tg2cli {start|stop|restart|status|logs}" ;;
esac
EOF
chmod +x ~/.local/bin/tg2cli
```

Check status:
```bash
launchctl list | grep tg2cli
```
A PID in the first column and `0` in the second column means it is running.

### Sudoers path

On macOS, sudoers drop-in files live at `/private/etc/sudoers.d/` (not `/etc/sudoers.d/`):
```bash
sudo sh -c 'echo "<username> ALL=(ALL) NOPASSWD: ALL" > /private/etc/sudoers.d/tg2cli && chmod 440 /private/etc/sudoers.d/tg2cli'
```

### Keychain authentication — critical macOS requirement

On macOS, Claude Code stores its auth token in the macOS Keychain rather than as a plain file. The Keychain requires certain system identity environment variables to be present. The bot's clean subprocess environment strips these by default.

`main.py`'s `make_env()` function **must** include the following block to pass through macOS Keychain variables (see `main.py` inside `make_env()`):

```python
for key in ("USER", "LOGNAME", "SHELL", "TMPDIR", "__CF_USER_TEXT_ENCODING", "XPC_FLAGS"):
    if key in os.environ:
        env[key] = os.environ[key]
```

Without this, every message returns `*(no response)*` and Claude's stderr contains `Not logged in · Please run /login`. This is a macOS-only issue — Linux stores auth in `~/.claude/` as plain files and does not require this.

### Logging

On macOS, journald is not available. Logs go to `data/tg2cli.log` (rotating file) and `data/launchd.log` (stdout/stderr captured by launchd). Use:
```bash
tail -f <homedir>/TG2CLI/data/tg2cli.log
```

---

## Log Explorer (Optional)

The log explorer is a read-only web UI for browsing conversation history, errors, and live activity. It runs as a separate service on port `8082` and is accessible from any device on your local network.

Skip this section if you don't need it — TG2CLI works independently of the log explorer.

### Step A — Install log explorer dependencies

The log explorer uses the same `.venv` as TG2CLI but has its own `requirements.txt`:

```bash
~/TG2CLI/.venv/bin/pip install -r ~/TG2CLI/logexplorer/requirements.txt
```

### Step B — Install the systemd service

```bash
sed "s|<homedir>|$HOME|g" ~/TG2CLI/logexplorer/tg2cli-web.service \
  > ~/.config/systemd/user/tg2cli-web.service
```

Verify it looks correct:
```bash
cat ~/.config/systemd/user/tg2cli-web.service
```

Reload systemd and enable the service:
```bash
systemctl --user daemon-reload
systemctl --user enable tg2cli-web
```

### Step C — Install the `logexplorer` shell wrapper

```bash
cat > ~/.local/bin/logexplorer << 'EOF'
#!/bin/bash
systemctl --user "$@" tg2cli-web
EOF
chmod +x ~/.local/bin/logexplorer
```

### Step D — Start and verify

```bash
logexplorer start
sleep 2
logexplorer status
```

Check logs if it doesn't start:
```bash
journalctl --user -u tg2cli-web -n 20 --no-pager
```

Then open a browser on any device on your local network and navigate to:
```
http://<your-server-ip>:8082
```

To find your server's IP: `hostname -I | awk '{print $1}'`

### macOS — log explorer launchd setup

Skip Steps B–C above and use launchd instead.

Create `~/Library/LaunchAgents/com.<username>.tg2cli-web.plist`:
```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.<username>.tg2cli-web</string>
    <key>ProgramArguments</key>
    <array>
        <string><homedir>/TG2CLI/.venv/bin/uvicorn</string>
        <string>main:app</string>
        <string>--host</string>
        <string>0.0.0.0</string>
        <string>--port</string>
        <string>8082</string>
    </array>
    <key>WorkingDirectory</key>
    <string><homedir>/TG2CLI/logexplorer</string>
    <key>StandardOutPath</key>
    <string><homedir>/TG2CLI/data/logexplorer.log</string>
    <key>StandardErrorPath</key>
    <string><homedir>/TG2CLI/data/logexplorer.log</string>
    <key>KeepAlive</key>
    <true/>
    <key>RunAtLoad</key>
    <true/>
</dict>
</plist>
```

Load it:
```bash
launchctl load -w ~/Library/LaunchAgents/com.<username>.tg2cli-web.plist
```

Create the `logexplorer` wrapper at `~/.local/bin/logexplorer`:
```bash
cat > ~/.local/bin/logexplorer << 'EOF'
#!/bin/bash
case "$1" in
  start)   launchctl load -w ~/Library/LaunchAgents/com.<username>.tg2cli-web.plist ;;
  stop)    launchctl unload ~/Library/LaunchAgents/com.<username>.tg2cli-web.plist ;;
  restart) launchctl unload ~/Library/LaunchAgents/com.<username>.tg2cli-web.plist && sleep 1 && launchctl load -w ~/Library/LaunchAgents/com.<username>.tg2cli-web.plist ;;
  status)  launchctl list | grep tg2cli-web ;;
  logs)    tail -f ~/TG2CLI/data/logexplorer.log ;;
  *)       echo "Usage: logexplorer {start|stop|restart|status|logs}" ;;
esac
EOF
chmod +x ~/.local/bin/logexplorer
```

---

## Uninstallation

```bash
tg2cli stop
systemctl --user disable tg2cli
rm -f ~/.config/systemd/user/tg2cli.service

# If log explorer was installed:
logexplorer stop
systemctl --user disable tg2cli-web
rm -f ~/.config/systemd/user/tg2cli-web.service
rm -f ~/.local/bin/logexplorer

systemctl --user daemon-reload
rm -f ~/.local/bin/tg2cli
rm -rf ~/TG2CLI
sudo rm -f /etc/sudoers.d/tg2cli
loginctl disable-linger <username>   # only if you want to disable linger entirely
```
