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


def invoke(job, plan, argv, data, *, agent):
    # Never give a child the project as cwd or place task data on its command line.
    with tempfile.TemporaryDirectory(prefix="clawket-") as tmp, tempfile.TemporaryFile() as output:
        if Path(tmp).resolve().is_relative_to(plan.root):
            raise ValueError("temporary storage must be outside the project")
        env = dict(os.environ, CLAWKET_MANAGED="1", PWD=tmp) if agent else {"LANG": "C"}
        timeout = 900 if agent else 60
        plan.confirm()
        with transaction(job.db):
            row = job.current()
            if agent and row["state"] == "auto":
                if row["remaining"] < 1:
                    raise ValueError("automatic handoff budget exhausted")
                job.record("dispatch", remaining=row["remaining"] - 1, state="starting")
            else:
                job.record("dispatch" if agent else "checking", state="starting" if agent else "checking")
        proc = subprocess.Popen(argv, cwd=tmp, env=env, start_new_session=True,
                                stdin=subprocess.PIPE, stdout=output, stderr=subprocess.DEVNULL)
        try:
            job.event("bound", child=proc.pid, state="running" if agent else "checking")
            plan.confirm()
            deadline = time.monotonic() + timeout
            payload = data.encode()
            while True:
                job.current()
                if time.monotonic() > deadline or output.tell() > 8 * 1024 * 1024:
                    raise ValueError("child time or output limit exceeded")
                try:
                    proc.communicate(payload, timeout=0.4)
                    break
                except subprocess.TimeoutExpired:
                    payload = None
            if proc.returncode or not group_exited(proc.pid):
                kind = "model CLI" if agent else "verification"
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
                    job.db.execute("UPDATE jobs SET child=NULL WHERE id=?", (job.id,))


def verify(job, plan, files, count, *, review=False):
    task = plan.task
    checks = [s["check"] for s in task["steps"][:count]]
    if review and "review" in task:
        checks.append(task["review"])
    data = json.dumps(files, ensure_ascii=False)
    for name in dict.fromkeys(checks):
        source = plan.scripts[name]
        result = invoke(job, plan, [sys.executable, "-I", "-B", "-c", source], data, agent=False)
        if result.strip() != "PASS":
            raise ValueError("verifier did not confirm PASS")
        job.event("passed", {"check": digest(source), "inputs": digest(files)})


def run(db, plan, mode):
    task = plan.task
    total = len(task["steps"])
    job = claim(db, plan, mode)
    try:
        index = job.current()["step"]
        if index:
            verify(job, plan, plan.files, index, review=index == total)
        if index == total:
            plan.confirm()
            ready = mode == "review" or "review" in task
            state = "done" if ready else "review"
            job.event(state, {"manual": mode == "review"}, state=state, owner=None)
            return state
        while index < total:
            print(f"{job.id} · {task['host']} · step {index+1}/{total} · session {job.generation}",
                  file=sys.stderr, flush=True)
            answer = invoke(job, plan, hosts.command(task["host"]), prompt(plan, index), agent=True)
            message, usage = hosts.parse(task["host"], answer)
            job.event("usage", usage)
            edits = proposal(plan, message)
            candidate = plan.files | edits
            remaining = job.current()["remaining"]
            final = index + 1 == total
            verify(job, plan, candidate, index + 1, review=final)
            job.event("publishing", {"inputs": digest(candidate)}, state="publishing")
            with transaction(db):
                job.current()
                plan.confirm()
                apply_changes(plan.root, plan.files, edits)
                plan.files = candidate
                plan.confirm()
                index += 1
                state = ("done" if "review" in task else "review") if final else (
                    "checkpoint" if remaining else "paused")
                job.record(state, {"version": plan.approval}, state=state, step=index,
                           version=plan.approval, owner=os.getpid() if state == "checkpoint" else None)
            if state != "checkpoint":
                return state
            plan.confirm()
            job.rotate(plan.approval)

    except BaseException:
        with transaction(db):
            row = job.current(stopping=True)
            if not row["child"]:
                state = "cancelled" if row["stop"] else "paused"
                job.record(state, state=state, owner=None)
        raise
