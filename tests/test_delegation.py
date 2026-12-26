"""A delegation starts later tasks, and only the ones it describes."""
import json
import os
import sqlite3
import subprocess
import time
import unittest

from test_runner import ManagedRun as Base


class Delegation(Base):
    def setUp(self):
        super().setUp()
        self.review = self.base / "review.py"
        self.review.write_text('import json,sys\nif json.load(sys.stdin)["target"] == "value01": print("PASS")')
        self.save(review=str(self.review))
        self.path = self.base / "grant.json"
        self.grant = dict(root=str(self.root), goal="Append the two approved values", hosts=["codex"],
                          write=["target"], read=["ref"], required=["target", "ref"], checks=[s["check"] for s in self.steps],
                          review=str(self.review), max_runs=2, max_restarts=1, expires_hours=1)

    def delegate(self, **edits):
        self.path.write_text(json.dumps(dict(self.grant, **edits)))
        approval = json.loads(self.cli("delegate", self.path))["approval"]
        return json.loads(self.cli("delegate", self.path, "--approve", approval))["delegated"]

    def start(self, token, mode="run", ok=True):
        return self.cli(mode, self.task, "--delegated", token, ok=ok)

    def db(self, sql, *args):
        with sqlite3.connect(self.base / "data/clawket-v4/state.sqlite") as db:
            return db.execute(sql, args).fetchall()

    def test_runs_to_done_and_records_the_delegation(self):
        token = self.delegate()
        self.assertEqual(self.start(token), "done")
        row = self.status()
        self.assertEqual((row["state"], row["delegated"]), ("done", token))
        self.assertEqual(self.target.read_text(), "value01")

    def test_out_of_scope_tasks_never_start_or_spend_a_run(self):
        token = self.delegate()
        original = dict(self.config)
        (self.root / "secret").write_text("private")
        other = self.base / "other.py"
        other.write_text('print("PASS")')
        for edits in (dict(read=["ref", "secret"]), dict(write=["target", "secret"]), dict(host="claude"),
                      dict(model="costly"), dict(max_restarts=2), dict(backup=True), dict(review=str(other)),
                      dict(history=dict(title="a", goal="b")),
                      dict(steps=[dict(self.steps[0], check=str(other))]),
                      dict(read=[])):
            self.config = dict(original)
            self.save(**edits)
            self.start(token, ok=False)
        self.config = dict(original)
        del self.config["review"]
        self.save()
        self.start(token, ok=False)
        self.assertEqual(self.cli("status", self.root), "no managed task")
        self.assertEqual(self.target.read_text(), "value")
        self.assertEqual(self.db("SELECT remaining FROM delegations"), [(2,)])

    def test_fixed_root_delegation_cannot_opt_into_worktree_sharing(self):
        from test_handoff import git
        git(self.root, "init", "-q")
        token = self.delegate()
        self.save(worktrees=True)
        self.cli("plan", self.task)
        self.start(token, ok=False)
        self.assertEqual(self.db("SELECT remaining FROM delegations"), [(2,)])
        self.assertEqual(self.db("SELECT job FROM task_specs"), [])

    def test_linked_labels_keep_their_directories(self):
        links = {}
        for label in ("api", "web"):
            (self.base / label).mkdir()
            (self.base / label / "config").write_text(label)
            links[label] = str(self.base / label)
        paths = ["ref", "@api/config", "@web/config"]
        token = self.delegate(roots=links, read=paths, required=["target", *paths])
        self.save(read=paths, roots={"api": links["web"], "web": links["api"]})
        self.start(token, ok=False)
        self.assertEqual(self.target.read_text(), "value")
        self.save(roots=links)
        self.assertEqual(self.start(token), "done")

    def test_one_step_task_still_faces_every_agreed_check(self):
        rejecting = self.base / "extra.py"
        rejecting.write_text('import json,sys\nif json.load(sys.stdin)["ref"] == "ready": print("PASS")')
        self.review.write_text('import json,sys\nif json.load(sys.stdin)["target"] == "value0": print("PASS")')
        token = self.delegate(checks=[self.steps[0]["check"], str(rejecting)])
        self.save(steps=self.steps[:1])
        self.start(token, ok=False)
        self.assertEqual(self.target.read_text(), "value")
        (self.root / "ref").write_text("ready")
        self.assertEqual(self.start(token, "resume"), "done")
        self.assertEqual(self.target.read_text(), "value0")
        rejecting.write_text('print("PASS")')
        self.cli("run", self.task, "--delegated", token, ok=False)

    def test_evidence_script_cannot_stand_in_for_a_check(self):
        measure = self.base / "measure.py"
        measure.write_text("print('PASS')")
        token = self.delegate(evidence=[str(measure)])
        self.save(steps=[dict(self.steps[0], check=str(measure))])
        self.start(token, ok=False)
        self.assertEqual(self.cli("status", self.root), "no managed task")

    def test_unusable_scripts_are_refused_before_approval(self):
        for source in ("def (", "", self.base.joinpath("check0.py").read_text()):
            self.review.write_text(source)
            self.path.write_text(json.dumps(self.grant))
            self.cli("delegate", self.path, ok=False)

    def test_changed_check_is_refused(self):
        token = self.delegate()
        self.review.write_text('print("PASS")')
        self.start(token, ok=False)
        self.assertEqual(self.target.read_text(), "value")

    def test_folder_grant_does_not_match_a_sibling_prefix(self):
        for name in ("src", "src2"):
            (self.root / name).mkdir()
            (self.root / name / "a").write_text("x")
        token = self.delegate(read=["ref", "src/"], required=["target"])
        self.save(read=["src2/a"])
        self.start(token, ok=False)
        self.save(read=["src/a"])
        self.assertEqual(self.start(token), "done")

    def test_retries_stop_at_the_limit_and_same_approval_cannot_refill(self):
        token = self.delegate()
        self.save(goal="host_error")
        self.start(token, ok=False)
        self.assertEqual(self.status()["state"], "paused")
        self.start(token, "resume", ok=False)
        self.assertEqual(self.db("SELECT remaining FROM delegations"), [(0,)])
        dispatches = self.status()["dispatches"]
        self.start(token, "resume", ok=False)
        self.assertEqual(self.status()["dispatches"], dispatches)
        approval = json.loads(self.cli("delegate", self.path))["approval"]
        self.cli("delegate", self.path, "--approve", approval, ok=False)
        # The person can still take over with the ordinary approval.
        self.cli(*self.args("resume"), ok=False)
        self.assertEqual(self.status()["dispatches"], dispatches + 1)
        self.assertIsNone(self.status()["delegated"])

    def test_expiry_revocation_and_unapproved_terms(self):
        token = self.delegate()
        self.db("UPDATE delegations SET expires=0")
        self.start(token, ok=False)
        token = self.delegate(max_runs=1)
        self.cli("revoke", self.root, token)
        self.start(token, ok=False)
        self.start("missing", ok=False)
        self.path.write_text(json.dumps(dict(self.grant, max_runs=3)))
        self.cli("delegate", self.path, "--approve", "0" * 64, ok=False)
        (self.root / "dir").mkdir()
        (self.base / "ui").mkdir()
        for edits in (dict(write=["../x"]), dict(write=[".git/"]), dict(max_runs=0), dict(expires_hours=999),
                      dict(allow=["shell"]), dict(checks=[]), dict(review=self.steps[0]["check"]), dict(extra=1),
                      dict(required=["other"]),
                      dict(write=["target", "dir/"], required=["dir"]), dict(roots={"API": str(self.base / "ui")}),
                      dict(roots={"sub": str(self.root / "dir")})):
            self.path.write_text(json.dumps(dict(self.grant, **edits)))
            self.cli("delegate", self.path, ok=False)
        self.assertEqual(self.target.read_text(), "value")

    @unittest.skipUnless(os.environ.get("CLAWKET_TEST_CMUX") == "1", "opt-in disposable cmux workspace")
    def test_real_cmux_start(self):
        token = self.delegate()
        receipt = json.loads(self.cli("run", self.task, "--delegated", token, "--terminal", "cmux"))
        for _ in range(80):
            row = self.status()
            if row["owner"] is None:
                break
            time.sleep(0.1)
        subprocess.run(["cmux", "workspace", "close", receipt["workspace_id"]], check=True, timeout=10)
        self.assertEqual((row["id"], row["state"], row["delegated"]), (receipt["job_id"], "done", token))
        self.assertEqual(self.db("SELECT remaining FROM delegations"), [(1,)])


# Reuse the fixture without running its cases twice.
for name in [n for n in dir(Base) if n.startswith("test_")]:
    setattr(Delegation, name, None)
del Base

if __name__ == "__main__":
    unittest.main()
