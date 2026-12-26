"""Read Git registration without inheriting a caller's repository overrides."""
import os
from pathlib import Path
import subprocess


def identity(path):
    info = path.stat()
    return [str(path), info.st_dev, info.st_ino]


def inspect_tree(root):
    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(root), *args], timeout=2, stderr=subprocess.DEVNULL,
            env={"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                 "GIT_OPTIONAL_LOCKS": "0"}).decode().removesuffix("\n")

    if root.resolve(strict=True) != root or not root.is_absolute() or not str(root).isprintable():
        raise ValueError("expected the canonical worktree root")
    top, admin, common = git("rev-parse", "--path-format=absolute", "--show-toplevel",
                             "--git-dir", "--git-common-dir").splitlines()
    admin, common = Path(admin).resolve(strict=True), Path(common).resolve(strict=True)
    if top != str(root) or (root / ".git").is_symlink():
        raise ValueError("expected a Git worktree root")
    if admin != common:
        if (admin.parent != common / "worktrees" or
                Path((admin / "gitdir").read_text().rstrip("\n")) != root / ".git"):
            raise ValueError("worktree backlink mismatch")
    elif common != root / ".git":
        raise ValueError("unregistered primary worktree")
    entries = git("worktree", "list", "--porcelain", "-z").split("\0\0")
    matches = [e.split("\0") for e in entries if e.split("\0")[0] == "worktree " + str(root)]
    if len(matches) != 1 or any(v.startswith("prunable") for v in matches[0]):
        raise ValueError("worktree is not registered")
    branch = next((v[7:] for v in matches[0] if v.startswith("branch ")), None)
    return dict(repository=identity(common), admin=identity(admin), directory=identity(root),
                branch=branch or matches[0][1])
