import argparse
import json
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from .plan import digest, load
from .runner import run
from .store import connect, control, latest


def main():
    os.umask(0o077)
    if os.environ.get("CLAWKET_MANAGED") == "1":
        raise ValueError("managed children cannot control Clawket")
    parser = argparse.ArgumentParser(prog="python3 -m clawket")
    commands = parser.add_subparsers(dest="mode", required=True)
    for mode in ("plan", "run", "resume", "review"):
        command = commands.add_parser(mode)
        command.add_argument("task", type=Path)
        if mode != "plan":
            command.add_argument("--approve", required=True, help="digest shown by plan")
        if mode in ("run", "resume"):
            command.add_argument("--terminal", choices=("cmux",),
                                 help="start in a new unfocused cmux workspace")
    for mode in ("status", "cancel", "recover"):
        command = commands.add_parser(mode)
        command.add_argument("root", type=Path)
        if mode != "status":
            command.add_argument("job_id")
        if mode == "recover":
            command.add_argument("--confirm-stopped", action="store_true")
    args = parser.parse_args()
    if hasattr(args, "task"):
        plan = load(args.task)
        if args.mode == "plan":
            print(json.dumps({"task": plan.task, "root": str(plan.root),
                              "files": {p: digest(s) for p, s in plan.files.items()},
                              "trusted_checks": {p: digest(s) for p, s in plan.scripts.items()},
                              "approval": plan.approval}, indent=2))
            return
        if args.approve != plan.approval:
            raise ValueError("approval does not match current plan")
        if getattr(args, "terminal", None):
            from .terminal import launch
            print(json.dumps(launch(plan, args.mode)))
            return
        with closing(connect(*plan.projects)) as db:
            print(run(db, plan, args.mode))
        return
    root = args.root.resolve(strict=True)
    with closing(connect(root)) as db:
        if args.mode == "status":
            row = latest(db, root)
            if not row:
                print("no managed task")
                return
            events = [dict(e, detail=json.loads(e["detail"])) for e in db.execute(
                "SELECT * FROM events WHERE job=? ORDER BY rowid", (row["id"],))]
            counts = [e["detail"] for e in events if e["action"] == "usage"]
            totals = {name: sum(u[name] for u in counts if name in u)
                      for name in ("input", "cached", "output") if any(name in u for u in counts)}
            print(json.dumps(dict(row, reported_usage=totals, events=events), indent=2))
        else:
            print(control(db, root, args.mode, args.job_id, confirmed=getattr(args, "confirm_stopped", False)))


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    signal.signal(signal.SIGHUP, signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("interrupted; inspect status before resuming")
    except (ValueError, KeyError, OSError, sqlite3.Error, SyntaxError, subprocess.SubprocessError) as exc:
        sys.exit(f"Clawket stopped: {exc}. Inspect status before retrying.")
