"""Bounded POSIX text edits for a runner holding exclusive project ownership.

Only approved leaf files may be created or replaced. Parent directories must
exist. Validate the entire proposal before publishing any change. Publication
is atomic per file. The runner journals prepared identities before publication.
Directory descriptors and no-follow opens avoid following redirected paths.
An unrelated process can still race the final content check or rename an
open directory. Use an isolated, trusted checkout without concurrent writers.
"""
import os
import re
import stat
import unicodedata
from errno import ELOOP, ENOENT, ENOTDIR, ENOTEMPTY
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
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


def text_size(value):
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
        text_size(data)
        return data, info


def identity(info):
    if info is None:
        return None
    return [info.st_dev, info.st_ino, info.st_mode, info.st_mtime_ns]


def inspect_file(root, path, roots):
    with _parent(*resolve_target(root, path, roots)) as (fd, leaf):
        data, info = _read(fd, leaf)
        return data, identity(info)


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


def _discard(fd, name, original):
    try:
        if os.path.samestat(original, os.stat(name, dir_fd=fd, follow_symlinks=False)):
            os.unlink(name, dir_fd=fd)
    except FileNotFoundError:
        pass


def _remove_directory(fd, name, original):
    try:
        if os.path.samestat(original, os.stat(name, dir_fd=fd, follow_symlinks=False)):
            os.rmdir(name, dir_fd=fd)
    except OSError as exc:
        if exc.errno not in (ENOENT, ENOTEMPTY):
            raise


def discard_staging(entry):
    """Clean only the registered private directory after confirmed process exit."""
    root, relative, name, directory, draft = entry
    if not re.fullmatch(r"\.clawket-[0-9a-f]{32}", name):
        raise ValueError("invalid staging record")
    try:
        with _parent(Path(root), relative) as (fd, _):
            temp = os.open(name, _DIRECTORY, dir_fd=fd)
            try:
                info = os.fstat(temp)
                if identity(info)[:2] != directory:
                    return
                try:
                    file = os.stat("draft", dir_fd=temp, follow_symlinks=False)
                    if identity(file)[:2] != draft:
                        return
                    _discard(temp, "draft", file)
                except FileNotFoundError:
                    pass
            finally:
                os.close(temp)
            _remove_directory(fd, name, info)
    except OSError as exc:
        if exc.errno not in (ENOENT, ENOTDIR, ELOOP):
            raise


@dataclass
class Replacement:
    fd: int
    leaf: str
    temp: int | None
    original: str | None
    previous: list | None
    prepared: list | None


@contextmanager
def stage_changes(root, before, changes, *, roots=None, restoring=None, register=None):
    """Keep descriptors open across the durable intent and the file replacements."""
    if not isinstance(changes, dict) or changes.keys() - before.keys():
        raise ValueError("proposal contains an unapproved path")
    if restoring is not None and changes.keys() != restoring.keys():
        raise ValueError("restore scope mismatch")
    if snapshot(root, list(before), roots=roots) != before:
        raise ValueError("input changed during the session")
    if sum(text_size(value) for value in changes.values()
           if value is not None or restoring is None) > MAX_TOTAL:
        raise ValueError("proposal too large")
    if sum(text_size(value or "") for value in (before | changes).values()) > MAX_TOTAL:
        raise ValueError("resulting snapshot too large")

    with ExitStack() as stack:
        staged = {}
        for path, value in changes.items():
            if value == before[path]:
                continue
            base, relative = resolve_target(root, path, roots)
            fd, leaf = stack.enter_context(_parent(base, relative))
            data, info = _read(fd, leaf)
            previous = identity(info)
            if data != before[path] or (restoring is not None and previous != restoring[path]):
                raise ValueError("stale proposal")
            mode = info.st_mode if info is not None else None
            if mode is not None and (not mode & 0o200 or mode & 0o7000):
                raise ValueError("cannot replace protected file")
            if value is None:
                # Only the recovery path can undo creation of a matching new file.
                if restoring is None or info is None:
                    raise ValueError("cannot remove a managed input")
                staged[path] = Replacement(fd, leaf, None, data, previous, None)
                continue
            # Keep even a public target's original bytes inside a private directory
            # until rename. Record both inodes before writing any content.
            name = ".clawket-" + token_hex(16)
            os.mkdir(name, 0o700, dir_fd=fd)
            directory = os.stat(name, dir_fd=fd, follow_symlinks=False)
            stack.callback(_remove_directory, fd, name, directory)
            temp = os.open(name, _DIRECTORY, dir_fd=fd)
            stack.callback(os.close, temp)
            if not os.path.samestat(os.fstat(temp), directory):
                raise ValueError("staging directory changed")
            out = os.open("draft", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=temp)
            with os.fdopen(out, "wb") as target:
                blank = os.fstat(out)
                stack.callback(_discard, temp, "draft", blank)
                if register:
                    register([str(base), relative, name, identity(directory)[:2], identity(blank)[:2]])
                target.write(value.encode("utf-8"))
                target.flush()
                if mode is not None:
                    os.fchmod(out, stat.S_IMODE(mode))
                os.fsync(out)
                prepared = identity(os.fstat(out))
            staged[path] = Replacement(fd, leaf, temp, data, previous, prepared)

        if snapshot(root, list(before), roots=roots) != before:
            raise ValueError("inputs changed during staging")
        yield staged


def publish(root, staged, *, roots=None):
    for path, item in staged.items():
        fd, leaf, temp = item.fd, item.leaf, item.temp
        with _parent(*resolve_target(root, path, roots)) as (current, _):
            if not os.path.samestat(os.fstat(fd), os.fstat(current)):
                raise ValueError("parent changed during staging")
        data, info = _read(fd, leaf)
        if data != item.original or identity(info) != item.previous:
            raise ValueError("target changed during staging")
        if temp is not None and identity(os.stat("draft", dir_fd=temp, follow_symlinks=False)) != item.prepared:
            raise ValueError("prepared file changed during staging")
        if temp is None:
            os.unlink(leaf, dir_fd=fd)
        elif item.previous is None:
            # Link fails atomically if another writer created the destination.
            os.link("draft", leaf, src_dir_fd=temp, dst_dir_fd=fd, follow_symlinks=False)
            os.unlink("draft", dir_fd=temp)
        else:
            os.replace("draft", leaf, src_dir_fd=temp, dst_dir_fd=fd)


def apply_changes(root: Path, before: dict[str, str | None], changes: dict[str, str], *, roots=None) -> None:
    with stage_changes(root, before, changes, roots=roots) as staged:
        publish(root, staged, roots=roots)
