"""Install the generated marketplace in disposable profiles and run its own code."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_hosts import isolated_env
from tools.package import package


INSTALLED_CHECK = """
from pathlib import Path
import sys
plugin, tests, host = sys.argv[1:]
sys.path[:0] = [plugin, tests]
from test_hosts import OfflineClients, runner
assert Path(runner.__file__).resolve().is_relative_to(plugin)
OfflineClients("test_fresh_sessions").local_provider(host, Path.cwd())
"""


@unittest.skipUnless(os.getenv("CLAWKET_TEST_INSTALL") == "1", "opt-in local plugin install")
class InstalledClients(unittest.TestCase):
    def test_installed_hosts(self):
        scratch = Path(".local/tmp").resolve()
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as tmp:
            market = Path(tmp) / "market"
            package(market)
            for host in ("claude", "codex"):
                with self.subTest(host=host), tempfile.TemporaryDirectory(dir=scratch) as home:
                    self.exercise(host, market, Path(home))

    def exercise(self, host, market, home):
        env = isolated_env(home)
        slug = "clawket@clawket-v4"

        def execute(*args):
            result = subprocess.run(args, cwd=home, env=env, capture_output=True, timeout=120, text=True)
            self.assertEqual(result.returncode, 0, result.stderr[-1200:])
            return result.stdout

        def versions():
            payload = json.loads(execute(host, "plugin", "list", "--json"))
            items = payload if host == "claude" else payload["installed"]
            return [item["version"] for item in items if item.get("id", item.get("pluginId")) == slug
                    and item["enabled"]]

        source = market / "plugins/clawket"
        manifest = source / f".{host}-plugin/plugin.json"
        version = json.loads(manifest.read_text())["version"]
        plugin = home / f".{host}/plugins/cache/clawket-v4/clawket" / version
        if host == "claude":
            execute(host, "plugin", "validate", source, "--strict")
        execute(host, "plugin", "marketplace", "add", market)
        execute(host, "plugin", "install" if host == "claude" else "add", slug)
        self.assertEqual(versions(), [version])
        for path in source.rglob("*"):
            if path.is_file():
                self.assertEqual((plugin / path.relative_to(source)).read_bytes(), path.read_bytes())
        execute(sys.executable, "-I", "-B", "-c", INSTALLED_CHECK,
                plugin, Path(__file__).resolve().parent, host)
        execute(host, "plugin", "uninstall" if host == "claude" else "remove", slug)
        self.assertFalse(versions())
        execute(host, "plugin", "marketplace", "remove", "clawket-v4")
