"""A model can work on an in-memory draft. Every call crosses the same gate."""
import json
from pathlib import Path

from .bridge import MAX_MESSAGE, TOOLS, write_json
from .feedback import CheckFailure, RepeatedFailure
from .plan import digest, handoff_note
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
        self.start = index
        self.baseline = plan.files
        self.files = plan.files.copy()
        self.replies = {}
        self.notes = {}
        self.requests = 0
        self.checked = None
        self.failures = {}
        self.denied = set()
        self.refusals = []
        self.proof = {}
        self.previous_error = None

    @property
    def edits(self):
        return {name: value for name, value in self.files.items() if self.plan.files[name] != value}

    def authorize(self):
        row = self.job.current()
        if (row["state"] != "running" or row["step"] != self.start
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
            require(name in self.plan.writable(self.index), "write outside scope for this step")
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
        self.proof = {}
        return "Staged. Run verify before finishing."

    def measure(self, key, target, actual):
        # Only persist a comparison, never the project measurements or labels.
        if type(target) not in (int, float) or type(actual) not in (int, float):
            self.previous_error = None
            return
        error = abs(target - actual)
        if self.previous_error and self.previous_error[0] == (key, target):
            self.job.event("compared", {"stage": self.index + 1, "improved": error < self.previous_error[1]})
        self.previous_error = ((key, target), error)

    def verify_stage(self, verify):
        require(self.files != self.baseline, "no edits to verify for this step")
        if self.checked is False:
            raise RepeatedFailure("same failed draft, edit before verifying again")
        if self.checked is None:
            try:
                result = verify(self.files)
                if not result:
                    raise CheckFailure(None, {})
            except CheckFailure as exc:
                self.checked = False
                key = (exc.check, exc.detail["rule"], exc.detail.get("path"))
                self.measure((key, exc.detail.get("line"), exc.detail.get("unit")),
                             exc.detail.get("expected"), exc.detail.get("actual"))
                self.failures[key] = self.failures.get(key, 0) + 1
                if self.failures[key] >= 3:
                    raise RepeatedFailure("same check and rule failed three times in this step") from exc
                return exc.response(self.plan.writable(self.index))
            self.checked = True
            self.proof = result if isinstance(result, dict) else {}
            self.measure("error", 0, self.proof.get("metrics", {}).get("error"))
        step = self.plan.task["steps"][self.index]
        if self.plan.tree and "note" in step:
            self.notes[self.index + 1] = handoff_note(step["note"], self.files)
        result = {"status": "PASS"}
        if self.proof:
            result["metrics"] = self.proof["metrics"]
        if self.plan.task["steps"][self.index].get("handoff") is False:
            self.authorize()
            following = self.plan.stage(self.index + 1, self.files)
            self.job.event("advanced", {"verified": self.index + 1, "inputs": digest(self.files)})
            self.index += 1
            self.baseline = self.files
            self.failures.clear()
            self.previous_error = None
            self.checked = None
            result["next"] = following
        return "PASS" if len(result) == 1 else json.dumps(result, ensure_ascii=False)

    def dispatch(self, name, args, verify=None):
        self.authorize()
        require(isinstance(name, str) and name in TOOLS and isinstance(args, dict))
        if name == "verify":
            require(not args and verify)
            return self.verify_stage(verify)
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
            signature = digest([name, request.get("args"), self.index, self.files])
            if signature in self.denied:
                raise RepeatedFailure("same invalid tool request without progress") from exc
            self.denied.add(signature)
            text = str(exc)
            failed = True
        self.authorize()
        safe_name = name if isinstance(name, str) and name in TOOLS else "unknown"
        self.job.event("denied" if failed else "tool", {"name": safe_name, "chars": len(text)})
        reply = {"content": [{"type": "text", "text": text}], "isError": failed}
        if failed:
            self.refusals.append((name, request["args"], reply["content"]))
        if not failed and name == "verify" and "png" in self.proof:
            reply["content"].append({"type": "image", "mimeType": "image/png", "data": self.proof["png"]})
        self.replies[call] = (key, reply)
        write_json(folder / "response", reply)
