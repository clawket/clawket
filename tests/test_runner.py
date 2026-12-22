"""Exercise the public commands against a real filesystem, SQLite and child processes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from clawket import runner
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
if data["goal"] == "paired":
    changes["@ui/target"] = data["files"]["@ui/target"] + str(step)
if data["goal"] == "escape":
    changes["ref"] = "changed"
if data["goal"] == "repeat":
    changes["target"] = data["files"]["target"]
print(json.dumps({"type":"item.completed", "item":{"type":"agent_message",
                  "text":json.dumps({"changes":changes})}}))
counts = {"input_tokens":100,"output_tokens":4}
if data["goal"] in ("cache", "host_error"):
    counts["cached_input_tokens"] = 95
if data["goal"] == "unreported" and step:
    counts = {}
print(json.dumps({"type":"turn.completed","usage":counts}))
if data["goal"] == "host_error":
    sys.exit(2)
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

    def test_reports_count_real_dispatches_not_manual_review(self):
        self.save(goal="cache", model="test-model")
        self.assertEqual(self.cli(*self.args()), "review")
        self.assertEqual(self.cli(*self.args("review")), "done")
        small = json.loads(self.cli("status", self.root, "--brief"))
        detailed = json.loads(self.cli("status", self.root, "--sessions"))
        sessions = detailed.pop("sessions")
        self.assertEqual(small, detailed)
        self.assertNotIn("events", small)
        self.assertNotIn(str(self.root), json.dumps(small))
        self.assertEqual((small["dispatches"], small["total_steps"], small["uncached_input"]), (2, 2, 10))
        self.assertEqual(small["model"], "test-model")
        self.assertEqual(small["reported_usage"], {"input": 200, "cached": 190, "output": 8})
        self.assertEqual(small["metrics"]["tokens_to_pass"], 208)
        self.assertEqual(small["metrics"]["prefilter"], dict(tested=2, rejected=0, rate=0))
        self.assertIsNone(small["metrics"]["convergence"]["rate"])
        self.assertEqual([s["step"] for s in sessions], [1, 2])
        self.assertEqual([s["result"] for s in sessions], ["checkpoint", "review"])
        self.assertEqual([s["uncached_input"] for s in sessions], [5, 5])
        self.assertTrue(all(s["elapsed_seconds"] >= 0 for s in sessions))

    def test_local_history_keeps_review_state_and_all_jobs_separate(self):
        note = dict(title="서식 수정", goal="줄 간격 통일", milestones=["본문 간격", "제목 간격"])
        self.save(goal="cache", history=note)
        approval = self.args()
        self.save(history=dict(note, title="changed"))
        self.cli(*approval, ok=False)
        self.assertEqual(json.loads(self.cli("history", self.root)), [])
        self.save(history=note)
        self.assertEqual(self.cli(*approval), "review")
        row, = json.loads(self.cli("history", self.root))
        self.assertEqual((row["title"], row["goal"]), (note["title"], note["goal"]))
        self.assertIn("Awaiting manual review", row["result_summary"])
        self.assertNotIn(note["title"], self.cli("status", self.root))
        self.assertNotIn(note["title"], self.cli("status", self.root, "--sessions"))
        self.cli(*self.args("review"))
        first = row["id"]
        self.save(goal="host_error", history=dict(note, title="retry"))
        self.cli(*self.args(), ok=False)
        newest, = json.loads(self.cli("history", self.root, "--limit", "1"))
        self.assertEqual(newest["state"], "paused")
        self.assertIn("host_or_tool", newest["result_summary"])
        self.assertNotIn(note["milestones"][0], newest["result_summary"])
        self.cli("cancel", self.root, newest["id"])
        self.task.unlink()
        self.target.unlink()
        older, = json.loads(self.cli("history", self.root, "--before", newest["id"]))
        self.assertEqual(older["id"], first)
        self.assertIn("Manual review accepted", older["result_summary"])
        self.assertIn("제목 간격", older["result_summary"])
        all_rows = json.loads(self.cli("history", "--all"))
        self.assertEqual([r["state"] for r in all_rows], ["cancelled", "done"])
        detail, = json.loads(self.cli("history", self.root, "--job", first))
        self.assertEqual(detail["applied_milestones"], note["milestones"])
        self.assertEqual(len(detail["sessions"]), 2)
        self.assertEqual(detail["reported_usage"], dict(input=200, cached=190, output=8))
        self.assertNotIn("value01", json.dumps(detail))

    def test_history_never_credits_a_draft_or_duplicates_a_resume(self):
        note = dict(title="two steps", goal="do both", milestones=["first edit", "final edit"])
        self.save(max_restarts=0, history=note)
        self.assertEqual(self.cli(*self.args()), "paused")
        first, = json.loads(self.cli("history", self.root))
        self.assertIn("first edit", first["result_summary"])
        self.assertNotIn("final edit", json.dumps(first))
        self.assertEqual(self.cli(*self.args("resume")), "review")
        row, = json.loads(self.cli("history", self.root))
        self.assertEqual(row["id"], first["id"])
        self.assertIn("final edit", row["result_summary"])

    def test_partial_counts_never_infer_missing_cache_or_charges(self):
        self.save(goal="unreported")
        self.cli(*self.args())
        row = self.status()
        self.assertEqual(row["reported_usage"], {"input": 100, "output": 4})
        self.assertNotIn("uncached_input", row)
        self.assertEqual(row["missing_reports"], {"input": 1, "cached": 2, "output": 1})
        self.cli(*self.args("review"))
        self.assertIsNone(self.status()["metrics"]["tokens_to_pass"])

    def test_nonzero_host_exit_preserves_usage_without_publication(self):
        self.save(goal="host_error")
        self.cli(*self.args(), ok=False)
        row = json.loads(self.cli("status", self.root, "--sessions"))
        self.assertEqual((row["state"], row["stopped_at"]), ("paused", "host_or_tool"))
        self.assertEqual(row["reported_usage"], {"input": 100, "cached": 95, "output": 4})
        self.assertEqual(row["sessions"][0]["result"], "paused")
        self.assertEqual(self.target.read_text(), "value")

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
        self.assertEqual(self.status()["stopped_at"], "restart_limit")
        self.assertEqual(self.target.read_text(), "value0")
        self.assertEqual(self.cli(*self.args("resume")), "done")

    def test_one_writer_and_one_handoff_across_projects(self):
        other = self.base / "ui"
        other.mkdir()
        (other / "target").write_text("panel")
        self.save(roots={"ui": str(other)}, goal="paired", write=["target", "@ui/target"])
        for i, step in enumerate(self.steps):
            expected = ("panel0", "panel01")[i]
            Path(step["check"]).write_text("import json,sys\nobj=json.load(sys.stdin)\n"
                f"if obj['@ui/target'].startswith('{expected}') and "
                "obj['target'][5:] == obj['@ui/target'][5:]: print('PASS')")
        self.assertEqual(self.cli(*self.args()), "review")
        self.assertEqual(self.status(), json.loads(self.cli("status", other)))
        self.assertEqual(self.target.read_text(), "value01")
        self.assertEqual((other / "target").read_text(), "panel01")
        self.cli(*self.args(), ok=False)
        self.assertEqual(self.cli(*self.args("review")), "done")

    def test_busy_linked_root_cannot_partially_reserve(self):
        other = self.base / "ui"
        other.mkdir()
        (other / "target").write_text("panel")
        first = load(self.task)
        self.task = self.base / "second.json"
        self.save(root=str(other), read=[])
        second = load(self.task)
        self.task = self.base / "combined.json"
        self.save(root=str(self.root), roots={"ui": str(other)}, write=["target", "@ui/target"])
        combined = load(self.task)
        with patch.dict(os.environ, self.env):
            db = connect(*combined.projects)
            self.addCleanup(db.close)
            active = claim(db, second, "run")
            with self.assertRaisesRegex(ValueError, "writer reserved"):
                claim(db, combined, "run")
            self.assertIsNone(latest(db, self.root))
            solo = claim(db, first, "run")
            self.assertNotEqual(solo.id, active.id)
            solo.event("cancelled", state="cancelled", owner=None)
            active.event("cancelled", state="cancelled", owner=None)
            paired = claim(db, combined, "run")
            with self.assertRaisesRegex(ValueError, "writer reserved"):
                claim(db, second, "run")
            paired.event("paused", state="paused", owner=None)
            with self.assertRaisesRegex(ValueError, "unfinished"):
                claim(db, second, "run")
            self.assertEqual(control(db, other, "cancel", paired.id), "cancelled")
            self.assertEqual(latest(db, self.root)["state"], "cancelled")

    def test_linked_project_alias_and_storage_protections(self):
        other = self.base / "ui"
        other.mkdir()
        nested = self.root / "nested"
        nested.mkdir()
        linked = self.base / "alias"
        linked.symlink_to(self.root)
        for invalid in (self.root, nested, linked, self.base):
            self.save(roots={"ui": str(invalid)}, write=["target", "@ui/target"])
            self.cli("plan", self.task, ok=False)
        for name in ("@missing/file", "@ui/../target", "@ui/.env", "@ui//target", "@ui/AGENTS.md"):
            self.save(roots={"ui": str(other)}, write=["target", name])
            self.cli("plan", self.task, ok=False)
        self.save(roots={"ui": str(other)}, write=["target", "@ui/target"])
        self.env["XDG_DATA_HOME"] = str(other / "state")
        self.cli(*self.args(), ok=False)
        self.assertFalse((other / "state").exists())
        check = other / "check.py"
        check.write_text("print('PASS')")
        self.save(steps=[dict(goal="invalid", check=str(check))])
        self.cli("plan", self.task, ok=False)

    def test_bad_review_blocks_publication(self):
        review = self.base / "review.py"
        review.write_text('print("FAIL")')
        self.save(steps=self.steps[:1], review=str(review))
        self.cli(*self.args(), ok=False)
        self.assertEqual(self.target.read_text(), "value")
        self.assertEqual(self.status()["state"], "paused")
        self.assertEqual(self.status()["metrics"]["prefilter"]["rejected"], 0)
        self.assertIsNone(self.status()["metrics"]["tokens_to_pass"])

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

    def test_approved_future_file_cannot_be_published_early(self):
        self.steps[0]["write"] = ["target"]
        self.steps[1]["write"] = ["ref"]
        self.save(goal="escape", read=[], write=["target", "ref"])
        self.cli(*self.args(), ok=False)
        self.assertEqual(self.status()["step"], 0)
        self.assertEqual(self.target.read_text(), "value")
        self.assertEqual((self.root / "ref").read_text(), "original")
        self.assertEqual(self.cli("cancel", self.root, self.status()["id"]), "cancelled")

        # A valid first step cannot authorize editing a locked path in the second.
        self.save(goal="append")
        self.cli(*self.args(), ok=False)
        self.assertEqual(self.status()["step"], 1)
        self.assertEqual(self.target.read_text(), "value0")
        self.assertEqual((self.root / "ref").read_text(), "original")

    def test_ambiguous_or_expanded_step_permissions_are_rejected(self):
        for fields in (dict(write=[]), dict(write=["ref"]), dict(write=["target", "target"]),
                       dict(write=["target"]), dict(handoff=False), dict(handoff="false"),
                       dict(note="secret"), dict(note={"decision": "missing reason"})):
            with self.subTest(fields=fields):
                self.save(steps=[self.steps[0] | fields, self.steps[1]])
                self.cli("plan", self.task, ok=False)
        self.save(steps=[self.steps[0] | dict(handoff=False)], mode="tools")
        self.cli("plan", self.task, ok=False)

    def test_handoff_note_and_latest_check_are_bound_to_confirmed_inputs(self):
        note = {"decision": "keep spaces", "reason": "fixed width", "pending": "check total"}
        (self.root / "ref").write_text(json.dumps(note))
        self.steps[0]["note"] = "ref"
        self.save(max_restarts=0)
        self.assertEqual(self.cli(*self.args()), "paused")
        first = self.status()
        self.assertNotIn("fixed width", json.dumps(first))
        from clawket.plan import prompt
        req = json.loads(prompt(load(self.task), 1))
        self.assertEqual(req["note"], note)
        proof = next(e["detail"] for e in first["events"] if e["action"] == "passed")
        self.assertEqual(req["evidence"], {k: proof[k] for k in ("check", "inputs")})
        self.assertEqual(self.cli(*self.args("resume")), "review")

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

    def interrupt_with_descendant(self, *, exits):
        self.save(goal="hang", mode="tools")
        stop, alive = runner.stop_group, runner.alive

        def stop_then_linger(proc):
            stop(proc)
            # The host exited, but its bridge may still be waiting to be reaped.
            probes = iter([True])
            state.side_effect = lambda pid: next(probes, not exits)

        with patch.dict(os.environ, self.env), patch.object(tempfile, "tempdir", str(self.base)), \
                patch.object(runner, "alive", side_effect=alive) as state, \
                patch.object(runner, "stop_group", side_effect=stop_then_linger), \
                patch.object(runner.Workspace, "poll", side_effect=runner.RepeatedFailure("unchanged")):
            db = connect(self.root)
            self.addCleanup(db.close)
            with self.assertRaises(runner.RepeatedFailure):
                runner.run(db, load(self.task), "run")
        self.assertEqual(self.target.read_text(), "value")
        return self.status()

    def test_delayed_bridge_exit_preserves_pause_reason(self):
        row = self.interrupt_with_descendant(exits=True)
        self.assertEqual((row["state"], row.get("stopped_at"), row["child"], row["owner"]),
                         ("paused", "repeated_failure", None, None))

    def test_unconfirmed_bridge_exit_keeps_reservation(self):
        row = self.interrupt_with_descendant(exits=False)
        self.assertTrue(row["child"] and row["owner"])
        self.cli(*self.args("resume"), ok=False)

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
