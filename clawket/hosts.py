"""Fresh, noninteractive sessions. The caller supplies an isolated cwd and stdin."""
import json
from pathlib import Path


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
    writes = counts.pop("writes", 0)
    if host == "claude" and "input" in counts:
        counts["input"] += writes + counts.get("cached", 0)
    if counts.get("cached", 0) > counts.get("input", float("inf")):
        counts.pop("cached")
    return counts


def parse(host: str, stdout: str) -> tuple[str, dict]:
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
            if not (kind in ("item.started", "item.completed", "item.updated")
                    and isinstance(item, dict) and item.get("type") in ("reasoning", "agent_message")):
                raise ValueError("Unexpected Codex event")
            if kind == "item.completed" and item["type"] == "agent_message":
                text = item.get("text")
    else:
        raise ValueError("Unknown host")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("No final answer")
    return text, _tokens(result.get("usage"), host)
