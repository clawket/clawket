"""Opt-in cmux launch. The only command sent is a new terminal's startup command."""
from contextlib import closing
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from uuid import UUID

if __name__ == "__main__":
    # Executed by absolute path under python -I. Do not import from the user project.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from clawket.bridge import write_json
from clawket.handoff import restore
from clawket.plan import digest, load
from clawket.runner import run
from clawket.store import connect, data_dir, read_snapshot


def profile(host):
    home = Path.home()
    if host == "codex":
        config = os.getenv("CODEX_HOME", home / ".codex")
        keys = ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL")
    else:
        config = os.getenv("CLAUDE_CONFIG_DIR", home / ".claude")
        keys = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
                "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK",
                "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")
    if not Path(config).is_absolute():
        raise ValueError("use an absolute host profile path for cmux")
    # Only the fingerprint crosses the short-lived private rendezvous.
    return digest([str(home), str(Path(config).resolve()), [os.getenv(k) for k in keys]])


def receive(path, timeout=15):
    until = time.monotonic() + timeout
    while not path.is_file():
        if time.monotonic() >= until or not path.parent.is_dir():
            raise ValueError("cmux handoff not confirmed. Inspect status before retrying")
        time.sleep(0.04)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "error" in data:
        raise ValueError("cmux refused the task. Inspect the new workspace and status")
    return data


def identity(workspace, surface):
    return {"workspace_id": str(UUID(str(workspace))), "surface_id": str(UUID(str(surface)))}


def launch(plan, mode, delegated=None):
    host = plan.task["host"]
    settings = profile(host)
    binary = shutil.which(host)
    if not binary or not Path(binary).is_absolute():
        raise ValueError("expected a host CLI on an absolute PATH")
    script = Path(__file__).resolve()
    with tempfile.TemporaryDirectory(prefix="launch-", dir=data_dir(*plan.projects)) as tmp:
        folder = Path(tmp)
        cmd = shlex.join([sys.executable, "-I", "-B", str(script), tmp])
        if not cmd.isprintable():
            raise ValueError("invalid terminal startup path")
        result = subprocess.run(
            ["cmux", "--json", "--id-format", "uuids", "workspace", "create",
             "--name", "Clawket", "--focus", "false", "--cwd", str(script.parents[1]),
             "--command", cmd], timeout=15, capture_output=True, text=True, check=True)
        target = json.loads(result.stdout)
        if not isinstance(target, dict):
            raise ValueError("unrecognized cmux launch result")
        expected = identity(target.get("workspace_id"), target.get("surface_id"))
        if expected["workspace_id"] == os.getenv("CMUX_WORKSPACE_ID", "").lower():
            raise ValueError("cmux did not return a new workspace")
        if receive(folder / "ready") != expected:
            raise ValueError("cmux workspace or surface mismatch")
        plan.confirm()
        write_json(folder / "permit", dict(expected, task=str(plan.path), job=plan.job_id, approval=plan.approval,
                   mode=mode, delegated=delegated, profile=settings, binary=binary, tmpdir=os.getenv("TMPDIR")))
        receipt = receive(folder / "accepted")
        if any(receipt.get(k) != v for k, v in expected.items()) or not receipt.get("job_id"):
            raise ValueError("uncertain cmux delivery. Inspect status before retrying")
        return receipt


def serve(folder):
    if os.getenv("CLAWKET_MANAGED") == "1":
        raise ValueError("managed children cannot control Clawket")
    current = identity(os.getenv("CMUX_WORKSPACE_ID"), os.getenv("CMUX_SURFACE_ID"))
    # Only one process can collect this ticket, even after an accidental replay.
    (folder / "claimed").mkdir()
    write_json(folder / "ready", current)
    accepted = False
    try:
        permit = receive(folder / "permit", timeout=30)
        if any(permit.get(k) != v for k, v in current.items()):
            raise ValueError("cmux identity changed")
        os.environ["XDG_DATA_HOME"] = str(folder.parent.parent)
        if permit.get("job"):
            with read_snapshot() as db:
                plan = restore(db, permit["job"])
        else:
            plan = load(permit["task"])
        host = plan.task["host"]
        if (plan.approval != permit["approval"] or permit["mode"] not in ("run", "resume")
                or profile(host) != permit["profile"]):
            raise ValueError("approval or host profile changed. Use the original terminal")
        binary = Path(permit["binary"])
        os.environ["PATH"] = str(binary.parent) + os.pathsep + os.environ["PATH"]
        if not binary.is_absolute() or shutil.which(host) != str(binary):
            raise ValueError("host CLI changed")
        if permit.get("tmpdir"):
            os.environ["TMPDIR"] = permit["tmpdir"]
        if data_dir(*plan.projects) != folder.parent:
            raise ValueError("unexpected ticket directory")

        def confirm(job):
            nonlocal accepted
            job.event("cmux", current)
            write_json(folder / "accepted", dict(current, job_id=job.id))
            accepted = True

        with closing(connect(*plan.projects)) as db:
            print(run(db, plan, permit["mode"], on_claim=confirm,
                      delegated=permit.get("delegated")), flush=True)
    finally:
        if not accepted and folder.is_dir():
            write_json(folder / "accepted", {"error": True})


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    signal.signal(signal.SIGHUP, signal.default_int_handler)
    try:
        serve(Path(sys.argv[1]))
    except (KeyboardInterrupt, ValueError, OSError, sqlite3.Error, KeyError, SyntaxError,
            subprocess.SubprocessError) as exc:
        sys.exit(f"Clawket stopped: {exc}. Inspect status before retrying.")
