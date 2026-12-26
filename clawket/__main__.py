import argparse
import json
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from .bridge import plugin_version
from .delegation import authorize, load_grant, projects, register, revoke
from .handoff import bind, detail, restore
from .history import history
from .plan import digest, load
from .recovery import resolve
from .report import usage
from .runner import run
from .store import connect, control, latest, read_snapshot


def main():
    os.umask(0o077)
    if os.environ.get("CLAWKET_MANAGED") == "1":
        raise ValueError("managed children cannot control Clawket")
    parser = argparse.ArgumentParser(prog="python3 -m clawket")
    parser.add_argument("--version", action="version", version="Clawket " + plugin_version())
    commands = parser.add_subparsers(dest="mode", required=True)
    listing = commands.add_parser("history", help="show local managed jobs, newest first")
    listing.add_argument("root", type=Path, nargs="?", help="project directory, defaults to the current directory")
    listing.add_argument("--all", action="store_true", help="include every project sharing this database")
    listing.add_argument("--limit", type=int, default=10, help="number of jobs to list (1 to 100)")
    select = listing.add_mutually_exclusive_group()
    select.add_argument("--before", metavar="JOB_ID", help="continue with older jobs in the same selection")
    select.add_argument("--job", metavar="JOB_ID", help="show one job with milestones and per-session usage")
    command = commands.add_parser("handoff", help="inspect stored progress and worktree links")
    command.add_argument("job_id")
    command = commands.add_parser("bind", help="record the current PR or bind the next worktree")
    command.add_argument("job_id")
    command.add_argument("root", type=Path, nargs="?")
    command.add_argument("--binding", type=int, required=True)
    command.add_argument("--pr", type=int, help="PR number for the outgoing worktree")
    for mode in ("plan", "run", "resume", "review"):
        command = commands.add_parser(mode)
        if mode == "run":
            command.add_argument("task", type=Path)
        else:
            source = command.add_mutually_exclusive_group(required=True)
            source.add_argument("task", type=Path, nargs="?")
            source.add_argument("--job", help="load approved instructions and checks from SQLite")
        if mode == "review":
            command.add_argument("--approve", required=True, help="digest shown by plan")
        if mode in ("run", "resume"):
            consent = command.add_mutually_exclusive_group(required=True)
            consent.add_argument("--approve", help="digest shown by plan")
            consent.add_argument("--delegated", metavar="ID", help="start within a registered delegation")
            command.add_argument("--terminal", choices=("cmux",),
                                 help="start in a new unfocused cmux workspace")
    command = commands.add_parser("delegate", help="approve bounded tasks in advance")
    command.add_argument("grant", type=Path)
    command.add_argument("--approve", help="omit to preview the delegation")
    command = commands.add_parser("revoke", help="stop further starts under a delegation")
    command.add_argument("root", type=Path)
    command.add_argument("delegation")
    for mode in ("status", "cancel", "recover", "resolve"):
        command = commands.add_parser(mode)
        command.add_argument("root", type=Path)
        if mode != "status":
            command.add_argument("job_id")
        else:
            view = command.add_mutually_exclusive_group()
            view.add_argument("--brief", action="store_true", help="omit the event log and paths")
            view.add_argument("--sessions", action="store_true", help="show usage per model dispatch")
        if mode == "recover":
            command.add_argument("--confirm-stopped", action="store_true")
        if mode == "resolve":
            choice = command.add_mutually_exclusive_group(required=True)
            choice.add_argument("--restore", action="store_true", help="undo matching writes from approved backup")
            choice.add_argument("--keep", action="store_true", help="keep the current tree and close this job")
            command.add_argument("--approve", help="omit to preview the resolution")
    args = parser.parse_args()
    if args.mode == "history":
        if args.all and args.root is not None:
            listing.error("choose a project or --all")
        root = None if args.all else (args.root or Path.cwd()).resolve()
        print(json.dumps(history(root, limit=args.limit, before=args.before, job=args.job),
                         ensure_ascii=False, indent=2))
        return
    if args.mode == "delegate":
        grant = load_grant(args.grant)
        if not args.approve:
            print(json.dumps({"delegation": grant, "approval": digest(grant)}, ensure_ascii=False, indent=2))
            return
        with closing(connect(*projects(grant))) as db:
            print(json.dumps({"delegated": register(db, grant, args.approve)}))
        return
    if args.mode in ("handoff", "bind"):
        if args.mode == "handoff":
            with read_snapshot() as db:
                result = detail(db, args.job_id)
        else:
            with closing(connect()) as db:
                result = bind(db, args.job_id, args.binding, args.root, args.pr)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if hasattr(args, "task"):
        if args.task:
            plan = load(args.task)
        else:
            with read_snapshot() as db:
                plan = restore(db, args.job)
        if args.mode == "plan":
            print(json.dumps({"task": plan.task, "root": str(plan.root),
                              "files": {p: digest(s) for p, s in plan.files.items()},
                              "trusted_checks": {p: digest(s) for p, s in plan.scripts.items()},
                              "worktree": plan.tree, "approval": plan.approval}, indent=2))
            return
        delegated = getattr(args, "delegated", None)
        if delegated:
            with closing(connect(*plan.projects)) as db:
                authorize(db, plan, delegated, spend=False)
        elif args.approve != plan.approval:
            raise ValueError("approval does not match current plan")
        if getattr(args, "terminal", None):
            from .terminal import launch
            print(json.dumps(launch(plan, args.mode, delegated)))
            return
        with closing(connect(*plan.projects)) as db:
            print(run(db, plan, args.mode, delegated=delegated))
        return
    root = args.root.resolve(strict=True)
    with closing(connect(root)) as db:
        if args.mode == "status":
            db.execute("BEGIN")
            row = latest(db, root)
            if not row:
                print("no managed task")
                return
            print(json.dumps(usage(db, row, brief=args.brief, sessions=args.sessions), indent=2))
        elif args.mode == "revoke":
            print(revoke(db, root, args.delegation))
        elif args.mode == "resolve":
            result = resolve(db, root, args.job_id, "restore" if args.restore else "keep", args.approve)
            print(json.dumps(result, indent=2))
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
