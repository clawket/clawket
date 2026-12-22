"""The published marketplace must come from the exact accepted commit."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from tools import release


class Release(unittest.TestCase):
    def test_pinned_build(self):
        scratch = Path(".local/tmp").resolve()
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as tmp:
            root = Path(tmp) / "checkout"
            for folder in ("clawket", "tools", "hooks", "skills", ".claude-plugin",
                           ".agents/plugins", ".codex-plugin"):
                shutil.copytree(release.ROOT / folder, root / folder)
            for page in ("README.md", "README.ko.md", "PRIVACY.md"):
                shutil.copyfile(release.ROOT / page, root / page)
            with patch.object(release, "ROOT", root):
                release.git("init", "-q")
                release.git("add", ".")
                tree = release.git("write-tree").decode().strip()
                commit = release.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                     "commit-tree", tree, "-m", "Fixture").decode().strip()
                out = Path(tmp) / "output"
                with self.assertRaises(ValueError):
                    release.build(commit, "0" * 40, out)
                self.assertFalse(out.exists())
                original = (root / "README.md").read_bytes()
                (root / "README.md").write_text("uncommitted")
                (root / "skills/untracked").touch()
                release.build(commit, tree, out)
                info = json.loads((out / "provenance.json").read_text())
                self.assertEqual((info["commit"], info["tree"]), (commit, tree))
                for line in (out / "SHA256SUMS").read_text().splitlines():
                    sha, name = line.split()
                    self.assertEqual(sha, hashlib.sha256((out / name).read_bytes()).hexdigest())
                with ZipFile(out / info["archive"]) as bundle:
                    prefix = f"clawket-{info['version']}/"
                    self.assertEqual(bundle.read(prefix + "plugins/clawket/README.md"), original)
                    self.assertFalse(any("untracked" in n for n in bundle.namelist()))
                    for folder in (".agents/plugins", ".claude-plugin"):
                        self.assertIn(prefix + folder + "/marketplace.json", bundle.namelist())
                with self.assertRaises(FileExistsError):
                    release.build(commit, tree, out)
