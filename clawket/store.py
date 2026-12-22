"""One live generation per canonical project tree, independent of terminal names."""
import json
import os
import sqlite3
import stat
from contextlib import contextmanager
from pathlib import Path
from secrets import token_hex

from .scope import canonical, overlaps


def data_dir(*projects):
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    folder = base / "clawket-v4"
    if (not folder.is_absolute() or folder.resolve() != folder
            or any(overlaps(folder, root) for root in projects)):
        raise ValueError("use private local storage outside the project")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = folder.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError("unsafe data directory permissions")
    return folder


def connect(*projects):
    folder = data_dir(*projects)
    path = folder / "state.sqlite"
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise ValueError("unsafe database path")
    db = sqlite3.connect(path, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY, root TEXT NOT NULL, policy TEXT NOT NULL,
            version TEXT NOT NULL, host TEXT NOT NULL, state TEXT NOT NULL,
            generation INTEGER DEFAULT 0, step INTEGER DEFAULT 0, remaining INTEGER NOT NULL,
            owner INTEGER, child INTEGER, stop INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS checks_in_flight (
            job TEXT PRIMARY KEY, pid INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS linked_roots (
            job TEXT NOT NULL, root TEXT NOT NULL, PRIMARY KEY(job,root));
        CREATE TABLE IF NOT EXISTS events (
            job TEXT NOT NULL, generation INTEGER NOT NULL, step INTEGER NOT NULL,
            action TEXT NOT NULL, detail TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
    """)
    return db


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def latest(db, root):
    return db.execute("""SELECT * FROM jobs WHERE root=? OR id IN
                         (SELECT job FROM linked_roots WHERE root=?)
                         ORDER BY rowid DESC LIMIT 1""", (str(root), str(root))).fetchone()


def alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class Job:
    def __init__(self, db, job_id, generation):
        self.db = db
        self.id = job_id
        self.generation = generation

    def current(self, *, stopping=False):
        row = self.db.execute("SELECT * FROM jobs WHERE id=?", (self.id,)).fetchone()
        if not row or row["generation"] != self.generation or row["owner"] != os.getpid():
            raise ValueError("no longer the current writer")
        if row["stop"] and not stopping:
            raise InterruptedError("cancelled")
        return row

    def record(self, action, detail=None, **fields):
        row = self.current(stopping=action in ("paused", "cancelled"))
        self.db.execute("INSERT INTO events(job,generation,step,action,detail) VALUES(?,?,?,?,?)",
                        (self.id, self.generation, row["step"], action, json.dumps(detail)))
        if fields:
            updates = ",".join(f"{key}=?" for key in fields)
            self.db.execute(f"UPDATE jobs SET {updates} WHERE id=?", (*fields.values(), self.id))

    def event(self, action, detail=None, **fields):
        with transaction(self.db):
            self.record(action, detail, **fields)

    def rotate(self, version):
        with transaction(self.db):
            row = self.current()
            if row["child"] or row["state"] != "checkpoint" or row["version"] != version:
                raise ValueError("not ready for handoff")
            self.record("reserved", state="auto", generation=self.generation + 1)
        self.generation += 1


def claim(db, plan, mode):
    with transaction(db):
        plan.confirm()
        root = str(plan.root)
        old = latest(db, root)
        for row in db.execute("""SELECT jobs.*, linked_roots.root AS linked FROM jobs
                                LEFT JOIN linked_roots ON jobs.id=linked_roots.job
                                WHERE owner IS NOT NULL OR state NOT IN ('done', 'cancelled')"""):
            for target in (row["root"], row["linked"]):
                if target is None:
                    continue
                if row["owner"] and any(overlaps(p, Path(target)) for p in plan.projects):
                    raise ValueError("writer reserved; inspect status and recover only after exit")
                if (not old or row["id"] != old["id"] or mode == "run") and any(
                        canonical(p) == canonical(target) for p in plan.projects):
                    raise ValueError("unfinished task; resume, review or cancel first")
        if mode == "run":
            job = Job(db, token_hex(12), 1)
            db.execute("""INSERT INTO jobs(id,root,policy,version,host,state,generation,owner,remaining)
                          VALUES(?,?,?,?,?,'reserved',1,?,?)""",
                       (job.id, root, plan.policy, plan.approval, plan.task["host"], os.getpid(), plan.task["max_restarts"]))
            db.executemany("INSERT INTO linked_roots VALUES (?,?)",
                           ((job.id, str(base)) for base in plan.roots.values()))
        else:
            required = "review" if mode == "review" else "paused"
            if not old or old["state"] != required or old["policy"] != plan.policy:
                raise ValueError(f"expected a matching task in {required}")
            if mode == "review" and old["version"] != plan.approval:
                raise ValueError("review target changed; cancel and create a new task")
            job = Job(db, old["id"], old["generation"] + 1)
            step = old["step"] if old["version"] == plan.approval else 0
            db.execute("""UPDATE jobs SET generation=?,owner=?,step=?,version=?,state='reserved'
                          WHERE id=?""", (job.generation, os.getpid(), step, plan.approval, job.id))
        job.record("reserved", {"mode": mode, "version": plan.approval,
                                "model": plan.task.get("model"),
                                "execution": plan.task.get("mode", "proposal"),
                                "total_steps": len(plan.task["steps"])})
        return job


def control(db, root, mode, job_id, *, confirmed=False):
    with transaction(db):
        row = latest(db, root)
        if not row or row["id"] != job_id or row["state"] in ("done", "cancelled"):
            raise ValueError("expected the current unfinished task id")
        if mode == "cancel" and row["owner"]:
            db.execute("UPDATE jobs SET stop=1 WHERE id=?", (job_id,))
            return "cancellation requested"
        if mode == "recover":
            if not confirmed:
                raise ValueError("inspect processes and files first, then use --confirm-stopped")
            check = db.execute("SELECT pid FROM checks_in_flight WHERE job=?", (job_id,)).fetchone()
            if (not row["owner"] or alive(row["owner"]) or alive(-(row["child"] or 0))
                    or (check and alive(-check["pid"]))):
                raise ValueError("recovery requires a stopped runner and child group")
        db.execute("DELETE FROM checks_in_flight WHERE job=?", (job_id,))
        state = "cancelled" if mode == "cancel" or row["stop"] else "paused"
        db.execute("UPDATE jobs SET state=?,owner=NULL,child=NULL WHERE id=?", (state, job_id))
        db.execute("INSERT INTO events(job,generation,step,action,detail) VALUES(?,?,?,?,?)",
                   (job_id, row["generation"], row["step"], state, json.dumps(mode)))
        return state
