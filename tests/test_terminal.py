"""A terminal can receive work only after binding to the newly created surface."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from clawket import terminal
from clawket.plan import load


class TerminalBinding(unittest.TestCase):
    def setUp(self):
        scratch = Path(".local/tmp").resolve()
        scratch.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(prefix="private path ' ", dir=scratch)
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.root = base / "project"
        self.root.mkdir()
        task = base / "task with spaces.json"
        check = base / "test.py"
        check.write_text("print('PASS')")
        task.write_text(json.dumps(dict(host="codex", goal="private goal", root=str(self.root),
                                        write=["file"], steps=[dict(goal="create", check=str(check))])))
        self.plan = load(task)
        self.ids = dict(workspace_id=str(uuid4()), surface_id=str(uuid4()))
        env = patch.dict(os.environ, XDG_DATA_HOME=str(base), CMUX_WORKSPACE_ID=self.ids["workspace_id"],
                         CMUX_SURFACE_ID=self.ids["surface_id"])
        env.start()
        self.addCleanup(env.stop)
        self.folder = terminal.data_dir(self.root)

    def test_unknown_workspace_or_uncertain_creation_never_retries(self):
        for outcome in ("existing", "mismatch", "timeout", "unknown"):
            def create(args, **kwargs):
                startup = args[args.index("--command") + 1]
                self.assertNotIn(self.plan.task["goal"], startup)
                self.assertNotIn(str(self.plan.path), startup)
                self.assertNotIn(self.plan.approval, startup)
                self.assertEqual(args[args.index("--focus") + 1], "false")
                tmp = Path(shlex.split(startup)[-1])
                self.assertEqual(tmp.parent, self.folder)
                self.assertEqual(tmp.stat().st_mode & 0o777, 0o700)
                terminal.write_json(tmp / "ready", self.ids)
                if outcome == "timeout":
                    raise subprocess.TimeoutExpired("cmux", 15)
                target = self.ids.copy()
                if outcome == "mismatch":
                    target.update(workspace_id=str(uuid4()))
                if outcome == "unknown":
                    target = {}
                return subprocess.CompletedProcess(args, 0, json.dumps(target))

            with patch.object(terminal.shutil, "which", return_value="/trusted/codex"), \
                    patch.object(terminal.subprocess, "run", side_effect=create) as request, \
                    patch.object(terminal, "write_json", wraps=terminal.write_json) as sent:
                with self.assertRaises((ValueError, subprocess.TimeoutExpired)):
                    terminal.launch(self.plan, "run")
                self.assertEqual([call.args[0].name for call in sent.call_args_list], ["ready"])
                request.assert_called_once()
                self.assertFalse(list(self.folder.iterdir()))

    def test_final_receipt_must_match_both_ids(self):
        other = dict(self.ids, workspace_id=str(uuid4()))
        result = subprocess.CompletedProcess([], 0, json.dumps(other))
        receipt = dict(other, surface_id=str(uuid4()), job_id="different job")
        with patch.object(terminal.shutil, "which", return_value="/trusted/codex"), \
                patch.object(terminal.subprocess, "run", return_value=result) as request, \
                patch.object(terminal, "receive", side_effect=[other, receipt]):
            with self.assertRaisesRegex(ValueError, "uncertain"):
                terminal.launch(self.plan, "run")
            request.assert_called_once()
        self.assertFalse(list(self.folder.iterdir()))

    def test_relative_profile_refused_before_launch(self):
        for host, key in (("claude", "CLAUDE_CONFIG_DIR"), ("codex", "CODEX_HOME")):
            with patch.dict(os.environ, {key: "relative"}), self.assertRaisesRegex(ValueError, "absolute"):
                terminal.profile(host)

    def test_changed_profile_or_file_and_duplicate_ticket_do_not_launch(self):
        for outcome in ("profile", "file", "surface"):
            with tempfile.TemporaryDirectory(dir=self.folder) as tmp:
                folder = Path(tmp)
                permit = dict(self.ids, task=str(self.plan.path), mode="run", approval=self.plan.approval,
                              profile=terminal.profile("codex"))
                if outcome == "profile":
                    permit["profile"] = "other"
                elif outcome == "file":
                    (self.root / "file").write_text("new")
                else:
                    permit["surface_id"] = str(uuid4())
                terminal.write_json(folder / "permit", permit)
                with self.assertRaises(ValueError):
                    terminal.serve(folder)
                self.assertEqual(json.loads((folder / "accepted").read_text()), {"error": True})
                with self.assertRaises(FileExistsError):
                    terminal.serve(folder)
                self.assertFalse((self.folder / "state.sqlite").exists())
                (self.root / "file").unlink(missing_ok=True)

    def test_expired_ticket_does_not_dispatch(self):
        with self.assertRaisesRegex(ValueError, "not confirmed"):
            terminal.receive(self.folder / "missing", timeout=0)
