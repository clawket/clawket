"""Build a standalone marketplace for Claude Code and Codex."""
import argparse
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]


def package(destination):
    destination.mkdir(parents=True, exist_ok=False)
    plugin = destination / "plugins/clawket"
    plugin.mkdir(parents=True)
    for name in ("clawket", "skills", "hooks", ".claude-plugin", ".codex-plugin"):
        shutil.copytree(ROOT / name, plugin / name,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "marketplace.json"))
    for name in ("README.md", "README.ko.md", "PRIVACY.md"):
        shutil.copyfile(ROOT / name, plugin / name)
    claude = json.loads((plugin / ".claude-plugin/plugin.json").read_text())
    codex = json.loads((plugin / ".codex-plugin/plugin.json").read_text())
    if claude["name"] != "clawket" or codex["name"] != "clawket" or codex["version"] != claude["version"]:
        raise ValueError("host manifests disagree")
    for folder in (".claude-plugin", ".agents/plugins"):
        path = Path(folder) / "marketplace.json"
        manifest = json.loads((ROOT / path).read_text())
        entry, = manifest["plugins"]
        if manifest["name"] != "clawket" or entry["name"] != "clawket":
            raise ValueError("marketplace identity changed")
        if folder == ".claude-plugin":
            if entry["source"] != "./" or entry["version"] != claude["version"]:
                raise ValueError("Claude marketplace disagrees with plugin")
            entry["source"] = "./plugins/clawket"
        else:
            if entry["source"] != {"source": "local", "path": "./"}:
                raise ValueError("Codex marketplace must reference the checkout")
            entry["source"]["path"] = "./plugins/clawket"
        (destination / folder).mkdir(parents=True)
        (destination / path).write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    package(parser.parse_args().destination)
