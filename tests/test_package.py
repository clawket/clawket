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
                self.assertEqual(spec["name"], "clawket")
                plugin, = spec["plugins"]
                self.assertEqual(plugin["name"], "clawket")
                source = plugin["source"]
                root = dist / (source if isinstance(source, str) else source["path"])
                self.assertEqual(json.loads((root / manifest / "plugin.json").read_text())["name"],
                                 plugin["name"])
                self.assertFalse((root / ".local").exists())
                self.assertFalse((root / ".git").exists())
                self.assertFalse((root / ".claude-plugin/marketplace.json").exists())
                self.assertTrue((root / "hooks/hooks.json").is_file())
                self.assertTrue((root / "skills/manage/SKILL.md").is_file())
            subprocess.run([sys.executable, "-B", "-m", "clawket", "--help"], cwd=root,
                           capture_output=True, check=True)
            version = json.loads((root / ".claude-plugin/plugin.json").read_text())["version"]
            cli = subprocess.check_output([sys.executable, "-B", "-m", "clawket", "--version"],
                                          cwd=root, text=True)
            self.assertEqual(cli.strip(), "Clawket " + version)
            with tempfile.TemporaryDirectory(dir=tmp.resolve()) as channel:
                hello = json.dumps({"id": 1, "method": "initialize"})
                reply = subprocess.check_output([sys.executable, "-I", "-B", "clawket/bridge.py", channel],
                                                input=hello, cwd=root, text=True, timeout=5)
                self.assertEqual(json.loads(reply)["result"]["serverInfo"]["version"], version)
            with self.assertRaises(FileExistsError):
                package(dist)
