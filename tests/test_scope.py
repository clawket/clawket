import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clawket.scope import MAX_FILE, apply_changes, snapshot


class ScopeTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(".local/tmp")
        tmp.mkdir(parents=True, exist_ok=True)
        fixture = tempfile.TemporaryDirectory(dir=tmp)
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve() / "repo"
        self.root.mkdir()
        self.src = self.root / "source"
        self.src.write_bytes(b"old\r\n")
        self.src.chmod(0o750)
        self.before = snapshot(self.root, ["source", "new"])

    def test_replace_and_create(self):
        self.assertEqual(self.before, {"source": "old\r\n", "new": None})
        changes = {"source": "한글", "new": ""}
        apply_changes(self.root, self.before, changes)
        self.assertEqual(snapshot(self.root, list(changes)), changes)
        self.assertEqual(stat.S_IMODE(self.src.stat().st_mode), 0o750)
        self.assertEqual(len(list(self.root.iterdir())), 2)

    def test_mixed_proposal_rejected(self):
        for extra in [{"outside": "bad"}, {"new": None}, {"new": 2},
                      {"new": "a\x00b"}, {"new": "x" * (MAX_FILE + 1)}]:
            with self.assertRaises(ValueError):
                apply_changes(self.root, self.before, {"source": "changed", **extra})
            self.assertEqual(self.src.read_bytes(), b"old\r\n")

    def test_invalid_paths(self):
        for path in ["../other", ".git/config", ".env", "a//b", "/etc/passwd",
                     "AGENTS.md", "CLAUDE.md", "./source", "bad\\path", "bad\npath"]:
            with self.assertRaises(ValueError):
                snapshot(self.root, [path])
        with self.assertRaises(ValueError):
            snapshot(self.root, ["source", "SOURCE"])

    def test_redirects_and_special_files(self):
        (self.root / "out").symlink_to(self.root.parent)
        (self.root / "alias").symlink_to(self.src)
        os.mkfifo(self.root / "fifo")
        os.link(self.src, self.root / "hard")
        for path in ["alias", "out/file", "source", "hard", "fifo", "missing/child"]:
            with self.assertRaises((OSError, ValueError)):
                snapshot(self.root, [path])

    def test_project_ancestor_replaced(self):
        parent = self.root.parent / "workspace"
        parent.mkdir()
        moved = self.root.rename(parent / "repo")
        actual = parent.rename(parent.with_name("moved"))
        parent.symlink_to(actual)
        with self.assertRaises(OSError):
            apply_changes(moved, self.before, {"source": "bad"})
        self.assertEqual((actual / "repo" / "source").read_bytes(), b"old\r\n")

    def test_stale_read_dependency(self):
        self.src.write_text("external")
        with self.assertRaises(ValueError):
            apply_changes(self.root, self.before, {"new": "text"})
        self.assertFalse((self.root / "new").exists())

    def test_staging_failure(self):
        with patch("clawket.scope.os.fsync", side_effect=[None, OSError("disk full")]):
            with self.assertRaises(OSError):
                apply_changes(self.root, self.before, {"source": "changed", "new": ""})
        self.assertEqual(snapshot(self.root, list(self.before)), self.before)
        self.assertEqual(list(self.root.iterdir()), [self.src])

    def test_linked_staging_and_stale_dependency(self):
        other = self.root.parent / "ui"
        other.mkdir()
        ref = other / "ref"
        ref.write_text("approved")
        roots = {"ui": other}
        before = snapshot(self.root, ["source", "@ui/view", "@ui/ref"], roots=roots)
        changes = {"source": "changed", "@ui/view": "text"}
        with patch("clawket.scope.os.fsync", side_effect=[None, OSError("disk full")]):
            with self.assertRaises(OSError):
                apply_changes(self.root, before, changes, roots=roots)
        self.assertEqual(snapshot(self.root, list(before), roots=roots), before)
        ref.write_text("stale")
        with self.assertRaisesRegex(ValueError, "input changed"):
            apply_changes(self.root, before, changes, roots=roots)
        self.assertEqual(self.src.read_bytes(), b"old\r\n")
        self.assertEqual(list(other.iterdir()), [ref])

    def test_replace_after_symlink_swap_is_denied(self):
        outside = self.root.parent / "outside"
        self.src.rename(outside)
        self.src.symlink_to(outside)
        with self.assertRaises(ValueError):
            apply_changes(self.root, self.before, {"source": "bad"})
        self.assertEqual(outside.read_bytes(), b"old\r\n")
