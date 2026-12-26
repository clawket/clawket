"""Durable task inputs, worktree lineage and read-only development context."""
import json
from pathlib import Path
from copy import deepcopy

from .plan import build, digest
from .scope import overlaps
from .store import check_available, database_path, pending, transaction


def saved(db, job):
    row = db.execute("""SELECT jobs.*, task, scripts, original_policy
                        FROM jobs JOIN task_specs ON jobs.id=task_specs.job
                        WHERE jobs.id=?""", (job,)).fetchone()
    if not row:
        raise ValueError("no stored task for this id; use the approved task file for older jobs")
    return row


def binding(db, job):
    return db.execute("SELECT * FROM bindings WHERE job=? ORDER BY sequence DESC LIMIT 1",
                      (job,)).fetchone()


def restore(db, job, *, target=None):
    row = saved(db, job)
    task = json.loads(row["task"])
    scripts = json.loads(row["scripts"])
    root = Path(row["root"])
    link = binding(db, job)
    if not link or link["root"] != str(root):
        raise ValueError("missing worktree binding")
    original = db.execute("SELECT tree FROM bindings WHERE job=? AND sequence=1", (job,)).fetchone()
    if not original or digest([task["root"], task, scripts, json.loads(original[0])]) != row["original_policy"]:
        raise ValueError("original approval mismatch")
    task["root"] = str(root)
    tree = json.loads(link["tree"])
    parts = [str(root), task, scripts, tree]
    if digest(parts) != row["policy"]:
        raise ValueError("stored policy mismatch")
    dest = target or root
    database_path(dest, *map(Path, task.get("roots", {}).values()), create=False)
    plan = build(dict(deepcopy(task), root=str(dest)), sources=scripts,
                 expected_repository=tree["repository"])
    plan.job_id = job
    if plan.root != dest or plan.task.get("roots") != task.get("roots"):
        raise ValueError("project paths changed")
    if target is None:
        if plan.policy != row["policy"]:
            raise ValueError("registered worktree changed")
    elif digest([row["policy"], plan.files]) != row["version"]:
        raise ValueError("expected the same repository and exact checkpoint inputs")
    return plan


def idle(db, row):
    job = row["id"]
    return (row["state"] in ("paused", "review") and not row["stop"]
            and row["owner"] is None and row["child"] is None and not pending(db, job)
            and not db.execute("SELECT 1 FROM checks_in_flight WHERE job=?", (job,)).fetchone()
            and not db.execute("SELECT 1 FROM staging WHERE job=?", (job,)).fetchone())


def bind(db, job, sequence, target=None, pr=None):
    with transaction(db):
        row = saved(db, job)
        link = binding(db, job)
        if not link or link["sequence"] != sequence or (pr is None and target is None):
            raise ValueError("expected current worktree binding and a new root or PR")
        if pr is not None and (not 0 < pr < 2**63 or link["pr"] not in (None, pr)):
            raise ValueError("invalid or conflicting PR number")
        if not idle(db, row) and not (target is None and row["state"] == "done"):
            raise ValueError("expected an idle checkpoint without pending recovery")
        if pr is not None:
            db.execute("UPDATE bindings SET pr=? WHERE job=? AND sequence=?", (pr, job, sequence))
        if target is not None:
            if (row["state"] != "paused" or not target.is_absolute()
                    or target != target.resolve(strict=True) or overlaps(target, Path(row["root"]))):
                raise ValueError("expected a distinct canonical worktree for a paused task")
            plan = restore(db, job, target=target)
            check_available(db, plan, job)
            plan.confirm()
            sequence += 1
            db.execute("INSERT INTO bindings VALUES (?,?,?,?,?,?,NULL)",
                       (job, sequence, str(target), json.dumps(plan.tree), row["step"], plan.approval))
            db.execute("INSERT INTO events(job,generation,step,action,detail) VALUES(?,?,?,?,?)",
                       (job, row["generation"], row["step"], "worktree",
                        json.dumps(dict(binding=sequence, version=plan.approval))))
            db.execute("UPDATE jobs SET root=?,policy=?,version=? WHERE id=?",
                       (str(target), plan.policy, plan.approval, job))
        return {"id": job, "binding": sequence}


def detail(db, job):
    row = saved(db, job)
    task = json.loads(row["task"])
    links = [dict(b, tree=json.loads(b["tree"])) for b in db.execute(
        "SELECT * FROM bindings WHERE job=? ORDER BY sequence", (job,))]
    notes = [dict(step=n["step"], **json.loads(n["note"])) for n in db.execute(
        "SELECT * FROM decisions WHERE job=? ORDER BY step", (job,))]
    return dict(id=job, state=row["state"], goal=task["goal"], step=row["step"],
                pending=[s["goal"] for s in task["steps"][row["step"]:]],
                decisions=notes, bindings=links, root=row["root"])


def context(db, root, host):
    rows = db.execute("""SELECT * FROM jobs WHERE root=? AND state NOT IN ('done','cancelled')""",
                      (str(root),)).fetchall()
    if len(rows) != 1 or rows[0]["host"] != host or not idle(db, rows[0]):
        return
    row = rows[0]
    job = row["id"]
    link = binding(db, job)
    if not link or link["root"] != str(root):
        return
    plan = restore(db, job)
    check_available(db, plan, job)
    if plan.approval != row["version"]:
        return
    i = row["step"]
    steps = plan.task["steps"]
    data = dict(id=job, binding=link["sequence"], state=row["state"],
                goal=plan.task["goal"][:320], verified_steps=i, total=len(steps))
    if i < len(steps):
        data.update(next_step=steps[i]["goal"][:320], write=plan.writable(i))
    if i:
        data["last_verified"] = steps[i-1]["goal"][:240]
        note = db.execute("SELECT note FROM decisions WHERE job=? AND step=?", (job, i)).fetchone()
        if note:
            data["note"] = json.loads(note[0])
    if len(json.dumps(data, ensure_ascii=False)) > 3200:
        data.pop("write", None)
        data["scope_omitted"] = True
    return data
