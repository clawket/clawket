"""Build a reproducible marketplace archive from a reviewed Git tree."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def build(commit, tree, output):
    if not all(re.fullmatch("[0-9a-f]{40}", ref) for ref in (commit, tree)):
        raise ValueError("expected full Git object IDs")
    if git("rev-parse", "--verify", commit + "^{commit}").decode().strip() != commit:
        raise ValueError("expected a commit")
    if git("rev-parse", commit + "^{tree}").decode().strip() != tree:
        raise ValueError("commit differs from the reviewed tree")
    scratch = ROOT / ".local/tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        source = Path(tmp) / "source"
        market = Path(tmp) / "market"
        # Materialize only committed regular files. Never copy the local checkout.
        with tempfile.TemporaryFile(dir=tmp) as stream:
            subprocess.run(["git", "archive", "--format=tar", commit], cwd=ROOT, stdout=stream, check=True)
            stream.seek(0)
            with tarfile.open(fileobj=stream) as archive:
                for item in archive:
                    if item.isfile():
                        path = source / item.name
                        if not path.resolve().is_relative_to(source):
                            raise ValueError("invalid archive path")
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(archive.extractfile(item).read())
        subprocess.run([sys.executable, "-I", "-B", "tools/package.py", market], cwd=source, check=True)
        spec = json.loads((market / ".claude-plugin/marketplace.json").read_text())
        version = spec["plugins"][0]["version"]
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
            raise ValueError("expected a stable version")
        output.mkdir(parents=True, exist_ok=False)
        bundle = output / f"clawket-{version}.zip"
        with zipfile.ZipFile(bundle, "x") as result:
            for path in sorted(market.rglob("*")):
                if path.is_file():
                    name = f"clawket-{version}/" + path.relative_to(market).as_posix()
                    entry = zipfile.ZipInfo(name)
                    entry.external_attr = 0o100644 << 16
                    result.writestr(entry, path.read_bytes(), zipfile.ZIP_DEFLATED)
        info = output / "provenance.json"
        info.write_text(json.dumps(dict(version=version, commit=commit, tree=tree, archive=bundle.name),
                                   indent=2) + "\n")
        (output / "SHA256SUMS").write_text("".join(
            f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in (bundle, info)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("commit")
    parser.add_argument("tree")
    parser.add_argument("output", type=Path)
    build(**vars(parser.parse_args()))
