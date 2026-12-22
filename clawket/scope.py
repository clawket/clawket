"""Bounded POSIX text edits for a runner holding exclusive project ownership.

Only approved leaf files may be created or replaced. Parent directories must
exist. Validate the entire proposal before publishing any change. Publication
is atomic per file, not per batch: stop and re-snapshot after any I/O error.
Directory descriptors and no-follow opens avoid following redirected paths.
An unrelated process can still race the final content check or rename an
open directory. Use an isolated, trusted checkout without concurrent writers.
"""
import os
import stat
import unicodedata
from contextlib import ExitStack, contextmanager
from pathlib import Path
from secrets import token_hex

MAX_FILE = 256 * 1024
MAX_TOTAL = 1024 * 1024
MAX_PATHS = 128
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def canonical(path):
    # Be conservative on case- and normalization-insensitive filesystems.
    return Path(unicodedata.normalize("NFC", str(path)).casefold())


def overlaps(a, b):
    a, b = canonical(a), canonical(b)
    return a.is_relative_to(b) or b.is_relative_to(a)


def resolve_target(root, name, roots):
    if roots and name.startswith("@"):
        label, sep, path = name[1:].partition("/")
        if not sep or label not in roots:
            raise ValueError("unknown project prefix")
        root, name = roots[label], path
    _parts(name)
    return root, name


def _parts(path):
    if not isinstance(path, str) or not path.isprintable() or "\\" in path:
        raise ValueError("invalid file path")
    parts = path.split("/")
    for part in parts:
        if not part or part.startswith(".") or part.casefold() in {"agents.md", "claude.md"}:
            raise ValueError(f"protected or invalid path: {path}")
    return parts


@contextmanager
def _parent(root, path):
    *dirs, leaf = _parts(path)
    # Walk even the canonical project root. An ancestor could have become
    # a symlink since approval, redirecting all reads and writes at once.
    absolute = root.absolute()
    fd = os.open(absolute.anchor, _DIRECTORY)
    try:
        for part in (*absolute.parts[1:], *dirs):
            child = os.open(part, _DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd, leaf
    finally:
        os.close(fd)


def _validate(value):
    if not isinstance(value, str) or "\x00" in value:
        raise ValueError("expected UTF-8 text without NUL")
    size = len(value.encode("utf-8"))
    if size > MAX_FILE:
        raise ValueError("file too large")
    return size


def _regular(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("expected a regular file with one link")


def _read(fd, name):
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None, None
    _regular(info)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as src:
        info = os.fstat(src.fileno())
        _regular(info)
        data = src.read(MAX_FILE + 1).decode("utf-8")
        _validate(data)
        return data, info.st_mode


def snapshot(root: Path, paths: list[str], *, roots=None) -> dict[str, str | None]:
    if len(paths) > MAX_PATHS:
        raise ValueError("too many paths")
    result, seen = {}, set()
    total = 0
    for path in paths:
        base, relative = resolve_target(root, path, roots)
        with _parent(base, relative) as (fd, leaf):
            key = canonical(base / relative)
            if key in seen:
                raise ValueError("duplicate or aliased path")
            seen.add(key)
            data, _ = _read(fd, leaf)
            total += len((data or "").encode("utf-8"))
            if total > MAX_TOTAL:
                raise ValueError("snapshot too large")
            result[path] = data
    return result


def _discard(fd, name):
    try:
        os.unlink(name, dir_fd=fd)
    except FileNotFoundError:
        pass


def apply_changes(root: Path, before: dict[str, str | None], changes: dict[str, str], *, roots=None) -> None:
    if not isinstance(changes, dict) or changes.keys() - before.keys():
        raise ValueError("proposal contains an unapproved path")
    if snapshot(root, list(before), roots=roots) != before:
        raise ValueError("input changed during the session")
    if sum(_validate(value) for value in changes.values()) > MAX_TOTAL:
        raise ValueError("proposal too large")
    if sum(_validate(value or "") for value in (before | changes).values()) > MAX_TOTAL:
        raise ValueError("resulting snapshot too large")

    with ExitStack() as stack:
        staged = []
        for path, value in changes.items():
            if value == before[path]:
                continue
            fd, leaf = stack.enter_context(_parent(*resolve_target(root, path, roots)))
            data, mode = _read(fd, leaf)
            if data != before[path]:
                raise ValueError("stale proposal")
            if mode is not None and (not mode & 0o200 or mode & 0o7000):
                raise ValueError("cannot replace protected file")
            tmp = ".clawket-" + token_hex(16)
            out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
            stack.callback(_discard, fd, tmp)
            with os.fdopen(out, "wb") as target:
                target.write(value.encode("utf-8"))
                target.flush()
                if mode is not None:
                    os.fchmod(out, stat.S_IMODE(mode))
                os.fsync(out)
            staged.append((path, fd, leaf, tmp, mode))

        if snapshot(root, list(before), roots=roots) != before:
            raise ValueError("inputs changed during staging")
        for path, fd, leaf, tmp, mode in staged:
            with _parent(*resolve_target(root, path, roots)) as (current, _):
                if not os.path.samestat(os.fstat(fd), os.fstat(current)):
                    raise ValueError("parent changed during staging")
            if mode is None:
                # Link fails atomically if another writer created the destination.
                os.link(tmp, leaf, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            else:
                if _read(fd, leaf) != (before[path], mode):
                    raise ValueError("target changed during staging")
                os.replace(tmp, leaf, src_dir_fd=fd, dst_dir_fd=fd)
