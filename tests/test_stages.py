"""Run the CLI through the packaged stdio bridge with deterministic local edits."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HOST = """
import json, os, subprocess, sys
data = json.load(sys.stdin)
batch = json.loads(os.environ["BATCHES"])[str(data["verified_steps"])]
if "reason" in batch:
    assert data["note"]["reason"] == batch["reason"] and data["evidence"]["inputs"]
key = "mcp_servers.clawket.args="
argv = json.loads(next(s[len(key):] for s in sys.argv if s.startswith(key)))
calls = []
for i, action in enumerate(batch["actions"]):
    name, args = "verify", {}
    if action:
        name = "edit"
        args = dict(edits=[dict(path=action[0], old=action[1], new=action[2])])
    calls.append(json.dumps(dict(id=i,method="tools/call",params=dict(name=name,arguments=args))))
subprocess.run([sys.executable,*argv],input=chr(10).join(calls),capture_output=True,text=True,
               check=True,timeout=8)
print(json.dumps(dict(type="item.completed",item=dict(type="agent_message",text="READY"))))
print(json.dumps(dict(type="turn.completed",usage=dict(input_tokens=10,cached_input_tokens=9,output_tokens=3))))
"""


class Stages(unittest.TestCase):
    def setUp(self):
        scratch = Path(".local/tmp").resolve()
        scratch.mkdir(exist_ok=True, parents=True)
        case = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(case.cleanup)
        base = self.base = Path(case.name)
        self.root = base / "work"
        self.root.mkdir()
        host = base / "codex"
        host.write_text(f"#!{sys.executable} -B\n" + HOST)
        host.chmod(0o700)
        self.env = dict(PATH=str(base), HOME=str(base), TMPDIR=str(base), XDG_DATA_HOME=str(base / "data"))
        self.task = base / "task.json"
        self.steps = []
        for name in ("frame", "style", "finish"):
            (self.root / name).write_text("0")
            check = base / (name + ".py")
            check.write_text(f'''import sys,json
n = int(json.load(sys.stdin)[{name!r}])
if n == 8:
    print("PASS")
else:
    print(json.dumps(dict(status="FAIL",rule="width",path={name!r},expected=8,actual=n)))
''')
            self.steps.append(dict(goal=name, write=[name], check=str(check)))
        self.steps[0]["handoff"] = False
        self.steps[1]["note"] = dict(decision="size 8", reason="align edges")
        self.config = dict(root=str(self.root), host="codex", goal="align", mode="tools",
                           write=["frame", "style", "finish"], steps=self.steps, max_restarts=1)
        self.task.write_text(json.dumps(self.config))
        self.both = [["frame", "0", "8"], None, ["style", "0", "8"], None]

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, "-B", "-m", "clawket", *args], text=True,
                                capture_output=True, timeout=14, env=self.env)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return result.stdout.strip()

    def attempt(self, batch, mode="run", ok=True):
        self.env["BATCHES"] = json.dumps({0: dict(actions=batch),
                                           2: dict(reason="align edges", actions=[["finish", "0", "8"], None])})
        key = json.loads(self.cli("plan", self.task))["approval"]
        return self.cli(mode, self.task, "--approve", key, ok=ok)

    def test_inline_then_fresh_counts_only_actual_restarts(self):
        batch = [["frame", "0", "2"], None, ["frame", "2", "5"], None,
                 ["frame", "5", "8"], None, *self.both[2:]]
        self.assertEqual(self.attempt(batch), "review")
        status = json.loads(self.cli("status", self.root, "--sessions"))
        self.assertEqual([s["step"] for s in status["sessions"]], [1, 3])
        self.assertEqual((status["step"], status["remaining"], status["generation"]), (3, 0, 2))
        self.assertEqual(status["metrics"]["convergence"], dict(improved=1, compared=1, rate=1))
        self.assertEqual(status["metrics"]["prefilter"], dict(rejected=2, tested=5, rate=0.4))
        self.assertIsNone(status["metrics"]["tokens_to_pass"])
        self.assertEqual(self.attempt([], mode="review"), "done")
        final = json.loads(self.cli("status", self.root, "--brief"))
        self.assertEqual(final["metrics"]["tokens_to_pass"], 26)
        self.assertEqual(final["metrics"]["prefilter"], status["metrics"]["prefilter"])
        self.assertEqual([p.read_text() for p in self.root.iterdir()], ["8"] * 3)

    def test_sqlite_keeps_grouped_decisions_only_after_publication(self):
        from test_handoff import git
        git(self.root, "init", "-q")
        self.steps[0]["note"] = dict(decision="frame", reason="first")
        self.steps[1]["pause"] = True
        self.task.write_text(json.dumps(dict(self.config, worktrees=True)))
        self.attempt(self.both[:2], ok=False)
        job = json.loads(self.cli("status", self.root))["id"]
        self.assertEqual(json.loads(self.cli("handoff", job))["decisions"], [])
        self.assertEqual(self.attempt(self.both, mode="resume"), "paused")
        data = json.loads(self.cli("handoff", job))
        self.assertEqual([n["decision"] for n in data["decisions"]], ["frame", "size 8"])
        self.assertEqual(data["pending"], ["finish"])
        self.task.unlink()
        for step in self.steps:
            Path(step["check"]).unlink()
        key = json.loads(self.cli("plan", "--job", job))["approval"]
        self.assertEqual(self.cli("resume", "--job", job, "--approve", key), "review")

    def test_early_ready_and_unchanged_verification_do_not_publish(self):
        self.attempt(self.both[:2], ok=False)
        self.assertEqual((self.root / "frame").read_text(), "0")
        self.attempt([["frame", "0", "8"], None, ["style", "0", "1"], None, None], "resume", ok=False)
        status = json.loads(self.cli("status", self.root))
        self.assertEqual((status["state"], status.get("stopped_at"), status["step"],
                          status["child"], status["owner"]), ("paused", "repeated_failure", 0, None, None))
        self.assertEqual([p.read_text() for p in self.root.iterdir()], ["0"] * 3)
        self.assertEqual(self.attempt(self.both, "resume"), "review")
        self.assertEqual(self.attempt([], "review"), "done")
        self.assertIsNone(json.loads(self.cli("status", self.root))["metrics"]["tokens_to_pass"])

    def test_later_edit_cannot_break_an_earlier_invariant(self):
        self.steps[1]["write"].append("frame")
        self.task.write_text(json.dumps(self.config))
        self.attempt([*self.both[:3], ["frame", "8", "2"], None], ok=False)
        self.assertEqual([p.read_text() for p in self.root.iterdir()], ["0"] * 3)
        self.assertEqual(json.loads(self.cli("status", self.root))["metrics"]["prefilter"]["rejected"], 1)

    def test_handoff_note_failure_is_a_rejected_trial(self):
        step = dict(self.steps[0], handoff=True, note="style")
        self.task.write_text(json.dumps(dict(self.config, steps=[step])))
        self.attempt(self.both[:2], ok=False)
        status = json.loads(self.cli("status", self.root, "--brief"))
        self.assertEqual(status["metrics"]["prefilter"], dict(tested=1, rejected=1, rate=1))
        self.assertEqual((self.root / "frame").read_text(), "0")

    def test_rejected_draft_skips_renderer_and_review(self):
        marker = self.base / "unexpected"
        render = self.base / "render.py"
        render.write_text(f'open({str(marker)!r},"w").close()\nprint(\'{{"metrics":{{"error":1}}}}\')')
        review = self.base / "review.py"
        review.write_text(f'open({str(marker)!r},"w").close()\nprint("PASS")')
        step = dict(self.steps[0], handoff=True, evidence=dict(script=str(render)))
        self.task.write_text(json.dumps(dict(self.config, steps=[step], review=str(review))))
        self.attempt([["frame", "0", "7"], None], ok=False)
        self.assertFalse(marker.exists())
        self.assertEqual((self.root / "frame").read_text(), "0")
