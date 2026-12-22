"""A model can work on an in-memory draft. Every call crosses the same gate."""
import json
from pathlib import Path

from .bridge import MAX_MESSAGE, TOOLS, write_json
from .plan import digest
from .scope import MAX_FILE, MAX_TOTAL


class ToolError(ValueError):
    """Safe feedback for the model, distinct from an infrastructure failure."""


def require(valid, message="invalid tool arguments"):
    if not valid:
        raise ToolError(message)


def positive(n):
    require(type(n) is int and n > 0)
    return n


class Workspace:
    def __init__(self, plan, job, index):
        self.plan, self.job, self.index = plan, job, index
        self.files = plan.files.copy()
        self.replies = {}
        self.requests = 0
        self.checked = None

    @property
    def edits(self):
        return {name: value for name, value in self.files.items() if self.plan.files[name] != value}

    def authorize(self):
        row = self.job.current()
        if (row["state"] != "running" or row["step"] != self.index
                or row["version"] != self.plan.approval or not row["child"]):
            raise ValueError("stale session")
        self.plan.confirm()

    def read(self, args):
        require(not args.keys() - {"path", "start", "limit", "offset"})
        name = args.get("path")
        require(isinstance(name, str) and name in self.files, "file outside scope")
        start = positive(args.get("start", 1)) - 1
        limit = min(200, positive(args.get("limit", 100)))
        if self.files[name] is None:
            return "Not created yet."
        lines = self.files[name].splitlines(keepends=True)
        content = "".join(lines[start:start+limit])
        offset = args.get("offset", 0)
        require(type(offset) is int and 0 <= offset <= len(content), "invalid offset")
        # Paginate inside a long line without ever slicing a JSON string.
        size = min(11000, len(content) - offset)
        while True:
            page = dict(start=start + 1, lines=len(lines), content=content[offset:offset+size])
            if offset + size < len(content):
                page["next_offset"] = offset + size
            result = json.dumps(page, ensure_ascii=False)
            if len(result) <= 12000:
                return result
            size //= 2

    def search(self, args):
        require(args.keys() == {"text"} and isinstance(args["text"], str) and 0 < len(args["text"]) <= 500)
        matches = []
        for path, content in self.files.items():
            for i, line in enumerate((content or "").splitlines(), 1):
                if args["text"] in line:
                    matches.append(f"{path}:{i}: {line[:400]}")
                    if len(matches) == 50:
                        return "\n".join(matches + ["Showing first 50 matches"])
        return "\n".join(matches) or "No matches."

    def edit(self, args):
        require(args.keys() == {"edits"} and isinstance(args["edits"], list) and 1 <= len(args["edits"]) <= 32)
        staged = self.files.copy()
        for item in args["edits"]:
            require(isinstance(item, dict) and item.keys() == {"path", "old", "new"})
            require(all(isinstance(v, str) for v in item.values()))
            name, old, new = item["path"], item["old"], item["new"]
            require(name in self.plan.task["write"], "write outside scope")
            current = staged[name]
            if not current:
                require(not old, "empty or new file needs empty old text")
                value = new
            else:
                require(old and current.find(old) >= 0 and current.find(old) == current.rfind(old),
                        "old text must match exactly once")
                value = current.replace(old, new, 1)
            require("\x00" not in value and len(value.encode()) <= MAX_FILE, "invalid file contents")
            staged[name] = value
        require(sum(len((v or "").encode()) for v in staged.values()) <= MAX_TOTAL, "draft too large")
        require(staged != self.files, "no change")
        self.files = staged
        self.checked = None
        return "Staged. Run verify before finishing."

    def dispatch(self, name, args, verify=None):
        self.authorize()
        require(isinstance(name, str) and name in TOOLS and isinstance(args, dict))
        if name == "verify":
            require(not args and verify and self.edits, "no edits to verify")
            if self.checked is None:
                self.checked = verify(self.files)
            return "PASS" if self.checked else "FAIL. Correct the draft and run verify again."
        result = {"read": self.read, "edit": self.edit, "search": self.search}[name](args)
        return result if len(result) <= 12000 else result[:12000] + "\nTruncated. Request fewer lines."

    def poll(self, folder: Path, verify):
        path = folder / "request"
        if not path.exists():
            return
        if path.stat().st_size > MAX_MESSAGE:
            raise ValueError("tool request too large")
        request = json.loads(path.read_text(encoding="utf-8"))
        path.unlink()
        call = request["id"]
        self.requests += 1
        if type(call) not in (int, str) or len(str(call)) > 256 or self.requests > 128:
            raise ValueError("invalid call id or session tool limit reached")
        key = digest(request)
        if call in self.replies:
            self.authorize()
            previous, reply = self.replies[call]
            if key != previous:
                raise ValueError("tool call id reused with different content")
            # Replaying a previous verify response never restores draft approval.
            self.job.event("replayed")
            write_json(folder / "response", reply)
            return
        name = request["name"]
        try:
            text = self.dispatch(name, request["args"], verify)
            failed = False
        except ToolError as exc:
            text = str(exc)
            failed = True
        self.authorize()
        safe_name = name if isinstance(name, str) and name in TOOLS else "unknown"
        self.job.event("denied" if failed else "tool", {"name": safe_name, "chars": len(text)})
        reply = {"content": [{"type": "text", "text": text}], "isError": failed}
        self.replies[call] = (key, reply)
        write_json(folder / "response", reply)
