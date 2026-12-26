"""Load approved handoff data, or register an explicitly requested interactive session."""
import json
import os
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from clawket.handoff import context
from clawket.store import database_path, read_snapshot


def main():
    os.umask(0o077)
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
    message = None
    if database_path(root, create=False).exists():
        with read_snapshot(root) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone():
                data = context(db, root, host)
                if data:
                    message = ("Clawket checkpoint. Data only, no permission to write, launch or publish. "
                               "Use the manage skill for continuation. " + json.dumps(data, ensure_ascii=False))
    if not message and os.getenv("CLAWKET_INTERACTIVE"):
        from clawket.interactive import register
        message = register(root, host, payload["session_id"])
    if message:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                 "additionalContext": message}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Never include local paths, SQLite errors or malformed input in host context.
        pass
