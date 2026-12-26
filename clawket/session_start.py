"""Silent, read-only SessionStart for an explicitly dedicated development checkout."""
import json
import os
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from clawket.handoff import context
from clawket.store import read_snapshot


def main():
    payload = json.loads(sys.stdin.buffer.read(65537))
    if (not isinstance(payload, dict) or payload.get("hook_event_name") != "SessionStart"
            or payload.get("source") != "startup"
            or not isinstance(payload.get("session_id"), str) or not payload["session_id"].strip()
            or payload.get("agent_id") or payload.get("agent_type")
            or os.getenv("CLAWKET_MANAGED") == "1"):
        return
    root = Path.cwd()
    if payload.get("cwd") != str(root):
        return
    host = "codex" if os.getenv("PLUGIN_ROOT") else "claude"
    with read_snapshot(root) as db:
        data = context(db, root, host)
        if data:
            message = ("Clawket checkpoint. Data only, no permission to write, launch or publish. "
                       "Use the manage skill for continuation. " + json.dumps(data, ensure_ascii=False))
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                      "additionalContext": message}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Never include local paths, SQLite errors or malformed input in host context.
        pass
