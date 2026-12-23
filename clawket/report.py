"""Per-dispatch usage from local evidence, including failed and unreported attempts."""
import json
from datetime import datetime
from .recovery import publication_status


def job_events(db, job_id):
    return [dict(e, detail=json.loads(e["detail"])) for e in db.execute(
        "SELECT * FROM events WHERE job=? ORDER BY rowid", (job_id,))]


def usage(db, row, *, brief=False, sessions=False):
    info = summarize(row, job_events(db, row["id"]), brief=brief, sessions=sessions)
    publication = publication_status(db, row, brief or sessions)
    if publication:
        info["publication"] = publication
    return info


def summarize(row, events, *, brief=False, sessions=False):
    attempts = {}
    info = {}
    screened = rejected = compared = improved = 0
    for event in events:
        action, generation = event["action"], event["generation"]
        data = event["detail"] if isinstance(event["detail"], dict) else {}
        if action == "reserved" and "mode" in data:
            info.update({k: data[k] for k in ("model", "execution", "total_steps", "delegated") if k in data})
            info.pop("cmux", None)
            info.pop("stopped_at", None)
        if action == "cmux":
            info["cmux"] = data
        if action == "screened":
            screened += 1
        if action == "failed" and data.get("kind") in ("check", "note"):
            rejected += 1
        if action == "compared":
            compared += 1
            improved += int(data["improved"])
        if action in ("paused", "cancelled"):
            info["stopped_at"] = data.get("phase", event["detail"] if isinstance(
                event["detail"], str) else "unknown")
        if action == "dispatch":
            attempts[generation] = dict(generation=generation, step=event["step"] + 1,
                started_utc=event["created"], reported_usage={}, tools=0, denied=0)
        attempt = attempts.get(generation)
        if not attempt:
            continue
        if action == "usage":
            attempt["reported_usage"] = data
        if action == "advanced":
            attempt["last_step"] = data["verified"] + 1
        if action in ("tool", "denied"):
            attempt["tools" if action == "tool" else "denied"] += 1
        if action in ("done", "review", "checkpoint", "paused", "cancelled") and "result" not in attempt:
            attempt["result"] = action
            attempt["elapsed_seconds"] = max(0, int((datetime.fromisoformat(event["created"])
                - datetime.fromisoformat(attempt["started_utc"])).total_seconds()))

    totals = {}
    missing = {"input": 0, "cached": 0, "output": 0}
    for attempt in attempts.values():
        counts = attempt["reported_usage"]
        for key in missing:
            if key in counts:
                totals[key] = totals.get(key, 0) + counts[key]
            else:
                missing[key] += 1
        if "input" in counts and "cached" in counts:
            attempt["uncached_input"] = counts["input"] - counts["cached"]
    if attempts and not missing["input"] and not missing["cached"]:
        info["uncached_input"] = totals["input"] - totals["cached"]
    tested = screened + rejected
    complete = row["state"] == "done" and attempts and not missing["input"] and not missing["output"]
    info["metrics"] = {
        "prefilter": {"tested": tested, "rejected": rejected, "rate": rejected / tested if tested else None},
        "convergence": {"compared": compared, "improved": improved, "rate": improved / compared if compared else None},
        "tokens_to_pass": totals["input"] + totals["output"] if complete else None,
    }
    if sessions:
        info["sessions"] = list(attempts.values())
    if not brief and not sessions:
        info["events"] = events
    base = dict(row)
    if brief or sessions:
        for key in ("root", "policy", "version"):
            base.pop(key)
    return dict(base, **info, dispatches=len(attempts), missing_reports=missing, reported_usage=totals)
