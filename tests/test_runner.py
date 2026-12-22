"""Exercise the public commands against a real filesystem, SQLite and child processes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from clawket.plan import load
from clawket.store import Job, claim, connect, control, latest, transaction
from unittest.mock import patch

HOST = '''#!/usr/bin/env python3
import json, sys, time, os
from pathlib import Path
assert os.environ["CLAWKET_MANAGED"] == "1"
assert not Path("target").exists()
data = json.load(sys.stdin)
step = data["verified_steps"]
if data["goal"] == "hang":
    time.sleep(40)
changes = {"target": data["files"]["target"] + str(step)}
if data["goal"] == "escape":
    changes["ref"] = "changed"
if data["goal"] == "repeat":
    changes["target"] = data["files"]["target"]
print(json.dumps({"type":"item.completed", "item":{"type":"agent_message",
                  "text":json.dumps({"changes":changes})}}))
print(json.dumps({"type":"turn.completed","usage":{"input_tokens":100,"output_tokens":4}}))
'''


class ManagedRun(unittest.TestCase):
    def setUp(self):
        scratch = Path(".local/tmp").resolve()
        scratch.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "project"
        self.root.mkdir()
        self.target = self.root / "target"
        self.target.write_text("value")
        (self.root / "ref").write_text("original")
        mock = self.base / "codex"
        mock.write_text(HOST)
        mock.chmod(0o700)
        self.task = self.base / "task.json"
        self.env = dict(os.environ, XDG_DATA_HOME=str(self.base / "data"),
                        TMPDIR=str(self.base), PATH=str(self.base) + os.pathsep + os.environ["PATH"])
        self.steps = []
        for i, expected in enumerate(("value0", "value01")):
            path = self.base / f"check{i}.py"
            path.write_text(f'import json,sys\nif json.load(sys.stdin)["target"].startswith("{expected}"): print("PASS")')
            self.steps.append({"goal": f"step {i}", "check": str(path)})
        self.config = dict(host="codex", goal="append", read=["ref"], write=["target"],
                           root=str(self.root), steps=self.steps, max_restarts=1)
        self.save()

    def save(self, **edits):
        self.config.update(edits)
        self.task.write_text(json.dumps(self.config))

    def cli(self, *args, ok=True):
        p = subprocess.run([sys.executable, "-m", "clawket", *args], env=self.env,
                           capture_output=True, text=True, timeout=50 if "--terminal" in args else 10)
        self.assertEqual(p.returncode == 0, ok, p.stdout + p.stderr)
        return p.stdout.strip()

    def args(self, mode="run"):
        return [mode, self.task, "--approve", json.loads(self.cli("plan", self.task))["approval"]]

    def status(self):
        return json.loads(self.cli("status", self.root))

    def test_serial_restarts_and_review(self):
        self.assertEqual(self.cli(*self.args()), "review")
        row = self.status()
        self.assertEqual((row["generation"], row["step"]), (2, 2))
        self.assertEqual(self.target.read_text(), "value01")
        self.assertEqual([e["detail"]["input"] for e in row["events"] if e["action"] == "usage"], [100, 100])
        self.assertNotIn("value01", json.dumps(row))
        self.assertEqual(self.cli(*self.args("review")), "done")
        self.cli(*self.args("resume"), ok=False)

    @unittest.skipUnless(os.environ.get("CLAWKET_TEST_CMUX") == "1", "opt-in disposable cmux workspace")
    def test_real_cmux_resumes_once(self):
        self.save(max_restarts=0)
        self.assertEqual(self.cli(*self.args()), "paused")
        receipt = json.loads(self.cli(*self.args("resume"), "--terminal", "cmux"))
        workspace = receipt["workspace_id"]
        for _ in range(60):
            row = self.status()
            if row["owner"] is None:
                break
            time.sleep(0.1)
        self.assertEqual(row["id"], receipt["job_id"])
        linked, = [e["detail"] for e in row["events"] if e["action"] == "cmux"]
        self.assertEqual(linked, {k: receipt[k] for k in ("workspace_id", "surface_id")})
        self.assertIsNone(row["owner"])
        self.assertIsNone(row["child"])
        self.assertEqual((row["state"], row["generation"]), ("review", 2))
        self.assertEqual(self.target.read_text(), "value01")
        self.assertFalse(list((self.base / "data/clawket-v4").glob("launch-*")))
        self.assertEqual(self.cli(*self.args("review")), "done")
        subprocess.run(["cmux", "workspace", "close", workspace], check=True, timeout=10)

    @unittest.skipUnless(os.environ.get("CLAWKET_TEST_CMUX") == "1", "opt-in disposable cmux workspace")
    def test_close_cmux_stops_active_child(self):
        self.save(goal="hang")
        receipt = json.loads(self.cli(*self.args(), "--terminal", "cmux"))
        for _ in range(30):
            row = self.status()
            if row["child"]:
                break
            time.sleep(0.1)
        self.assertTrue(row["child"])
        self.assertEqual(row["id"], receipt["job_id"])
        linked, = [e["detail"] for e in row["events"] if e["action"] == "cmux"]
        self.assertEqual(linked, {k: receipt[k] for k in ("workspace_id", "surface_id")})
        subprocess.run(["cmux", "workspace", "close", receipt["workspace_id"]], check=True, timeout=10)
        for _ in range(40):
            stopped = self.status()
            if stopped["owner"] is None:
                break
            time.sleep(0.1)
        self.assertEqual((stopped["state"], stopped["child"], stopped["owner"]), ("paused", None, None))
        with self.assertRaises(ProcessLookupError):
            os.killpg(row["child"], 0)
        self.assertEqual(self.target.read_text(), "value")
        self.assertEqual(self.cli("cancel", self.root, row["id"]), "cancelled")

    def test_zero_restarts_and_approved_verifier(self):
        review = self.base / "review.py"
        review.write_text('import sys,json\nif json.load(sys.stdin)["ref"]=="original": print("PASS")')
        self.save(max_restarts=0, review=str(review))
        self.assertEqual(self.cli(*self.args()), "paused")
        self.assertEqual(self.target.read_text(), "value0")
        self.assertEqual(self.cli(*self.args("resume")), "done")

    def test_bad_review_blocks_publication(self):
        review = self.base / "review.py"
        review.write_text('print("FAIL")')
        self.save(steps=self.steps[:1], review=str(review))
        self.cli(*self.args(), ok=False)
        self.assertEqual(self.target.read_text(), "value")
        self.assertEqual(self.status()["state"], "paused")

    def test_stale_approval_and_review(self):
        args = self.args()
        self.save(goal="changed")
        self.cli(*args, ok=False)
        args = self.args()
        Path(self.steps[0]["check"]).write_text('print("PASS")')
        self.cli(*args, ok=False)
        self.cli(*self.args())
        self.target.write_text("external")
        self.cli(*self.args("review"), ok=False)
        self.assertEqual(self.target.read_text(), "external")

    def test_invalid_proposal_preserves_both_files(self):
        for case in ("escape", "repeat"):
            self.save(goal=case)
            self.cli(*self.args(), ok=False)
            self.assertEqual(self.target.read_text(), "value")
            self.assertEqual((self.root / "ref").read_text(), "original")
            self.assertEqual(self.cli("cancel", self.root, self.status()["id"]), "cancelled")

    def test_live_cancellation_and_second_runner(self):
        self.save(goal="hang")
        args = self.args()
        with subprocess.Popen([sys.executable, "-m", "clawket", *args], env=self.env,
                              stderr=subprocess.PIPE) as p:
            try:
                for _ in range(30):
                    raw = self.cli("status", self.root)
                    if raw.startswith("{") and json.loads(raw)["child"]:
                        break
                    time.sleep(0.05)
                else:
                    self.fail("host did not start")
                self.cli(*args, ok=False)
                row = self.status()
                self.cli("recover", self.root, row["id"], ok=False)
                self.cli("cancel", self.root, row["id"])
                p.wait(timeout=5)
                self.assertNotEqual(p.returncode, 0)
                self.assertEqual(self.status()["state"], "cancelled")
                self.assertEqual(self.target.read_text(), "value")
                with self.assertRaises(ProcessLookupError):
                    os.killpg(row["child"], 0)
            finally:
                if p.poll() is None:
                    p.terminate()

    def test_stale_generation_and_overlap(self):
        with patch.dict(os.environ, self.env):
            db = connect(self.root)
            self.addCleanup(db.close)
            plan = load(self.task)
            job = claim(db, plan, "run")
            stale = Job(db, job.id, job.generation)
            with self.assertRaises(ValueError):
                claim(db, plan, "run")
            job.event("checkpoint", state="checkpoint")
            job.rotate(plan.approval)
            with self.assertRaises(ValueError):
                stale.event("done", state="done")
            self.assertEqual(latest(db, self.root)["state"], "auto")
            with self.assertRaises(ValueError):
                control(db, self.root, "cancel", "wrong-id")
            job.event("paused", state="paused", owner=None)

    def test_ambiguous_crash_needs_explicit_recovery(self):
        with patch.dict(os.environ, self.env):
            db = connect(self.root)
            self.addCleanup(db.close)
            job = claim(db, load(self.task), "run")
            with transaction(db):
                db.execute("UPDATE jobs SET owner=2000000000, state='starting'")
            self.cli(*self.args(), ok=False)
            self.cli("recover", self.root, job.id, ok=False)
            self.assertEqual(self.cli("recover", self.root, job.id, "--confirm-stopped"), "paused")
            self.assertEqual(self.cli(*self.args("resume")), "review")

    def test_resume_keeps_spent_budget(self):
        for i in (2, 3):
            path = self.base / f"check{i}.py"
            path.write_text(f'import json,sys\nif len(json.load(sys.stdin)["target"]) > {i+5}: print("PASS")')
            self.steps.append({"goal": f"step {i}", "check": str(path)})
        self.save()
        self.assertEqual(self.cli(*self.args()), "paused")
        self.assertEqual(self.status()["remaining"], 0)
        self.assertEqual(self.target.read_text(), "value01")
        self.assertEqual(self.cli(*self.args("resume")), "paused")
        self.assertEqual(self.target.read_text(), "value012")
        self.assertEqual(self.status()["remaining"], 0)

    def test_cannot_approve_runner_or_hook_edits(self):
        for name in ("hooks/hooks.json", "clawket/store.py"):
            self.save(root=str(Path.cwd()), write=[name], read=[])
            self.cli("plan", self.task, ok=False)

    def test_nested_project_does_not_get_a_second_writer(self):
        with patch.dict(os.environ, self.env):
            db = connect(self.root)
            self.addCleanup(db.close)
            claim(db, load(self.task), "run")
            child = self.root / "subproject"
            child.mkdir()
            self.save(root=str(child), read=[])
            with self.assertRaisesRegex(ValueError, "writer reserved"):
                claim(db, load(self.task), "run")
