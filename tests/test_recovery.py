"""Interrupt real publications after a first replace or create, across two roots."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest


INTERRUPT = """
import os,sys
from clawket.__main__ import main
replace = os.replace
def interrupt(src, dst, **kwargs):
    if dst == "second":
        if os.getenv("CRASH"):
            os._exit(77)
        raise OSError("simulated second replacement failure")
    return replace(src, dst, **kwargs)
os.replace = interrupt
main()
"""

CRASH_AFTER_STAGING = """
import os,sys
from clawket import recovery, runner
from clawket.__main__ import main
def crash(*a, **kw):
    os._exit(77)
runner.prepare = recovery.publish = crash
main()
"""


class PublicationRecovery(unittest.TestCase):
    def setUp(self):
        scratch = Path(".local/tmp").resolve()
        scratch.mkdir(exist_ok=True, parents=True)
        fixture = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(fixture.cleanup)
        self.base = base = Path(fixture.name)
        self.root, self.ui = base / "core", base / "ui"
        self.root.mkdir()
        self.ui.mkdir()
        self.first = self.root / "first"
        self.first.write_bytes(b"private original\r\n")
        self.first.chmod(0o750)
        (self.ui / "second").write_text("untouched")
        check = base / "check.py"
        check.write_text('import json,sys\nif set(json.load(sys.stdin).values()) == {"A", "B"}: print("PASS")')
        host = base / "codex"
        host.write_text(f"#!{sys.executable} -B\n" + """
import json,sys
json.load(sys.stdin)
text = json.dumps({"changes":{"first":"A","@ui/second":"B"}})
print(json.dumps(dict(type="item.completed",item=dict(type="agent_message",text=text))))
print(json.dumps(dict(type="turn.completed")))
""")
        host.chmod(0o700)
        self.env = dict(PATH=str(base), HOME=str(base), XDG_DATA_HOME=str(base / "data"), TMPDIR=str(base))
        self.storage = base / "data/clawket-v4"
        self.task = base / "task.json"
        self.config = dict(root=str(self.root), roots=dict(ui=str(self.ui)), host="codex", goal="pair",
                           steps=[dict(goal="both", check=str(check))], write=["first", "@ui/second"])

    def cli(self, *args, ok=True):
        proc = subprocess.run([sys.executable, "-B", "-m", "clawket", *args], env=self.env,
                              timeout=12, capture_output=True, text=True)
        self.assertEqual(proc.returncode == 0, ok, proc.stdout + proc.stderr)
        return proc.stdout.strip()

    def approval(self):
        return json.loads(self.cli("plan", self.task))["approval"]

    def interrupt(self, *, backup=True, crash=False):
        self.task.write_text(json.dumps(dict(self.config, backup=backup)))
        proc = subprocess.run([sys.executable, "-B", "-c", INTERRUPT, "run", self.task,
                               "--approve", self.approval()], capture_output=True, text=True,
                              env=self.env | ({"CRASH": "1"} if crash else {}), timeout=12)
        self.assertEqual(proc.returncode, 77 if crash else 1, proc.stderr)
        status = json.loads(self.cli("status", self.ui))
        self.assertEqual(status["step"], 0)
        self.assertEqual(status["publication"]["counts"], {"applied": 1, "original": 1})
        self.assertNotIn("private original", json.dumps(status))
        self.assertEqual(self.first.read_text(), "A")
        self.assertEqual((self.ui / "second").read_text(), "untouched")
        self.job = status["id"]
        self.restore = ["resolve", self.ui, self.job, "--restore"]
        self.keep = ["resolve", self.root, self.job, "--keep"]
        self.assertNotIn(b"private original", (self.storage / "state.sqlite").read_bytes())
        self.assertEqual(status["state"], "publishing" if crash else "paused")

    def test_partial_replace_requires_inspection_then_restores_original(self):
        self.config["history"] = dict(title="Paired changes", goal="Synchronize", milestones=["Both ready"])
        self.interrupt()
        item, = json.loads(self.cli("history", self.ui, "--job", self.job))
        self.assertEqual(item["title"], "Paired changes")
        self.assertEqual(item["applied_milestones"], [])
        self.assertTrue(item["publication_pending"])
        self.assertNotIn("Both ready", item["result_summary"])
        self.assertNotIn("private original", json.dumps(item))
        backup, = self.storage.glob("originals-*")
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
        brief = json.loads(self.cli("status", self.root, "--brief"))
        self.assertNotIn("files", brief["publication"])
        self.cli("resume", self.task, "--approve", self.approval(), ok=False)
        self.cli("cancel", self.root, self.job, ok=False)
        preview = json.loads(self.cli(*self.restore))
        self.assertIn("+private original\r\n", preview["diff"]["first"])
        self.cli(*self.keep, "--approve", preview["approval"], ok=False)
        self.assertEqual(self.first.read_text(), "A")
        self.cli(*self.restore, "--approve", preview["approval"])
        self.assertEqual(self.first.read_bytes(), b"private original\r\n")
        self.assertEqual(stat.S_IMODE(self.first.stat().st_mode), 0o750)
        self.assertFalse(backup.exists())
        self.cli(*self.restore, "--approve", preview["approval"], ok=False)
        self.assertEqual(self.cli("resume", self.task, "--approve", self.approval()), "review")
        self.assertFalse(list(self.storage.glob("originals-*")))
        self.assertEqual((self.ui / "second").read_text(), "B")

    def test_external_edits_and_stale_choice_are_never_overwritten(self):
        self.interrupt()
        undo = json.loads(self.cli(*self.restore))["approval"]
        keep = json.loads(self.cli(*self.keep))["approval"]
        self.first.write_text("independent work")
        self.cli(*self.restore, "--approve", undo, ok=False)
        self.cli(*self.keep, "--approve", keep, ok=False)
        status = json.loads(self.cli("status", self.root))
        self.assertEqual(status["publication"]["files"]["first"]["state"], "conflict")
        keep = json.loads(self.cli(*self.keep))["approval"]
        self.assertEqual(json.loads(self.cli(*self.keep, "--approve", keep))["state"], "cancelled")
        self.assertEqual(self.first.read_text(), "independent work")
        self.assertFalse(list(self.storage.glob("originals-*")))

    def test_same_bytes_in_another_file_do_not_permit_deletion(self):
        self.first.unlink()
        self.interrupt()
        undo = json.loads(self.cli(*self.restore))["approval"]
        self.first.rename(self.root / "old")
        self.first.write_text("A")
        self.cli(*self.restore, "--approve", undo, ok=False)
        self.assertTrue(self.first.is_file())

    def test_no_raw_backup_by_default(self):
        self.interrupt(backup=False)
        self.assertFalse(list(self.storage.glob("originals-*")))
        self.cli(*self.restore, ok=False)
        keep = json.loads(self.cli(*self.keep))["approval"]
        self.cli(*self.keep, "--approve", keep)
        self.assertEqual(self.first.read_text(), "A")

    def test_crash_requires_recover_and_explicit_undo_of_creation(self):
        self.first.unlink()
        self.interrupt(crash=True)
        self.cli(*self.restore, ok=False)
        self.assertEqual(self.cli("recover", self.root, self.job, "--confirm-stopped"), "paused")
        preview = json.loads(self.cli(*self.restore))
        self.assertTrue(preview["files"]["first"]["created"])
        self.cli(*self.restore, "--approve", preview["approval"])
        self.assertFalse(self.first.exists())
        self.assertEqual(list(self.ui.iterdir()), [self.ui / "second"])

    def test_tampered_backup_is_refused(self):
        self.interrupt()
        undo = json.loads(self.cli(*self.restore))["approval"]
        backup, = self.storage.glob("originals-*")
        backup.write_text('{"first":"other","@ui/second":"untouched"}')
        self.cli(*self.restore, "--approve", undo, ok=False)
        self.assertEqual(self.first.read_text(), "A")

    def crash_during_staging(self, *args):
        result = subprocess.run([sys.executable, "-B", "-c", CRASH_AFTER_STAGING, *args],
                                env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 77, result.stderr)
        staged, = self.root.glob(".clawket-*")
        self.assertEqual(stat.S_IMODE(staged.stat().st_mode), 0o700)
        return staged

    def test_interrupted_restore_has_private_staging_and_can_be_retried(self):
        self.interrupt()
        token = json.loads(self.cli(*self.restore))["approval"]
        staged = self.crash_during_staging(*self.restore, "--approve", token)
        self.assertEqual((staged / "draft").read_bytes(), b"private original\r\n")
        self.assertEqual(self.first.read_text(), "A")
        self.assertEqual(self.cli("recover", self.root, self.job, "--confirm-stopped"), "paused")
        self.assertFalse(staged.exists())
        self.cli(*self.restore, "--approve", token, ok=False)
        new = json.loads(self.cli(*self.restore))["approval"]
        self.cli(*self.restore, "--approve", new)
        self.assertEqual(self.first.read_bytes(), b"private original\r\n")
        self.assertFalse(list(self.storage.glob("originals-*")))

    def test_prepublication_crash_cleans_only_owned_staging(self):
        self.task.write_text(json.dumps(self.config))
        staged = self.crash_during_staging("run", self.task, "--approve", self.approval())
        job = json.loads(self.cli("status", self.root))["id"]
        outside = staged / "draft"
        outside.rename(staged / "moved")
        outside.write_text("external")
        self.cli("recover", self.ui, job, "--confirm-stopped")
        self.assertEqual(outside.read_text(), "external")
        self.assertFalse(list(self.ui.glob(".clawket-*")))
        self.assertEqual(self.first.read_bytes(), b"private original\r\n")
        self.assertEqual(self.cli("resume", self.task, "--approve", self.approval()), "review")
