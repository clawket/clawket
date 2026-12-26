"""Actual SessionStart shell hook and checkpoint command in isolated storage."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from clawket.interactive import scope
from test_handoff import git, trees

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "clawket/interactive.py"


class Interactive(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / ".local/tmp"
        scratch.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.repo, self.first, self.second = trees(self.base)
        self.root = self.first / "people"
        self.root.mkdir()
        self.db = self.base / "data/clawket-v4/state.sqlite"
        self.env = dict(PATH=os.environ["PATH"], HOME=str(self.base),
                        CODEX_THREAD_ID="host-session", CLAUDE_PLUGIN_ROOT=str(ROOT), PLUGIN_ROOT=str(ROOT),
                        XDG_DATA_HOME=str(self.base / "data"))
        self.command = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]["SessionStart"][0]["hooks"][0]["command"]

    def launch(self, n, root=None):
        root = root or self.root
        with patch.dict(os.environ, self.env, clear=True):
            return dict(self.env, CLAWKET_SCOPE=scope(root, "codex")[0], CLAWKET_PROJECT=str(root),
                        CLAWKET_INTERACTIVE=f"{n:032x}", CLAWKET_HOST="codex")

    def hook(self, env, cwd=None, **fields):
        cwd = cwd or self.root
        body = dict(cwd=str(cwd), session_id="host-session", hook_event_name="SessionStart",
                    source="startup", prompt="PRIVATE_MESSAGE")
        return subprocess.run(["/bin/sh", "-c", self.command], env=env, cwd=cwd,
                              input=json.dumps(body | fields), timeout=8, text=True,
                              capture_output=True, check=True).stdout

    def cli(self, env, *args):
        return subprocess.run([sys.executable, "-I", "-B", CLI, *args], cwd=self.root,
                              env=env, capture_output=True, text=True, timeout=10)

    def record(self, env, code=0):
        return self.cli(env, "checkpoint", "--result", "verified shape", "--decision", "keep curve",
                        "--next", "compare profile", "--", sys.executable, "-c",
                        f"import os;assert 'CLAWKET_INTERACTIVE' not in os.environ;print('PRIVATE_OUTPUT');exit({code})")

    def test_opt_in_and_no_transcript(self):
        env = self.launch(1)
        self.assertEqual(self.hook(self.env), "")
        self.assertEqual(self.hook(env, agent_id="child"), "")
        self.assertEqual(self.hook(env, source="resume"), "")
        self.assertEqual(self.hook(env, self.second), "")
        self.assertFalse(self.db.exists())
        self.assertIn("registered", self.hook(env))
        self.assertIn("registered", self.hook(env))
        self.assertNotEqual(self.record(env, 1).returncode, 0)
        self.assertEqual(json.loads(self.cli(env, "status").stdout)["checkpoints"], 0)
        self.assertNotEqual(self.record(dict(env, CODEX_THREAD_ID="child")).returncode, 0)
        self.assertEqual(self.record(env).returncode, 0)
        self.assertEqual(self.hook(self.env), "")
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM interactive_sessions").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)
            self.assertNotIn("PRIVATE_", str(list(db.iterdump())))
        self.assertNotEqual(self.record(dict(env, CLAWKET_MANAGED="1")).returncode, 0)

    def test_new_owner_and_isolation(self):
        first = self.launch(1)
        self.hook(first)
        self.assertEqual(self.record(first).returncode, 0)
        self.assertNotIn("keep curve", self.hook(self.launch(2, self.second), self.second))
        self.assertNotIn("keep curve", self.hook(self.launch(3, self.first), self.first))
        git(self.first, "checkout", "-qb", "different")
        self.assertNotIn("keep curve", self.hook(self.launch(4)))
        self.assertNotEqual(self.record(first).returncode, 0)
        git(self.first, "checkout", "-q", "first")
        second = self.launch(5)
        self.assertIn("keep curve", self.hook(second))
        self.assertNotEqual(self.record(first).returncode, 0)
        self.assertEqual(self.record(second).returncode, 0)

    def test_managed_overlap_and_recovery(self):
        env = self.launch(1)
        self.hook(env)
        with sqlite3.connect(self.db) as db:
            db.execute("""INSERT INTO jobs(id,root,policy,version,host,state,remaining)
                          VALUES ('job',?,'{}','1','codex','paused',1)""", (str(self.second),))
            db.execute("INSERT INTO linked_roots VALUES ('job',?)", (str(self.first),))
        self.assertEqual(self.hook(self.launch(2)), "")
        self.assertNotEqual(self.record(env).returncode, 0)
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE jobs SET state='done'")
        self.assertEqual(self.record(env).returncode, 0)
