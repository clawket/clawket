"""Exercise an isolated v4 database, including the pre-history schema."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from clawket.history import history
from clawket.plan import load, prompt
from clawket.store import claim, connect, control, transaction


class History(unittest.TestCase):
    def setUp(self):
        scratch = Path(".local/tmp").resolve()
        scratch.mkdir(parents=True, exist_ok=True)
        case = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(case.cleanup)
        base = Path(case.name)
        env = patch.dict(os.environ, XDG_DATA_HOME=str(base / "data"))
        env.start()
        self.addCleanup(env.stop)
        self.path = base / "data/clawket-v4/state.sqlite"
        self.task = base / "task.json"
        self.root = base / "repo"
        self.root.mkdir()
        self.other = base / "private"
        self.other.mkdir()
        check = base / "check.py"
        check.write_text('print("PASS")')
        self.config = dict(root=str(self.root), host="codex", goal="sensitive instruction",
                           steps=[dict(goal="private step", check=str(check))], write=["new"])
        self.note = dict(title="local title", goal="short goal", milestones=["tested outcome"])

    def plan(self, **fields):
        self.task.write_text(json.dumps(dict(self.config, **fields)))
        return load(self.task)

    def test_read_is_scoped_and_does_not_create_storage(self):
        self.assertEqual(history(self.root), [])
        self.assertFalse(self.path.parent.exists())
        for limit in (0, 101):
            with self.assertRaises(ValueError):
                history(self.root, limit=limit)
        with closing(connect(self.root)) as db:
            job = claim(db, self.plan(history=self.note), "run")
            job.event("cancelled", "cancel", state="cancelled", owner=None)
            with transaction(db):
                db.execute("INSERT INTO staging VALUES (?,?)", ("untouched", "{}"))
                db.execute("INSERT INTO publications VALUES (?,NULL,NULL)", ("untouched",))
        self.assertEqual(history(self.other), [])
        for key in ("job", "before"):
            with self.assertRaisesRegex(ValueError, "not found"):
                history(self.other, **{key: job.id})
        self.root.rmdir()
        snapshot = self.path.read_bytes()
        row, = history(self.root)
        self.assertEqual(row["title"], self.note["title"])
        self.assertEqual(self.path.read_bytes(), snapshot)

    def test_v40_records_are_readable_before_and_after_the_first_write(self):
        with closing(connect(self.root)) as db:
            job = claim(db, self.plan(), "run")
            job.event("paused", "interrupt", state="paused", owner=None)
            db.execute("DROP TABLE history_notes")
            db.execute("DROP INDEX events_by_job")
        old = self.path.read_bytes()
        row, = history(self.root)
        self.assertIsNone(row["title"])
        self.assertIsNone(row["goal"])
        self.assertEqual(self.path.read_bytes(), old)
        with closing(connect(self.root)) as db:
            resumed = claim(db, self.plan(), "resume")
            self.assertEqual(resumed.id, job.id)
            resumed.event("paused", "interrupt", state="paused", owner=None)
            control(db, self.root, "cancel", job.id)
            fresh = claim(db, self.plan(history=self.note), "run")
            self.assertNotEqual(fresh.id, job.id)
            self.assertEqual(db.execute("SELECT count(*) FROM history_notes").fetchone()[0], 1)
            dump = "\n".join(db.iterdump())
            for value in ("sensitive instruction", "private step"):
                self.assertNotIn(value, dump)
        recent, prior = history(self.root)
        self.assertEqual(recent["title"], self.note["title"])
        self.assertIsNone(prior["title"])
        self.assertEqual(prior["state"], "cancelled")

    def test_failed_claim_rolls_back_notes_and_reservation(self):
        with closing(connect(self.root)) as db:
            db.execute("""CREATE TRIGGER reject_note BEFORE INSERT ON history_notes
                          BEGIN SELECT RAISE(ABORT, 'disk error'); END""")
            with self.assertRaises(sqlite3.IntegrityError):
                claim(db, self.plan(history=self.note), "run")
            for table in ("jobs", "events", "linked_roots", "history_notes"):
                self.assertFalse(db.execute(f"SELECT 1 FROM {table}").fetchone())
            db.execute("DROP TRIGGER reject_note")
            claim(db, self.plan(history=self.note), "run")
        self.assertEqual(len(history(self.root)), 1)

    def test_notes_are_bounded_local_and_bound_to_the_approval(self):
        for invalid in (None, False, {}, dict(self.note, title=" "), dict(self.note, goal="x" * 321),
                        dict(self.note, title="x" * 121), dict(self.note, title="line\nbreak"),
                        dict(self.note, goal="escape\x1b"), dict(self.note, unknown="input"),
                        dict(self.note, milestones=["x" * 161]), dict(self.note, milestones=["", ""]),
                        dict(self.note, milestones="bad"), dict(self.note, milestones=[None])):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.plan(history=invalid)
        for mode in ("tools", "proposal"):
            plain = self.plan(mode=mode)
            annotated = self.plan(mode=mode, history=self.note)
            self.assertNotEqual(plain.approval, annotated.approval)
            self.assertEqual(prompt(plain, 0), prompt(annotated, 0))
        self.assertFalse(self.path.exists())

    def test_unsafe_data_paths_are_rejected(self):
        self.path.parent.mkdir(parents=True, mode=0o700)
        target = self.task
        target.touch()
        self.path.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "unsafe database"):
            history(self.root)
        self.path.unlink()
        self.path.parent.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "unsafe data directory"):
            history(self.root)
