"""Fresh, noninteractive sessions. The caller supplies an isolated cwd and stdin."""
import json
import shlex
import sys
from pathlib import Path

from .bridge import TOOLS


def command(host: str) -> list[str]:
    if host == "claude":
        return [
            "claude", "-p", "--output-format", "json", "--no-session-persistence",
            "--settings", str(Path(__file__).resolve().parents[1] / "hooks" / "hooks.json"),
            "--restricted", "--tools", "", "--strict-mcp-config", "--disable-slash-commands",
        ]
    if host == "codex":
        return [
            "codex", "exec", "--json", "--ephemeral", "--skip-git-repo-check",
            "--ignore-user-config", "--sandbox", "read-only", "--no-subagents",
            "--disable", "multi_agent_v2", "--disable", "shell_tool",
            "--disable", "unified_exec", "--disable", "apps", "--disable", "plugins",
            "--disable", "computer_use", "--disable", "image_generation",
            "--disable", "view_image", "--disable", "goals",
            "-c", 'web_search="disabled"', "-",
        ]
    raise ValueError("Unknown host")


def scoped_command(host, folder, model=None):
    """Only the isolated Clawket server gets noninteractive tool permission."""
    args = command(host)
    extra = ["--model", model] if model else []
    if folder is not None:
        bridge = Path(__file__).with_name("bridge.py").resolve()
        executable = [sys.executable, "-I", "-B", str(bridge)]
        server = {"command": executable[0], "args": executable[1:] + [str(folder)]}
        if host == "claude":
            hook = {"type": "command", "command": shlex.join(executable + ["hook"]), "timeout": 5}
            args[args.index("--settings") + 1] = json.dumps({"hooks": {"PreToolUse": [{"hooks": [hook]}]}})
            extra.extend(["--mcp-config", json.dumps({"mcpServers": {"clawket": server}}),
                          "--allowedTools", *("mcp__clawket__" + name for name in TOOLS)])
        else:
            server.update(required=True, enabled_tools=list(TOOLS), tool_timeout_sec=600)
            for k, v in server.items():
                extra.extend(["-c", f"mcp_servers.clawket.{k}=" + json.dumps(v)])
            for name in TOOLS:
                extra.extend(["-c", f'mcp_servers.clawket.tools.{name}.approval_mode="approve"'])
    if host == "claude":
        args.extend(extra)
    else:
        args[-1:-1] = extra
    return args


def _tokens(usage: dict, host: str) -> dict:
    """Canonical input includes cached reads and writes, as in Codex usage."""
    if not isinstance(usage, dict):
        return {}
    names = {"input": "input_tokens", "cached": "cached_input_tokens",
             "output": "output_tokens"}
    if host == "claude":
        names.update(cached="cache_read_input_tokens", writes="cache_creation_input_tokens")
    counts = {}
    for name, field in names.items():
        n = usage.get(field)
        if type(n) is int and 0 <= n < 2**60:
            counts[name] = n
    writes = counts.pop("writes", None)
    if host == "claude" and "input" in counts:
        if writes is None or "cached" not in counts:
            del counts["input"]
        else:
            counts["input"] += writes + counts["cached"]
    if counts.get("cached", 0) > counts.get("input", float("inf")):
        counts.pop("cached")
    return counts


def reported_usage(host, stdout):
    """Preserve billed work even if the output is unusable."""
    try:
        last = json.loads(stdout.rstrip().splitlines()[-1] if host == "codex" else stdout)
    except (ValueError, IndexError):
        return {}
    return _tokens(last.get("usage"), host) if isinstance(last, dict) else {}


def parse(host: str, stdout: str, *, tools=False, refusals=()) -> tuple[str, dict]:
    """Require one successful terminal event. Never forward raw host diagnostics."""
    if host == "claude":
        result = json.loads(stdout)
        if not (isinstance(result, dict) and result.get("type") == "result"
                and result.get("subtype") == "success" and result.get("is_error") is False
                and result.get("stop_reason") in (None, "end_turn", "stop_sequence")
                and not result.get("permission_denials")):
            raise ValueError("Claude session incomplete")
        text = result.get("result")
    elif host == "codex":
        events = [json.loads(line) for line in stdout.splitlines() if line.strip()]
        if not events or not all(isinstance(event, dict) for event in events):
            raise ValueError("Invalid Codex event stream")
        result = events[-1]
        if result.get("type") != "turn.completed":
            raise ValueError("Codex session incomplete")
        text = None
        pending = set()
        denials = list(refusals)
        for event in events[:-1]:
            kind = event.get("type")
            if kind in ("thread.started", "turn.started"):
                if text is not None:
                    raise ValueError("Unexpected new session or turn")
                continue
            item = event.get("item")
            if (kind == "item.completed" and isinstance(item, dict)
                    and item.get("type") == "error" and item.get("severity") == "warning"):
                continue
            # Astra wraps MCP requests in code-mode dispatch events. These
            # carry no permissions. Validate the nested calls independently.
            if tools and kind in ("item.started", "item.completed") and isinstance(item, dict):
                wrapper = (item.get("type") == "tool_call" and item.get("tool") in ("exec", "wait")
                           and item.keys() <= {"id", "type", "tool"})
                scoped = (item.get("type") == "mcp_tool_call" and item.get("server") == "clawket"
                          and item.get("tool") in TOOLS)
                if scoped and kind == "item.completed" and item.get("status") == "failed":
                    # Codex marks an MCP isError reply as failed. Only accept a refusal
                    # actually issued by this session. Transport errors remain fatal.
                    result = item.get("result")
                    observed = (item["tool"], item.get("arguments"),
                                result.get("content") if isinstance(result, dict) else None)
                    if item.get("error") is not None or observed not in denials:
                        raise ValueError("unconfirmed tool failure")
                    denials.remove(observed)
                elif scoped:
                    scoped = item.get("status") == ("in_progress" if kind == "item.started" else "completed")
                if wrapper or scoped:
                    key = (item["type"], item["tool"], item.get("id"))
                    if not isinstance(key[-1], str) or (key in pending) != (kind == "item.completed"):
                        raise ValueError("unexpected tool lifecycle")
                    if kind == "item.started":
                        pending.add(key)
                    else:
                        pending.remove(key)
                    continue
            if not (kind in ("item.started", "item.completed", "item.updated")
                    and isinstance(item, dict) and item.get("type") in ("reasoning", "agent_message")):
                raise ValueError("Unexpected Codex event")
            if kind == "item.completed" and item["type"] == "agent_message":
                if item.get("phase") != "commentary":
                    text = item.get("text")
        if pending:
            raise ValueError("incomplete tool calls")
    else:
        raise ValueError("Unknown host")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("No final answer")
    return text, _tokens(result.get("usage"), host)
