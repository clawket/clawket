"""Account for interrupted filesystem publication separately from SQLite rollback."""
from collections import Counter
from difflib import unified_diff
import json
import os
from pathlib import Path
from secrets import token_hex
import stat

from .plan import digest, unique
from .scope import inspect_file, publish, stage_changes
from .store import Job, backup_path, cleanup_backups, clear_staging, latest, pending, transaction


def prepare(job, plan, staged, candidate):
    """Commit an intent before the first replacement, including linked roots."""
    manifest = {
        "roots": {k: str(p) for k, p in plan.roots.items()},
        "files": {p: {"before": digest(item.original), "after": digest(candidate[p]),
                      "created": item.original is None, "identity": item.prepared}
                  for p, item in staged.items()},
    }
    token = token_hex(16) if plan.task.get("backup") else None
    with transaction(job.db):
        job.record("publishing", {"inputs": digest(candidate)}, state="publishing")
        job.db.execute("INSERT INTO publications VALUES (?,?,?)", (job.id, json.dumps(manifest), token))
    if token:
        path = backup_path(job.db, token)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            json.dump({p: item.original for p, item in staged.items()}, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())


def retire(db, job_id):
    db.execute("UPDATE publications SET manifest=NULL WHERE job=?", (job_id,))


def observe(row, intent):
    root = Path(row["root"])
    manifest = json.loads(intent["manifest"])
    roots = {k: Path(p) for k, p in manifest["roots"].items()}
    states, contents = {}, {}
    for name, item in manifest["files"].items():
        try:
            value, stamp = inspect_file(root, name, roots)
        except (ValueError, OSError):
            states[name] = dict(state="unreadable", created=item["created"])
            continue
        current = digest(value)
        if current == item["before"]:
            state = "original"
        elif current == item["after"] and stamp == item["identity"]:
            state = "applied"
            contents[name] = value
        else:
            state = "conflict"
        states[name] = dict(state=state, created=item["created"], current=current)
    return root, roots, manifest["files"], states, contents


def publication_status(db, row, brief):
    intent = pending(db, row["id"])
    if not intent:
        return None
    _, _, _, states, _ = observe(row, intent)
    status = {"counts": dict(Counter(f["state"] for f in states.values())),
              "backup_requested": bool(intent["backup"])}
    if not brief:
        status["files"] = states
    return status


def originals(db, token, manifest):
    if not token:
        raise ValueError("no backup approved, reconcile manually and use --keep")
    path = backup_path(db, token)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > 8 * 1024 * 1024):
            raise ValueError("unsafe backup")
        data = json.load(f, object_pairs_hook=unique)
    if (not isinstance(data, dict) or data.keys() != manifest.keys()
            or any(digest(v) != manifest[p]["before"] for p, v in data.items())):
        raise ValueError("backup contents changed")
    return data


def resolve(db, project, job_id, action, approval):
    """Preview one choice. A separate invocation approves exactly the observed state."""
    with transaction(db):
        row = latest(db, project)
        intent = pending(db, job_id)
        if (not row or row["id"] != job_id or not intent or row["state"] != "paused"
                or row["owner"] or row["child"] or action not in ("restore", "keep")):
            raise ValueError("expected a stopped, interrupted publication")
        root, roots, manifest, states, applied = observe(row, intent)
        fingerprint = digest([job_id, row["generation"], action, intent["manifest"], states])
        preview = dict(action=action, approval=fingerprint, files=states)
        if action == "restore":
            if any(v["state"] not in ("applied", "original") for v in states.values()):
                raise ValueError("external change or unreadable file, inspect status before recovery")
            saved = originals(db, intent["backup"], manifest)
            changes = {p: saved[p] for p in applied}
            expected = {p: manifest[p]["identity"] for p in applied}
            if approval is None:
                preview["diff"] = {p: list(unified_diff(
                    applied[p].splitlines(keepends=True), (v or "").splitlines(keepends=True),
                    fromfile=p, tofile=p if v is not None else "/dev/null")) for p, v in changes.items()}
        if approval is None:
            return preview
        if approval != fingerprint:
            raise ValueError("resolution changed, preview and approve again")
        state = "cancelled" if action == "keep" or row["stop"] else "paused"
        job = Job(db, job_id, row["generation"] + 1)
        db.execute("UPDATE jobs SET owner=?, generation=?, stop=0, state='resolving' WHERE id=?",
                   (os.getpid(), job.generation, job_id))
        if action == "keep":
            retire(db, job_id)
            job.record(state, {"phase": action}, state=state, owner=None)
    if action == "restore":
        try:
            with stage_changes(root, applied, changes, roots=roots, restoring=expected,
                               register=job.register_temp) as staged:
                with transaction(db):
                    job.current()
                    if observe(row, intent)[3] != states:
                        raise ValueError("restore targets changed")
                    publish(root, staged, roots=roots)
                    if any(f["state"] != "original" for f in observe(row, intent)[3].values()):
                        raise ValueError("restore incomplete, inspect status")
                    retire(db, job_id)
                    job.record(state, {"phase": action}, state=state, owner=None)
        except BaseException:
            with transaction(db):
                if pending(db, job_id):
                    clear_staging(db, job_id)
                    job.record("paused", {"phase": "restore_failed"}, state="paused", owner=None)
            raise
    cleanup_backups(db)
    return {"state": state}
