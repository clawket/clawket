"""Create a local marketplace in a new directory, without changing either host."""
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
        shutil.copytree(ROOT / name, plugin / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name in ("README.md", "README.ko.md", "PRIVACY.md"):
        shutil.copyfile(ROOT / name, plugin / name)
    claude = json.loads((plugin / ".claude-plugin/plugin.json").read_text())
    codex = json.loads((plugin / ".codex-plugin/plugin.json").read_text())
    if (codex["version"], codex["name"]) != (claude["version"], claude["name"]):
        raise ValueError("host manifests disagree")
    for folder, fields, source in (
        (".claude-plugin", {"owner": claude["author"], "metadata": {"description": claude["description"]}}, "./plugins/clawket"),
        (".agents/plugins", {"interface": {"displayName": "Clawket v4"}},
         {"source": "local", "path": "./plugins/clawket"}),
    ):
        entry = {"name": "clawket", "source": source}
        if isinstance(source, str):
            entry.update(description=claude["description"], version=claude["version"])
        else:
            entry.update(policy={"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                         category="Productivity")
        manifest = {"name": "clawket-v4", **fields, "plugins": [entry]}
        out = destination / folder
        out.mkdir(parents=True)
        (out / "marketplace.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    package(parser.parse_args().destination)
