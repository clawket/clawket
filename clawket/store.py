"""One live generation per canonical project tree, independent of terminal names."""
import json
import os
import re
import sqlite3
import stat
from contextlib import contextmanager
from pathlib import Path
from secrets import token_hex

from .scope import canonical, discard_staging, overlaps


def data_dir(*projects, create=True):
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    folder = base / "clawket-v4"
    if (not folder.is_absolute() or folder.resolve() != folder
            or any(overlaps(folder, root) for root in projects)):
        raise ValueError("use private local storage outside the project")
    if create:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    elif not folder.exists():
        return folder
    info = folder.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError("unsafe data directory permissions")
    return folder


def database_path(*projects, create=True):
    folder = data_dir(*projects, create=create)
    path = folder / "state.sqlite"
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise ValueError("unsafe database path")
    return path


@contextmanager
def read_snapshot(*projects):
    path = database_path(*projects, create=False)
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.25)
    try:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        yield db
    finally:
        db.close()


def connect(*projects):
    db = open_schema(*projects)
    cleanup_backups(db)
    return db


def open_schema(*projects, timeout=5.0):
    db = sqlite3.connect(database_path(*projects), isolation_level=None, timeout=timeout)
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
        CREATE TABLE IF NOT EXISTS publications (
            job TEXT PRIMARY KEY, manifest TEXT, backup TEXT);
        CREATE TABLE IF NOT EXISTS staging (job TEXT NOT NULL, entry TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events (
            job TEXT NOT NULL, generation INTEGER NOT NULL, step INTEGER NOT NULL,
            action TEXT NOT NULL, detail TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE INDEX IF NOT EXISTS events_by_job ON events(job);
        CREATE TABLE IF NOT EXISTS history_notes (
            job TEXT PRIMARY KEY REFERENCES jobs(id), title TEXT NOT NULL,
            goal TEXT NOT NULL, milestones TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS task_specs (
            job TEXT PRIMARY KEY REFERENCES jobs(id), task TEXT NOT NULL,
            scripts TEXT NOT NULL, original_policy TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS bindings (
            job TEXT NOT NULL REFERENCES jobs(id), sequence INTEGER NOT NULL,
            root TEXT NOT NULL, tree TEXT NOT NULL, step INTEGER NOT NULL,
            version TEXT NOT NULL, pr INTEGER, PRIMARY KEY(job, sequence));
        CREATE TABLE IF NOT EXISTS decisions (
            job TEXT NOT NULL REFERENCES jobs(id), step INTEGER NOT NULL,
            note TEXT NOT NULL, PRIMARY KEY(job, step));
        CREATE TABLE IF NOT EXISTS delegations (
            id TEXT PRIMARY KEY, root TEXT NOT NULL, approval TEXT NOT NULL UNIQUE,
            terms TEXT NOT NULL, remaining INTEGER NOT NULL, expires REAL NOT NULL,
            revoked INTEGER DEFAULT 0, created TEXT DEFAULT CURRENT_TIMESTAMP);
    """)
    return db


def backup_path(db, token):
    if not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("invalid backup identifier")
    path = db.execute("PRAGMA database_list").fetchone()["file"]
    return Path(path).with_name(f"originals-{token}.json")


def clear_staging(db, job_id):
    for row in db.execute("SELECT entry FROM staging WHERE job=?", (job_id,)).fetchall():
        discard_staging(json.loads(row["entry"]))
    db.execute("DELETE FROM staging WHERE job=?", (job_id,))


def cleanup_backups(db):
    # Only retire copies after the new checkpoint (or resolution) is durable.
    # A crash between the commit and unlink is handled on the next open.
    if db.execute("SELECT 1 FROM publications WHERE manifest IS NULL").fetchone():
        with transaction(db):
            for row in db.execute("SELECT * FROM publications WHERE manifest IS NULL").fetchall():
                clear_staging(db, row["job"])
                if row["backup"]:
                    backup_path(db, row["backup"]).unlink(missing_ok=True)
                db.execute("DELETE FROM publications WHERE job=?", (row["job"],))


def pending(db, job_id):
    return db.execute("SELECT * FROM publications WHERE job=? AND manifest IS NOT NULL",
                      (job_id,)).fetchone()


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


PROJECT_MATCH = "(root=:root OR id IN (SELECT job FROM linked_roots WHERE root=:root))"


def latest(db, root):
    # A task can move into a checkout whose last finished job is newer.
    return db.execute(f"""SELECT * FROM jobs WHERE {PROJECT_MATCH}
                         ORDER BY (state NOT IN ('done','cancelled')) DESC,
                                  (SELECT max(rowid) FROM events WHERE job=jobs.id) DESC, rowid DESC LIMIT 1""",
                      {"root": str(root)}).fetchone()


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

    def register_temp(self, entry):
        with transaction(self.db):
            self.current()
            self.db.execute("INSERT INTO staging VALUES (?,?)", (self.id, json.dumps(entry)))

    def rotate(self, version):
        with transaction(self.db):
            row = self.current()
            if row["child"] or row["state"] != "checkpoint" or row["version"] != version:
                raise ValueError("not ready for handoff")
            self.record("reserved", state="auto", generation=self.generation + 1)
        self.generation += 1


def check_available(db, plan, current):
    for row in db.execute("""SELECT jobs.*, linked_roots.root AS linked FROM jobs
                            LEFT JOIN linked_roots ON jobs.id=linked_roots.job
                            WHERE owner IS NOT NULL OR state NOT IN ('done', 'cancelled')"""):
        for target in (row["root"], row["linked"]):
            if target is None:
                continue
            if any(overlaps(p, Path(target)) for p in plan.projects):
                if row["owner"]:
                    raise ValueError("writer reserved; inspect status and recover only after exit")
                if pending(db, row["id"]):
                    raise ValueError("unresolved publication, inspect status and resolve before resuming")
            if row["id"] != current and any(
                    canonical(p) == canonical(target) for p in plan.projects):
                raise ValueError("unfinished task; resume, review or cancel first")


def claim(db, plan, mode, *, authorize=None):
    with transaction(db):
        plan.confirm()
        delegated = authorize() if authorize else None
        root = str(plan.root)
        old = latest(db, root)
        check_available(db, plan, old["id"] if old and mode != "run" else None)
        if mode == "run":
            job = Job(db, token_hex(12), 1)
            db.execute("""INSERT INTO jobs(id,root,policy,version,host,state,generation,owner,remaining)
                          VALUES(?,?,?,?,?,'reserved',1,?,?)""",
                       (job.id, root, plan.policy, plan.approval, plan.task["host"], os.getpid(), plan.task["max_restarts"]))
            db.executemany("INSERT INTO linked_roots VALUES (?,?)",
                           ((job.id, str(base)) for base in plan.roots.values()))
            if "history" in plan.task:
                note = plan.task["history"]
                db.execute("INSERT INTO history_notes(job,title,goal,milestones) VALUES (?,?,?,?)",
                           (job.id, note["title"], note["goal"],
                            json.dumps(note.get("milestones", []), ensure_ascii=False)))
        else:
            required = "review" if mode == "review" else "paused"
            if not old or old["state"] != required or old["policy"] != plan.policy:
                raise ValueError(f"expected a matching task in {required}")
            if mode == "review" and old["version"] != plan.approval:
                raise ValueError("review target changed; cancel and create a new task")
            if plan.job_id and old["id"] != plan.job_id:
                raise ValueError("stale job id")
            job = Job(db, old["id"], old["generation"] + 1)
            step = old["step"] if old["version"] == plan.approval else 0
            db.execute("""UPDATE jobs SET generation=?,owner=?,step=?,version=?,state='reserved'
                          WHERE id=?""", (job.generation, os.getpid(), step, plan.approval, job.id))
        if plan.tree and mode == "run":
            db.execute("INSERT INTO task_specs VALUES (?,?,?,?)",
                       (job.id, json.dumps(plan.task), json.dumps(plan.scripts), plan.policy))
            db.execute("INSERT INTO bindings VALUES (?,1,?,?,0,?,NULL)",
                       (job.id, root, json.dumps(plan.tree), plan.approval))
        elif plan.tree and step == 0:
            db.execute("DELETE FROM decisions WHERE job=?", (job.id,))
        job.record("reserved", {"mode": mode, "version": plan.approval,
                                "model": plan.task.get("model"),
                                "delegated": delegated,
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
        unresolved = pending(db, job_id)
        if mode == "cancel" and unresolved:
            raise ValueError("resolve the interrupted publication with --keep or --restore first")
        if mode == "recover":
            if not confirmed:
                raise ValueError("inspect processes and files first, then use --confirm-stopped")
            check = db.execute("SELECT pid FROM checks_in_flight WHERE job=?", (job_id,)).fetchone()
            if (not row["owner"] or alive(row["owner"]) or alive(-(row["child"] or 0))
                    or (check and alive(-check["pid"]))):
                raise ValueError("recovery requires a stopped runner and child group")
            clear_staging(db, job_id)
        db.execute("DELETE FROM checks_in_flight WHERE job=?", (job_id,))
        state = "cancelled" if (mode == "cancel" or row["stop"]) and not unresolved else "paused"
        db.execute("UPDATE jobs SET state=?,owner=NULL,child=NULL WHERE id=?", (state, job_id))
        db.execute("INSERT INTO events(job,generation,step,action,detail) VALUES(?,?,?,?,?)",
                   (job_id, row["generation"], row["step"], state, json.dumps(mode)))
        return state
