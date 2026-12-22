"""Opt-in real process and SQLite stress test with deterministic host behavior."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class SerialStress(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("CLAWKET_STRESS") == "1", "opt-in 200 handoffs")
    def test_handoffs(self):
        self.exercise("proposal")
        self.exercise("tools")

    def exercise(self, mode):
        scratch = Path(".local/tmp").resolve()
        scratch.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=scratch) as tmp:
            base = Path(tmp)
            checkout = base / "project"
            checkout.mkdir()
            target = checkout / "counter"
            target.write_text("0")
            checker = base / "check.py"
            checker.write_text('import json, sys\nif int(json.load(sys.stdin)["counter"]) > 0: print("PASS")')
            shim = base / "codex"
            shim.write_text("""#!/usr/bin/env python3
import json, subprocess, sys
data = json.load(sys.stdin)
index = data["verified_steps"]
if data["step"] != str(index + 1):
    sys.exit(1)
if "files" in data:
    assert int(data["files"]["counter"]) == index
    answer = json.dumps({"changes": {"counter": str(index + 1)}})
else:
    key = "mcp_servers.clawket.args="
    cfg = next(s for s in sys.argv if s.startswith(key))
    args = json.loads(cfg[len(key):])
    messages = [
        ("read", {"path": "counter"}),
        ("edit", {"edits": [{"path": "counter", "old": str(index), "new": str(index + 1)}]}),
        ("verify", {}),
    ]
    calls = [json.dumps(dict(id=i, method="tools/call", params=dict(name=name, arguments=params)))
             for i, (name, params) in enumerate(messages)]
    output = subprocess.run([sys.executable, *args], input=chr(10).join(calls), text=True,
                            capture_output=True, check=True, timeout=30).stdout
    results = [json.loads(line)["result"] for line in output.splitlines()]
    assert all(not result["isError"] for result in results)
    assert json.loads(results[0]["content"][0]["text"])["content"] == str(index)
    assert results[2]["content"][0]["text"] == "PASS"
    answer = "READY"
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":answer}}))
print(json.dumps({"type":"turn.completed","usage":{"input_tokens":10, "output_tokens":3}}))
""")
            shim.chmod(0o700)
            task = base / "task.json"
            task.write_text(json.dumps(dict(
                root=str(checkout), host="codex", mode=mode, goal="increment", write=["counter"],
                steps=[dict(goal=str(n), check=str(checker)) for n in range(1, 202)],
                max_restarts=200)))
            env = dict(os.environ, TMPDIR=tmp, PATH=tmp + os.pathsep + os.environ["PATH"],
                       XDG_DATA_HOME=str(base / "state"))

            def cli(*args):
                p = subprocess.run([sys.executable, "-B", "-m", "clawket", *args], env=env,
                                   capture_output=True, timeout=360, text=True)
                self.assertEqual(p.returncode, 0, p.stderr[-800:])
                return p.stdout.strip()

            self.assertEqual(cli("run", task, "--approve", json.loads(cli("plan", task))["approval"]), "review")
            status = json.loads(cli("status", checkout))
            self.assertEqual((status["generation"], status["step"], status["remaining"]), (201, 201, 0))
            self.assertIsNone(status["child"])
            self.assertIsNone(status["owner"])
            self.assertEqual(target.read_text(), "201")
            self.assertEqual(status["reported_usage"], {"input": 2010, "output": 603})
            self.assertEqual([e["generation"] for e in status["events"] if e["action"] == "dispatch"],
                             list(range(1, 202)))
            self.assertEqual(cli("review", task, "--approve", json.loads(cli("plan", task))["approval"]), "done")
