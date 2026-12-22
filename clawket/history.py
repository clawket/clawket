"""Local history uses a read-only snapshot and never reopens a project or its backups."""
import json
import sqlite3
from contextlib import closing

from .report import job_events, summarize
from .store import PROJECT_MATCH, database_path


def result_summary(row, report, last, pending, applied):
    step, state = row["step"], row["state"]
    progress = f'{step}/{report.get("total_steps", "?")} steps applied'
    if applied:
        progress += f' ({applied[-1]})'
    if pending:
        outcome = "File replacement not confirmed. Inspect status before recovery"
    elif state == "done":
        outcome = "Manual review accepted" if last.get("manual") else "Review check passed"
    elif state == "review":
        outcome = "Awaiting manual review"
    elif state in ("paused", "cancelled"):
        reason = report.get("stopped_at")
        outcome = state.capitalize() + (f" ({reason})" if reason else "")
    else:
        outcome = f"Last recorded state is {state}"
    return f"{progress}. {outcome}."


def entry(db, row, has_notes, detail):
    job = row["id"]
    note = db.execute("SELECT * FROM history_notes WHERE job=?", (job,)).fetchone() if has_notes else None
    events = job_events(db, job)
    report = summarize(row, events, brief=True, sessions=detail)
    pending = db.execute("SELECT 1 FROM publications WHERE job=? AND manifest IS NOT NULL",
                         (job,)).fetchone() is not None
    # A successful in-memory check does not mean the change reached disk.
    applied = json.loads(note["milestones"])[:row["step"]] if note else []
    last = events[-1]["detail"] if events and isinstance(events[-1]["detail"], dict) else {}
    item = {key: report[key] for key in (
        "id", "host", "model", "state", "step", "total_steps", "stopped_at", "dispatches",
        "reported_usage", "missing_reports", "sessions") if key in report}
    item.update(project=row["root"], title=note["title"] if note else None,
                goal=note["goal"] if note else None,
                started_utc=events[0]["created"] if events else None,
                updated_utc=events[-1]["created"] if events else None,
                publication_pending=pending,
                result_summary=result_summary(row, report, last, pending, applied))
    if detail:
        item["applied_milestones"] = applied
    return item


def history(root, *, limit=10, before=None, job=None):
    if not 1 <= limit <= 100:
        raise ValueError("history limit must be between 1 and 100")
    path = database_path(create=False)
    missing = "job not found in the selected history"
    if not path.exists():
        if job or before:
            raise ValueError(missing)
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        # A v4.0 database need not be upgraded just to browse it.
        scope = PROJECT_MATCH if root is not None else "1"
        params = {"root": str(root), "limit": limit, "job": job}
        if before is not None:
            cursor = db.execute(f"SELECT rowid FROM jobs WHERE {scope} AND id=:before",
                                dict(params, before=before)).fetchone()
            if not cursor:
                raise ValueError(missing)
            params["cursor"] = cursor[0]
            scope += " AND rowid < :cursor"
        if job is not None:
            scope += " AND id=:job"
        rows = db.execute(f"SELECT * FROM jobs WHERE {scope} ORDER BY rowid DESC LIMIT :limit",
                          params).fetchall()
        if job is not None and not rows:
            raise ValueError(missing)
        return [entry(db, row, "history_notes" in tables, job is not None) for row in rows]
