"""Private, per-child MCP stdio adapter. No network, shell, project access or DB."""
import json
import os
from pathlib import Path
import sys
import time

TEXT = {"type": "string"}
POSITIVE = {"type": "integer", "minimum": 1}
MAX_MESSAGE = 2 * 1024 * 1024


def plugin_version():
    manifest = Path(__file__).resolve().parents[1] / ".codex-plugin/plugin.json"
    return json.loads(manifest.read_text(encoding="utf-8"))["version"]


def schema(required, **props):
    return dict(type="object", properties=props, required=required, additionalProperties=False)


TOOLS = {
    "read": ("Read up to 200 lines, starting at line 1 by default. If next_offset is returned, "
             "repeat the same range with that offset for more content.",
             schema(["path"], path=TEXT, start=POSITIVE, limit=POSITIVE,
                    offset={"type": "integer", "minimum": 0})),
    "search": ("Search the approved files for a literal string. Return matching lines.",
               schema(["text"], text=TEXT)),
    "edit": ("Stage exact text edits as one batch. old must match once. Use empty old for a new or empty file.",
             schema(["edits"], edits=dict(type="array", minItems=1, maxItems=32, items=schema(
                 ["path", "old", "new"], path=TEXT, old=TEXT, new=TEXT)))),
    "verify": ("Check this draft. Follow next on PASS, otherwise finish with READY. "
               "On FAIL correct the draft before retrying.", schema([])),
}


def write_json(path, data):
    staged = path.with_suffix(".writing")
    with staged.open("x", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False)
    staged.replace(path)


def exchange(folder, data):
    # There is one serial MCP reader per fresh session, with a private directory
    # removed by the supervisor at child exit. Never resend an uncertain call.
    write_json(folder / "request", data)
    response = folder / "response"
    until = time.monotonic() + 600
    while not response.exists():
        if time.monotonic() >= until or not folder.is_dir():
            raise TimeoutError("supervisor stopped")
        time.sleep(0.01)
    result = json.loads(response.read_text(encoding="utf-8"))
    response.unlink()
    return result


def rpc(msg, folder):
    method = msg.get("method")
    reply = {"jsonrpc": "2.0", "id": msg["id"]}
    params = msg.get("params", {})
    if method == "initialize":
        result = dict(protocolVersion=params.get("protocolVersion", "2025-06-18"),
                      capabilities={"tools": {}}, serverInfo={"name": "clawket", "version": plugin_version()})
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [dict(name=k, description=v[0], inputSchema=v[1]) for k, v in TOOLS.items()]}
    elif method == "tools/call":
        result = exchange(folder, {"id": msg["id"], "name": params.get("name"),
                                   "args": params.get("arguments", {})})
    elif method in ("resources/list", "prompts/list", "resources/templates/list"):
        result = {{"resources/list": "resources", "prompts/list": "prompts",
                   "resources/templates/list": "resourceTemplates"}[method]: []}
    else:
        return dict(reply, error={"code": -32601, "message": "Unknown method"})
    return dict(reply, result=result)


def serve(folder):
    # Fail closed if the host tries to start another writer for this session.
    with (folder / "connected").open("x") as marker:
        marker.write(str(os.getpid()))
    while raw := sys.stdin.buffer.readline(MAX_MESSAGE + 1):
        if len(raw) > MAX_MESSAGE:
            raise ValueError("MCP request too large")
        msg = json.loads(raw)
        if isinstance(msg, dict) and "id" in msg:
            print(json.dumps(rpc(msg, folder), ensure_ascii=False), flush=True)


def hook():
    deny = {"permissionDecision": "deny", "permissionDecisionReason": "Outside Clawket tool scope"}
    try:
        event = json.load(sys.stdin)
        allowed = {f"mcp__clawket__{name}" for name in TOOLS}
        if isinstance(event.get("tool_name"), str) and event["tool_name"] in allowed:
            # Defer to the host's own managed policy and the supervisor.
            return
    except (AttributeError, ValueError, OSError):
        pass
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", **deny}}))


if __name__ == "__main__":
    if sys.argv[1] == "hook":
        hook()
    else:
        serve(Path(sys.argv[1]))
