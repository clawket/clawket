"""Exercise the development launcher from disposable, independent checkouts."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / ".python-version").read_text().strip()


class Development(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / ".local/tmp"
        scratch.mkdir(parents=True, exist_ok=True)
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory(dir=scratch)))
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.python = self.bin / f"python{VERSION}"
        self.python.symlink_to(Path(sys.executable).resolve())
        trap = self.bin / "python3"
        trap.write_text("#!/bin/sh\nexit 42\n")
        trap.chmod(0o755)
        self.env = dict(PATH=str(self.bin), HOME=str(self.base), PYTHONPATH=str(self.bin))

    def checkout(self, name):
        root = self.base / name
        (root / "tools").mkdir(parents=True)
        for path in ("dev", ".python-version", "tools/dev.py"):
            shutil.copy(ROOT / path, root / path)
        return root

    def launch(self, root, error=None, **env):
        result = subprocess.run([root / "dev", "-c", """
import os, subprocess, sys
assert sys.prefix == os.environ["VIRTUAL_ENV"] != sys.base_prefix
assert not any("site-packages" in p for p in sys.path)
assert "PYTHONPATH" not in os.environ
subprocess.run(["python3", "-c", "import os, sys; assert sys.prefix == os.environ['VIRTUAL_ENV']"],
               check=True)
print(sys.prefix)
"""], cwd=self.base, env=self.env | env, text=True, capture_output=True, timeout=30)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), str(root / ".local/dev-venv"))

    def test_independent_reusable_environments(self):
        first, second = self.checkout("first tree"), self.checkout("second")
        self.launch(first)
        env = first / ".local/dev-venv"
        config = env / "pyvenv.cfg"
        before = config.stat().st_mtime_ns
        self.launch(second)
        self.launch(first, VIRTUAL_ENV=str(env))
        self.assertEqual(config.stat().st_mtime_ns, before)
        self.launch(second, "external VIRTUAL_ENV", VIRTUAL_ENV=str(env))
        original = config.read_text()
        config.write_text(original.replace("packages = false", "packages = true"))
        self.launch(first, "Invalid environment")
        config.write_text(original)
        (env / "bin/python3").unlink()
        self.launch(first, "Invalid environment")
        self.launch(second)

    def test_missing_and_wrong_interpreter(self):
        root = self.checkout("empty")
        self.python.rename(self.bin / "python3.99")
        self.launch(root, f"Install python{VERSION}")
        (root / ".python-version").write_text("3.99\n")
        self.launch(root, "Expected stable CPython 3.99")
        self.assertFalse((root / ".local").exists())

    def test_never_overwrite_existing_or_linked_environment(self):
        root = self.checkout("occupied")
        env = root / ".local/dev-venv"
        env.mkdir(parents=True)
        (env / "user").write_text("keep")
        self.launch(root, "Invalid environment")
        self.assertEqual(list(env.iterdir()), [env / "user"])
        other = self.checkout("linked")
        (other / ".local").symlink_to(env.parent)
        self.launch(other, "linked environment")
        self.assertEqual((env / "user").read_text(), "keep")
