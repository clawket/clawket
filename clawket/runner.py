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
from .delegation import authorize
from .feedback import CheckFailure, RepeatedFailure, diagnostic, evidence
from .plan import digest, handoff_note, prompt, proposal
from .recovery import prepare, retire
from .scope import publish, stage_changes
from .workspace import Workspace
from .store import alive, claim, cleanup_backups, clear_staging, pending, transaction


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
        from .interactive import child_environment
        env = dict(child_environment(), CLAWKET_MANAGED="1", PWD=tmp) if agent else {"LANG": "C"}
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
            try:
                if folder and proc.poll() is None and (folder / "connected").exists():
                    # An interrupted tool call leaves the bridge waiting for a reply.
                    # Close its channel first so the host can reap it before teardown.
                    folder.rename(folder.with_name("closed"))
                    proc.wait(timeout=0.5)
            except (OSError, subprocess.TimeoutExpired):
                pass
            finally:
                stop_group(proc)
            if proc.stdin:
                proc.stdin.close()
            # A terminated host can be reaped before its stdio bridge exits.
            # Keep the reservation if the whole process group cannot be confirmed gone.
            if group_exited(proc.pid):
                with transaction(job.db):
                    job.current(stopping=True)
                    if nested:
                        job.db.execute("DELETE FROM checks_in_flight WHERE job=?", (job.id,))
                    else:
                        job.db.execute("UPDATE jobs SET child=NULL WHERE id=?", (job.id,))


def verify(job, plan, files, count, *, nested=False, recheck=False, review=False):
    task = plan.task
    checks = [task["review"]] if review else [s["check"] for s in task["steps"][:count]]
    if not review and count == len(task["steps"]):
        checks += plan.agreed
    data = json.dumps(files, ensure_ascii=False)
    inputs = digest(files)
    trial = not recheck and not review
    for name in dict.fromkeys(checks):
        source = plan.scripts.get(name) or plan.agreed[name]
        result = invoke(job, plan, [sys.executable, "-I", "-B", "-c", source], data, agent=False, nested=nested)
        proof = {"check": digest(source), "inputs": inputs, "stage": count,
                 "kind": "review" if review else "recheck" if recheck else "check"}
        if result.strip() != "PASS":
            job.event("failed", proof)
            raise CheckFailure(proof["check"], diagnostic(result, files))
        job.event("passed", proof)
    step = task["steps"][count - 1]
    if "note" in step and not review:
        try:
            handoff_note(step["note"], files)
        except (ValueError, RecursionError):
            job.event("failed", {"stage": count, "inputs": inputs, "kind": "recheck" if recheck else "note"})
            raise CheckFailure("note", {"rule": "invalid_handoff_note"}) from None
    if trial:
        job.event("screened", {"stage": count, "inputs": inputs})
    if nested and "evidence" in step:
        spec = step["evidence"]
        source = plan.scripts[spec["script"]]
        raw = invoke(job, plan, [sys.executable, "-I", "-B", "-c", source], data, agent=False, nested=True)
        preview = evidence(raw, spec.get("image", False))
        job.event("evidence", {"stage": count, "inputs": inputs, "script": digest(source),
                               "result": digest(preview), "image": "png" in preview})
        return preview
    return True


def run(db, plan, mode, *, on_claim=None, delegated=None):
    task = plan.task
    total = len(task["steps"])
    job = claim(db, plan, mode, authorize=(
        lambda: authorize(db, plan, delegated)) if delegated else None)
    if plan.tree:
        # Once reserved, the approved source snapshot outlives the import files.
        plan.path = None
        plan.job_id = job.id
    phase = "reservation"
    try:
        if on_claim:
            on_claim(job)
        index = job.current()["step"]
        if index:
            phase = "recheck"
            verify(job, plan, plan.files, index, recheck=True)
        if index == total:
            if "review" in task:
                verify(job, plan, plan.files, index, review=True)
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
            message, _ = hosts.parse(task["host"], answer, tools=bool(ws), refusals=ws.refusals if ws else ())
            if ws:
                if message.strip() != "READY" or not ws.checked or not ws.edits:
                    raise ValueError("host stopped without a verified draft")
                edits = ws.edits
                index = ws.index
            else:
                edits = proposal(plan, message, index)
            candidate = plan.files | edits
            remaining = job.current()["remaining"]
            final = index + 1 == total
            phase = "verification"
            if not ws:
                verify(job, plan, candidate, index + 1)
            if final and "review" in task:
                phase = "review"
                verify(job, plan, candidate, index + 1, review=True)
            phase = "publication"
            with stage_changes(plan.root, plan.files, edits, roots=plan.roots, register=job.register_temp) as staged:
                plan.confirm()
                prepare(job, plan, staged, candidate)
                with transaction(db):
                    job.current()
                    plan.confirm()
                    publish(plan.root, staged, roots=plan.roots)
                    plan.files = candidate
                    plan.confirm()
                    index += 1
                    pause = task["steps"][index-1].get("pause")
                    state = ("done" if "review" in task else "review") if final else (
                        "checkpoint" if remaining and not pause else "paused")
                    detail = {"version": plan.approval, "verified": index}
                    if state == "paused":
                        detail["phase"] = "planned_pause" if pause else "restart_limit"
                    if plan.tree:
                        notes = ws.notes if ws else {}
                        if not ws and "note" in task["steps"][index-1]:
                            notes[index] = handoff_note(task["steps"][index-1]["note"], candidate)
                        db.executemany("INSERT INTO decisions VALUES (?,?,?)",
                                       ((job.id, i, json.dumps(note)) for i, note in notes.items()))
                    retire(db, job.id)
                    job.record(state, detail, state=state, step=index,
                               version=plan.approval, owner=os.getpid() if state == "checkpoint" else None)
            cleanup_backups(db)
            if state != "checkpoint":
                return state
            phase = "handoff"
            plan.confirm()
            job.rotate(plan.approval)

    except BaseException as exc:
        with transaction(db):
            # A post-commit cleanup failure must not undo a completed checkpoint.
            if not db.execute("SELECT 1 FROM jobs WHERE id=? AND owner=? AND generation=?",
                              (job.id, os.getpid(), job.generation)).fetchone():
                raise
            row = job.current(stopping=True)
            if not row["child"] and not job.db.execute(
                    "SELECT 1 FROM checks_in_flight WHERE job=?", (job.id,)).fetchone():
                clear_staging(db, job.id)
                state = "cancelled" if row["stop"] and not pending(db, job.id) else "paused"
                reason = "interrupt" if isinstance(exc, KeyboardInterrupt) else phase
                if isinstance(exc, RepeatedFailure):
                    reason = "repeated_failure"
                job.record(state, {"phase": "cancel" if row["stop"] else reason}, state=state, owner=None)
        raise
