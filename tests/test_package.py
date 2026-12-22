import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.package import package


class Distribution(unittest.TestCase):
    def test_isolated_install(self):
        tmp = Path(".local/tmp")
        tmp.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=tmp) as base:
            dist = Path(base) / "market"
            package(dist)
            for folder, manifest in ((".agents/plugins", ".codex-plugin"),
                                     (".claude-plugin", ".claude-plugin")):
                spec = json.loads((dist / folder / "marketplace.json").read_text())
                plugin, = spec["plugins"]
                source = plugin["source"]
                root = dist / (source if isinstance(source, str) else source["path"])
                self.assertEqual(json.loads((root / manifest / "plugin.json").read_text())["name"],
                                 plugin["name"])
                self.assertFalse((root / ".local").exists())
                self.assertFalse((root / ".git").exists())
                self.assertTrue((root / "hooks/hooks.json").is_file())
                self.assertTrue((root / "skills/manage/SKILL.md").is_file())
            subprocess.run([sys.executable, "-B", "-m", "clawket", "--help"], cwd=root,
                           capture_output=True, check=True)
            with self.assertRaises(FileExistsError):
                package(dist)
