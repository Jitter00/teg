#!/usr/bin/env python3
"""
Claude Code hooks for teg's MCP tools. Standard library only: runs with the system python3.

  teg_hook.py confirm   PreToolUse on remove_*: always ask the user, naming what will be deleted.
  teg_hook.py audit     PostToolUse on changing tools: append one JSON line per call to
                        $XDG_STATE_HOME/teg/audit.log (default ~/.local/state/teg/audit.log).

Reads the hook event as JSON on stdin; never blocks a tool because of its own failure.
"""

import json
import os
import sys
import time
from pathlib import Path

PREFIX = "mcp__plugin_teg_teg__"


def confirm(event):
    tool = event.get("tool_name", "").removeprefix(PREFIX)
    args = event.get("tool_input") or {}
    if tool == "remove_vm":
        names = ", ".join(str(n) for n in args.get("names") or []) or "(none)"
        what = f"power off and permanently delete VM(s) {names} and their disks"
    else:
        what = f"delete lab network {args.get('name', '?')}"
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": f"teg: this will {what}. This can't be undone.",
        }
    }


def audit(event):
    response = event.get("tool_response")
    record = {
        "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "tool": event.get("tool_name", "").removeprefix(PREFIX),
        "input": event.get("tool_input"),
        "error": bool(isinstance(response, dict) and response.get("isError")),
        "session": event.get("session_id"),
        "cwd": event.get("cwd"),
    }
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    log = state / "teg" / "audit.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a") as f:
        f.write(json.dumps(record) + "\n")
    return None


def main(argv):
    try:
        event = json.load(sys.stdin)
        output = {"confirm": confirm, "audit": audit}[argv[1]](event)
    except Exception as e:  # a broken hook must not break the session
        print(f"teg hook: {e}", file=sys.stderr)
        return 0
    if output:
        print(json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
