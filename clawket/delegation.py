"""A bounded approval for tasks prepared later. Anything outside it needs a new approval."""
import json
import re
import time
from pathlib import Path
from secrets import token_hex

from .plan import digest, text, unique
from .scope import overlaps, resolve_target
from .store import transaction

REQUIRED = {"root", "goal", "hosts", "write", "required", "checks", "review", "max_runs", "expires_hours"}
OPTIONAL = {"roots", "read", "models", "max_restarts", "allow", "evidence"}


def texts(values, *, empty=False):
    if not isinstance(values, list) or not (values or empty) or len({text(v) for v in values}) != len(values):
        raise ValueError("delegation lists need unique, non-empty text")
    return values


def directory(value):
    path = Path(text(value))
    if not path.is_absolute() or not path.is_dir() or path.resolve() == Path("/"):
        raise ValueError("expected an absolute project directory")
    return path.resolve()


def load_grant(path):
    grant = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique)
    if not isinstance(grant, dict) or not REQUIRED <= grant.keys() or grant.keys() - REQUIRED - OPTIONAL:
        raise ValueError("invalid delegation fields")
    text(grant["goal"])
    root = directory(grant["root"])
    if not isinstance(grant.setdefault("roots", {}), dict):
        raise ValueError("roots must map project labels to absolute directories")
    roots = {label: directory(value) for label, value in grant["roots"].items()}
    bases = [root, *roots.values()]
    if (any(not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", label) for label in roots)
            or any(overlaps(a, b) for i, a in enumerate(bases) for b in bases[:i])):
        raise ValueError("use short lowercase project labels with disjoint directories")
    grant.update(root=str(root), roots={label: str(base) for label, base in roots.items()})
    if set(texts(grant["hosts"])) - {"claude", "codex"}:
        raise ValueError("choose claude or codex")
    texts(grant.setdefault("models", []), empty=True)
    if set(texts(grant.setdefault("allow", []), empty=True)) - {"backup", "history", "image"}:
        raise ValueError("allow accepts backup, history and image")
    for entry in texts(grant["write"]) + texts(grant.setdefault("read", []), empty=True):
        resolve_target(root, entry.removesuffix("/"), roots)
    for name in texts(grant["required"], empty=True):
        base, relative = resolve_target(root, name, roots)
        if not covers(grant["write"] + grant["read"], root, roots, base / relative):
            raise ValueError("required files must be inside the write or read paths")
        if (base / relative).is_dir():
            raise ValueError("required entries must name files")
    for key, low, high in (("max_runs", 1, 20), ("expires_hours", 1, 168), ("max_restarts", 0, 100)):
        value = grant.setdefault(key, 0)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{key} must be an integer from {low} to {high}")
    # Pin the source, so a later edit cannot weaken the agreed acceptance checks.
    review = text(grant["review"])
    extra = texts(grant.setdefault("evidence", []), empty=True)
    if review in texts(grant["checks"]) or set(extra) & {review, *grant["checks"]}:
        raise ValueError("use separate check, evidence and review scripts")
    pinned = {}
    for name in (*grant["checks"], *extra, review):
        script = Path(name)
        if (not script.is_absolute() or not script.is_file()
                or any(overlaps(script.resolve(), base) for base in (root, *roots.values()))):
            raise ValueError("check and review must be trusted absolute Python files outside the project")
        source = script.read_text(encoding="utf-8")
        if not source.strip() or len(source.encode()) > 65536:
            raise ValueError("expected nonempty check up to 64 KiB")
        compile(source, name, "exec")
        pinned[name] = digest(source)
    if pinned[review] in [pinned[name] for name in (*grant["checks"], *extra)]:
        raise ValueError("review cannot duplicate a check or evidence script")
    grant["checks"] = pinned
    return grant


def projects(grant):
    return (Path(grant["root"]), *map(Path, grant["roots"].values()))


def register(db, grant, approval):
    if approval != digest(grant):
        raise ValueError("approval does not match current delegation")
    with transaction(db):
        # Registering the same approval again would silently refill its runs.
        if db.execute("SELECT 1 FROM delegations WHERE approval=?", (approval,)).fetchone():
            raise ValueError("delegation already used; request a new approval")
        token = token_hex(8)
        expires = time.time() + grant["expires_hours"] * 3600
        db.execute("INSERT INTO delegations(id,root,approval,terms,remaining,expires) VALUES (?,?,?,?,?,?)",
                   (token, grant["root"], approval, json.dumps(grant, ensure_ascii=False),
                    grant["max_runs"], expires))
    return token


def revoke(db, root, token):
    with transaction(db):
        if not db.execute("UPDATE delegations SET remaining=0, revoked=1 WHERE id=? AND root=? AND revoked=0",
                          (token, str(root))).rowcount:
            raise ValueError("expected an active delegation of this project")
    return "revoked; a running job continues until it stops or is cancelled"


def covers(entries, root, roots, target):
    for entry in entries:
        base, relative = resolve_target(root, entry.removesuffix("/"), roots)
        allowed = base / relative
        if target == allowed or (entry.endswith("/") and target.is_relative_to(allowed)):
            return True
    return False


def outside(plan, grant):
    """Name the first term the task exceeds, or return None."""
    task = plan.task
    root = Path(grant["root"])
    roots = {label: Path(base) for label, base in grant["roots"].items()}
    # Checks read files by label, so a label must keep its approved directory.
    if task.get("worktrees"):
        return "worktrees"
    if plan.root != root or plan.roots.items() - roots.items():
        return "project"
    if task["host"] not in grant["hosts"]:
        return "host"
    if "model" in task and task["model"] not in grant["models"]:
        return "model"
    if task["max_restarts"] > grant["max_restarts"]:
        return "max_restarts"
    for key, entries in (("write", grant["write"]), ("read", grant["write"] + grant["read"])):
        for name in task[key]:
            base, relative = resolve_target(plan.root, name, plan.roots)
            if not covers(entries, root, roots, base / relative):
                return f"{key} path {name}"
    missing = set(grant["required"]) - set(plan.files)
    if missing:
        return f"missing required file {min(missing)}"
    if task.get("review") != grant["review"]:
        return "review"
    if any(grant["checks"].get(name) != digest(source) for name, source in plan.scripts.items()):
        return "check"
    # An evidence script reports to the model and cannot reject a draft.
    if any(step["check"] in grant["evidence"] for step in task["steps"]):
        return "evidence script used as a check"
    used = {"backup": task.get("backup"), "history": "history" in task,
            "image": any(s.get("evidence", {}).get("image") for s in task["steps"])}
    return next((key for key, on in used.items() if on and key not in grant["allow"]), None)


def agreed_checks(grant):
    """Read every agreed check now. The runner applies them whatever the steps name."""
    sources = {}
    for name in grant["checks"].keys() - {grant["review"], *grant["evidence"]}:
        sources[name] = Path(name).read_text(encoding="utf-8")
        if digest(sources[name]) != grant["checks"][name]:
            raise ValueError("an agreed check changed; request a new approval")
    return dict(sorted(sources.items()))


def authorize(db, plan, token, *, spend=True):
    """Call inside the reservation transaction, so a refused start spends nothing."""
    row = db.execute("SELECT * FROM delegations WHERE id=?", (token,)).fetchone()
    if not row or row["revoked"]:
        raise ValueError("unknown or revoked delegation")
    if time.time() >= row["expires"] or row["remaining"] < 1:
        raise ValueError("delegation expired or has no runs left; request a new approval")
    grant = json.loads(row["terms"])
    exceeded = outside(plan, grant)
    if exceeded:
        raise ValueError(f"task exceeds the delegation: {exceeded}; request a new approval")
    plan.agreed = agreed_checks(grant)
    if spend:
        db.execute("UPDATE delegations SET remaining=remaining-1 WHERE id=?", (token,))
    return token
