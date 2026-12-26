"""Real Git registrations, SQLite, CLI and packaged SessionStart command."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import unittest

import test_runner

PLUGIN = Path(__file__).resolve().parents[1]


def git(root, *args):
    return subprocess.check_output(
        ["git", "-C", root, "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", *args],
        env=dict(PATH=os.defpath, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1"),
        text=True, timeout=10).strip()


def trees(base):
    repo = base / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    tree = git(repo, "write-tree")
    head = git(repo, "commit-tree", tree, "-m", "fixture")
    git(repo, "update-ref", "HEAD", head)
    roots = (base / "first", base / "second")
    for root in roots:
        git(repo, "worktree", "add", "-q", "-b", root.name, root)
    return repo, *roots


class Handoff(unittest.TestCase):
    setUp = test_runner.ManagedRun.setUp
    save = test_runner.ManagedRun.save
    args = test_runner.ManagedRun.args
    cli = test_runner.ManagedRun.cli
    status = test_runner.ManagedRun.status

    def start(self, **options):
        self.repo, self.root, self.next = trees(self.base)
        for path in (self.root, self.next, self.repo):
            (path / "target").write_text("value")
            (path / "ref").write_text("original")
        self.steps[0]["note"] = dict(decision="keep prefix", reason="compatibility", pending="suffix")
        self.save(root=str(self.root), worktrees=True, history=dict(title="PRIVATE", goal="PRIVATE"),
                  **({"max_restarts": 0} | options))
        result = self.cli(*self.args())
        self.job = self.status()["id"]
        return result

    def hook(self, root, host="codex", **fields):
        env = dict(self.env, CLAUDE_PLUGIN_ROOT=str(PLUGIN))
        if host == "codex":
            env["PLUGIN_ROOT"] = str(PLUGIN)
        else:
            env.pop("PLUGIN_ROOT", None)
        cfg = json.loads((PLUGIN / "hooks/hooks.json").read_text())
        cmd = cfg["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        payload = dict(session_id="fixture", hook_event_name="SessionStart", source="startup", cwd=str(root))
        return subprocess.run(["/bin/sh", "-c", cmd], input=json.dumps(payload | fields),
                              cwd=root, env=env, capture_output=True, check=True, timeout=5, text=True).stdout

    def resume(self, mode="resume"):
        approval = json.loads(self.cli("plan", "--job", self.job))["approval"]
        return self.cli(mode, "--job", self.job, "--approve", approval)

    def test_move_after_deletion_and_review_by_id(self):
        self.assertEqual(self.start(), "paused")
        context = self.hook(self.root)
        for key in ("keep prefix", "step 1", self.job):
            self.assertIn(key, context)
        for key in ("PRIVATE", "original", "value0", str(self.base), "print("):
            self.assertNotIn(key, context)
        for invalid in (dict(session_id=""), dict(source="fork"), dict(source="resume"), dict(agent_id="other"),
                        dict(cwd=str(self.next))):
            self.assertEqual(self.hook(self.root, **invalid), "")
        self.assertEqual(self.hook(self.root, host="claude"), "")
        self.assertEqual(self.hook(self.next), "")
        self.task.unlink()
        for step in self.steps:
            Path(step["check"]).unlink()
        git(self.repo, "worktree", "remove", "--force", self.root)
        self.assertFalse(self.root.exists())
        bind = ["--binding", "1", "--pr", "11"]
        def move(path, ok=False):
            self.cli("bind", self.job, path, *bind, ok=ok)
        move(self.next)
        (self.next / "target").write_text("value0")
        foreign = self.base / "project"
        git(foreign, "init", "-q")
        (foreign / "target").write_text("value0")
        move(foreign)
        alias = self.base / "alias"
        alias.symlink_to(self.next)
        move(alias)
        data = json.loads(self.cli("handoff", self.job))
        self.assertEqual(data["pending"], ["step 1"])
        self.assertIsNone(data["bindings"][0]["pr"])
        move(self.next, True)
        move(self.repo)
        self.root = self.next
        self.assertIn("keep prefix", self.hook(self.root))
        row = self.status()
        self.assertEqual((row["id"], row["step"], row["generation"], row["remaining"]), (self.job, 1, 1, 0))
        self.cli("resume", "--job", self.job, "--approve", "incorrect", ok=False)
        self.assertEqual(self.resume(), "review")
        self.assertEqual((self.root / "target").read_text(), "value01")
        self.assertEqual(self.resume("review"), "done")
        self.assertEqual(self.hook(self.root), "")
        self.cli("bind", self.job, "--pr", "12", "--binding", "2")
        data = json.loads(self.cli("handoff", self.job))
        self.assertEqual([b["pr"] for b in data["bindings"]], [11, 12])
        self.assertEqual(data["decisions"][0]["pending"], "suffix")
        self.assertEqual(data["pending"], [])
        self.assertEqual(sum(e["action"] == "passed" for e in self.status()["events"]), 6)

    def test_rotation_without_move(self):
        self.assertEqual(self.start(max_restarts=1), "review")
        self.assertEqual(self.status()["generation"], 2)
        self.assertEqual(len(json.loads(self.cli("handoff", self.job))["bindings"]), 1)
        self.cli("bind", self.job, self.next, "--binding", "1", ok=False)

    def test_busy_or_changed_binding_suppresses_context_and_move(self):
        self.start()
        (self.next / "target").write_text("value0")
        db = sqlite3.connect(self.base / "data/clawket-v4/state.sqlite", isolation_level=None)
        self.addCleanup(db.close)
        db.execute("UPDATE jobs SET owner=?", (os.getpid(),))
        self.assertEqual(self.hook(self.root), "")
        self.cli("bind", self.job, self.next, "--binding", "1", ok=False)
        self.cli("recover", self.root, self.job, "--confirm-stopped", ok=False)
        db.execute("UPDATE jobs SET owner=2147483647")
        self.assertEqual(self.cli("recover", self.root, self.job, "--confirm-stopped"), "paused")
        self.assertIn(self.job, self.hook(self.root))
        (self.root / "ref").write_text("changed")
        self.assertEqual(self.hook(self.root), "")
        (self.root / "ref").write_text("original")
        self.cli("bind", self.job, self.next, "--binding", "1")
        self.assertEqual(self.hook(self.root), "")
        self.assertIn(self.job, self.hook(self.next))
        git(self.next, "switch", "-q", "-c", "unrelated")
        self.assertEqual(self.hook(self.next), "")
        self.cli("plan", "--job", self.job, ok=False)

    def test_planned_pause_preserves_budget_and_approval(self):
        self.steps[0]["pause"] = True
        self.assertEqual(self.start(max_restarts=2), "paused")
        self.assertEqual(self.status()["stopped_at"], "planned_pause")
        (self.next / "target").write_text("value0")
        old = json.loads(self.cli("plan", "--job", self.job))["approval"]
        self.cli("bind", self.job, self.next, "--binding", "1")
        self.cli("resume", "--job", self.job, "--approve", old, ok=False)
        self.root = self.next
        self.assertEqual(self.status()["remaining"], 2)
        self.assertEqual(self.resume(), "review")

    def test_corrupt_verifier_or_pending_publication_denies_transfer(self):
        self.start()
        (self.next / "target").write_text("value0")
        db = sqlite3.connect(self.base / "data/clawket-v4/state.sqlite", isolation_level=None)
        self.addCleanup(db.close)
        db.execute("INSERT INTO publications VALUES (?, '{}', NULL)", (self.job,))
        self.assertEqual(self.hook(self.root), "")
        self.cli("bind", self.job, self.next, "--binding", "1", ok=False)
        db.execute("DELETE FROM publications")
        db.execute("UPDATE task_specs SET scripts='{}'")
        self.assertEqual(self.hook(self.root), "")
        self.cli("bind", self.job, self.next, "--binding", "1", ok=False)
        self.cli("plan", "--job", self.job, ok=False)
        self.assertEqual(self.status()["root"], str(self.root))

    def test_competing_binds_only_one_wins(self):
        self.start()
        for root in (self.next, self.repo):
            (root / "target").write_text("value0")
        import sys
        commands = [[sys.executable, "-B", "-m", "clawket", "bind", self.job, root, "--binding", "1"]
                    for root in (self.next, self.repo)]
        procs = [subprocess.Popen(cmd, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                 for cmd in commands]
        for proc in procs:
            proc.communicate(timeout=10)
        self.assertEqual(sorted(p.returncode for p in procs), [0, 1])
        data = json.loads(self.cli("handoff", self.job))
        self.assertEqual(len(data["bindings"]), 2)
        for root in (self.next, self.repo):
            self.assertEqual(self.job in self.hook(root), str(root) == data["root"])

    @unittest.skipUnless(os.getenv("CLAWKET_TEST_CMUX") == "1", "opt-in disposable cmux workspace")
    def test_cmux_uses_sqlite_job(self):
        import time
        self.start()
        self.task.unlink()
        for step in self.steps:
            Path(step["check"]).unlink()
        key = json.loads(self.cli("plan", "--job", self.job))["approval"]
        ticket = json.loads(self.cli("resume", "--job", self.job, "--approve", key, "--terminal", "cmux"))
        self.addCleanup(subprocess.run, ["cmux", "workspace", "close", ticket["workspace_id"]],
                        check=True, timeout=10)
        self.assertEqual(ticket["job_id"], self.job)
        for _ in range(60):
            row = self.status()
            if row["owner"] is None:
                break
            time.sleep(0.1)
        self.assertEqual((row["state"], row["step"]), ("review", 2))

    def test_deleted_review_source_still_blocks_publication(self):
        review = self.base / "review.py"
        review.write_text('print("REJECT")')
        self.start(review=str(review))
        self.task.unlink()
        review.unlink()
        (self.next / "target").write_text("value0")
        self.cli("bind", self.job, self.next, "--binding", "1")
        key = json.loads(self.cli("plan", "--job", self.job))["approval"]
        self.cli("resume", "--job", self.job, "--approve", key, ok=False)
        self.root = self.next
        row = self.status()
        self.assertEqual((row["state"], row["step"], row["stopped_at"]), ("paused", 1, "review"))
        self.assertEqual((self.root / "target").read_text(), "value0")
        self.assertTrue(any(e["action"] == "failed" and e["detail"]["kind"] == "review"
                            for e in row["events"]))

    def test_hook_is_read_only_even_without_a_database(self):
        self.assertEqual(self.hook(self.root), "")
        path = self.base / "data/clawket-v4/state.sqlite"
        self.assertFalse(path.parent.exists())
        self.start()
        snapshot = path.read_bytes()
        self.assertIn(self.job, self.hook(self.root))
        self.assertEqual(path.read_bytes(), snapshot)
        self.assertEqual(self.cli("cancel", self.root, self.job), "cancelled")
        self.assertEqual(self.hook(self.root), "")
