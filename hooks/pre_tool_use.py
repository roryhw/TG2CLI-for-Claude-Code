#!/usr/bin/env python3
"""
Claude Code PreToolUse hook for TG2CLI.

Receives tool call info on stdin, forwards to the TG2CLI permission server,
and exits 0 (allow) or 2 (block) based on the user's Telegram response.

Uses only stdlib — no venv required.
"""
import json
import os
import sys
import urllib.error
import urllib.request


def main():
    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError) as e:
        print(f"tg2cli hook: failed to parse stdin: {e}", file=sys.stderr)
        sys.exit(0)  # Don't block claude on hook parse errors

    token = os.environ.get("PERMISSION_TOKEN", "")
    port = os.environ.get("PERMISSION_PORT", "")
    user_id = os.environ.get("TG2CLI_USER_ID", "")

    if not token or not port or not user_id:
        # Not running under TG2CLI — allow transparently
        sys.exit(0)

    payload = json.dumps({
        "tool_name": data.get("tool_name", ""),
        "tool_input": data.get("tool_input", {}),
        "user_id": user_id,
    }).encode()

    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/ask",
        data=payload,
        headers={
            "X-Permission-Token": token,
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        # Timeout slightly longer than server's 60s wait
        with urllib.request.urlopen(req, timeout=70) as resp:
            result = json.loads(resp.read())
            if result.get("approved"):
                sys.exit(0)
            else:
                print("tg2cli: denied by user via Telegram.", file=sys.stderr)
                sys.exit(2)
    except urllib.error.HTTPError as e:
        print(f"tg2cli hook: permission server HTTP {e.code}", file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        print(f"tg2cli hook: permission server error: {e}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
