"""Trusted local supervisor. Only the parent can publish a verified proposal."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import hosts
from .plan import digest, prompt, proposal
from .scope import apply_changes
from .workspace import Workspace
from .store import alive, claim, transaction


def group_exited(pid):
    until = time.monotonic() + 2
    while alive(-pid):
        if time.monotonic() >= until:
            return False
        time.sleep(0.05)
    return True


def stop_group(proc):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if not alive(-proc.pid):
            break
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            break
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            continue
    proc.wait(timeout=2)


def invoke(job, plan, argv, data, *, agent, workspace=None, nested=False):
    # Never give a child the project as cwd or place task data on its command line.
    with tempfile.TemporaryDirectory(prefix="clawket-") as tmp, tempfile.TemporaryFile() as output:
        if any(Path(tmp).resolve().is_relative_to(base) for base in plan.projects):
            raise ValueError("temporary storage must be outside the project")
        env = dict(os.environ, CLAWKET_MANAGED="1", PWD=tmp) if agent else {"LANG": "C"}
        folder = None
        if agent:
            if workspace:
                folder = Path(tmp) / "channel"
                folder.mkdir(mode=0o700)
                env["ENABLE_TOOL_SEARCH"] = "false"
            argv = hosts.scoped_command(plan.task["host"], folder, plan.task.get("model"))
        timeout = 900 if agent else 60
        plan.confirm()
        with transaction(job.db):
            row = job.current()
            if nested:
                if row["state"] != "running" or not row["child"]:
                    raise ValueError("no agent for check")
            elif agent and row["state"] == "auto":
                if row["remaining"] < 1:
                    raise ValueError("automatic handoff budget exhausted")
                job.record("dispatch", remaining=row["remaining"] - 1, state="starting")
            else:
                job.record("dispatch" if agent else "checking", state="starting" if agent else "checking")
        proc = subprocess.Popen(argv, cwd=tmp, env=env, start_new_session=True,
                                stdin=subprocess.PIPE, stdout=output, stderr=subprocess.DEVNULL)
        try:
            if nested:
                with transaction(job.db):
                    job.current()
                    job.db.execute("INSERT INTO checks_in_flight VALUES (?,?)", (job.id, proc.pid))
            else:
                job.event("bound", child=proc.pid, state="running" if agent else "checking")
            plan.confirm()
            deadline = time.monotonic() + timeout
            payload = data.encode()
            while True:
                job.current()
                if time.monotonic() > deadline or output.tell() > 8 * 1024 * 1024:
                    raise ValueError("child time or output limit exceeded")
                try:
                    proc.communicate(payload, timeout=0.05 if workspace else 0.4)
                    break
                except subprocess.TimeoutExpired:
                    payload = None
                    if workspace:
                        workspace.poll(folder, lambda files: verify(
                            job, plan, files, workspace.index + 1, nested=True))
            if not group_exited(proc.pid) or proc.returncode:
                kind = "model CLI" if agent else "verification"
                if agent:
                    output.seek(0)
                    raw = output.read(8 * 1024 * 1024 + 1).decode(errors="replace")
                    job.event("usage", hosts.reported_usage(plan.task["host"], raw))
                raise ValueError(f"{kind} failed (exit {proc.returncode}) or left a running process")
            output.seek(0)
            raw = output.read(8 * 1024 * 1024 + 1)
            if len(raw) > 8 * 1024 * 1024:
                raise ValueError("child output too large")
            return raw.decode()
        finally:
            stop_group(proc)
            if proc.stdin:
                proc.stdin.close()
            if not alive(-proc.pid):
                with transaction(job.db):
                    job.current(stopping=True)
                    if nested:
                        job.db.execute("DELETE FROM checks_in_flight WHERE job=?", (job.id,))
                    else:
                        job.db.execute("UPDATE jobs SET child=NULL WHERE id=?", (job.id,))


def verify(job, plan, files, count, *, review=False, nested=False, only_review=False):
    task = plan.task
    checks = [] if only_review else [s["check"] for s in task["steps"][:count]]
    if review and "review" in task:
        checks.append(task["review"])
    data = json.dumps(files, ensure_ascii=False)
    for name in dict.fromkeys(checks):
        source = plan.scripts[name]
        result = invoke(job, plan, [sys.executable, "-I", "-B", "-c", source], data, agent=False, nested=nested)
        if result.strip() != "PASS":
            if nested:
                return False
            raise ValueError("verifier did not confirm PASS")
        job.event("passed", {"check": digest(source), "inputs": digest(files)})
    return True


def run(db, plan, mode, *, on_claim=None):
    task = plan.task
    total = len(task["steps"])
    job = claim(db, plan, mode)
    phase = "reservation"
    try:
        if on_claim:
            on_claim(job)
        index = job.current()["step"]
        if index:
            phase = "recheck"
            verify(job, plan, plan.files, index, review=index == total)
        if index == total:
            plan.confirm()
            ready = mode == "review" or "review" in task
            state = "done" if ready else "review"
            job.event(state, {"manual": mode == "review"}, state=state, owner=None)
            return state
        while index < total:
            phase = "host_or_tool"
            print(f"{job.id} · {task['host']} · step {index+1}/{total} · session {job.generation}",
                  file=sys.stderr, flush=True)
            ws = Workspace(plan, job, index) if task.get("mode") == "tools" else None
            answer = invoke(job, plan, None, prompt(plan, index), agent=True, workspace=ws)
            job.event("usage", hosts.reported_usage(task["host"], answer))
            phase = "response"
            message, _ = hosts.parse(task["host"], answer, tools=bool(ws))
            if ws:
                if message.strip() != "READY" or not ws.checked or not ws.edits:
                    raise ValueError("host stopped without a verified draft")
                edits = ws.edits
            else:
                edits = proposal(plan, message)
            candidate = plan.files | edits
            remaining = job.current()["remaining"]
            final = index + 1 == total
            phase = "verification"
            verify(job, plan, candidate, index + 1, review=final, only_review=bool(ws))
            phase = "publication"
            job.event("publishing", {"inputs": digest(candidate)}, state="publishing")
            with transaction(db):
                job.current()
                plan.confirm()
                apply_changes(plan.root, plan.files, edits, roots=plan.roots)
                plan.files = candidate
                plan.confirm()
                index += 1
                state = ("done" if "review" in task else "review") if final else (
                    "checkpoint" if remaining else "paused")
                detail = {"version": plan.approval}
                if state == "paused":
                    detail["phase"] = "restart_limit"
                job.record(state, detail, state=state, step=index,
                           version=plan.approval, owner=os.getpid() if state == "checkpoint" else None)
            if state != "checkpoint":
                return state
            phase = "handoff"
            plan.confirm()
            job.rotate(plan.approval)

    except BaseException as exc:
        with transaction(db):
            row = job.current(stopping=True)
            if not row["child"] and not job.db.execute(
                    "SELECT 1 FROM checks_in_flight WHERE job=?", (job.id,)).fetchone():
                state = "cancelled" if row["stop"] else "paused"
                reason = "interrupt" if isinstance(exc, KeyboardInterrupt) else phase
                job.record(state, {"phase": "cancel" if row["stop"] else reason}, state=state, owner=None)
        raise
