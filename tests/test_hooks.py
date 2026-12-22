"""Exercise the actual POSIX command registered for each plugin event."""
import json
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]


class PluginHooks(unittest.TestCase):
    def test_managed_tool_hook_defers_only_scoped_tools(self):
        for tool in ("mcp__clawket__verify", "mcp__clawket__edit", "Write", "Bash", "Agent",
                     "mcp__other__edit", "mcp__clawket__shell", None, [], {}):
            response = subprocess.run(
                [sys.executable, "-I", "-B", ROOT / "clawket/bridge.py", "hook"],
                input=json.dumps({"tool_name": tool}), text=True,
                capture_output=True, check=True, timeout=5)
            if tool in ("mcp__clawket__verify", "mcp__clawket__edit"):
                self.assertEqual(response.stdout, "")
            else:
                output = json.loads(response.stdout)["hookSpecificOutput"]
                self.assertEqual(output["permissionDecision"], "deny")

    def dispatch(self, event, mode=None, payload=None):
        hooks = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]
        group, = hooks[event]
        self.assertNotIn("matcher", group)
        hook, = group["hooks"]
        return subprocess.run(
            ["/bin/sh", "-c", hook["command"]],
            env={} if mode is None else {"CLAWKET_MANAGED": mode},
            input=json.dumps(payload), text=True, check=True,
            cwd=ROOT, capture_output=True, timeout=hook["timeout"],
        ).stdout

    def test_no_injection_or_permission_change_in_unmanaged_sessions(self):
        for mode in (None, "0", "true"):
            for event in ("SessionStart", "PreToolUse"):
                self.assertEqual(self.dispatch(event, mode), "")

    def test_instructs_managed_session_to_only_return_proposals(self):
        output = json.loads(self.dispatch("SessionStart", "1"))["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "SessionStart")
        self.assertIn("JSON", output["additionalContext"])

    def test_all_tools_and_unrecognized_inputs_denied(self):
        for tool in ("Bash", "Write", "apply_patch", "mcp__server__tool", "Agent", None):
            with self.subTest(tool=tool):
                payload = {"tool_name": tool, "tool_input": {"command": "sensitive"}}
                result = self.dispatch("PreToolUse", "1", payload)
                output = json.loads(result)["hookSpecificOutput"]
                self.assertEqual(output["hookEventName"], "PreToolUse")
                self.assertEqual(output["permissionDecision"], "deny")
                self.assertNotIn("sensitive", result)
