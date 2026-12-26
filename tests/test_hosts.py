"""Host protocol regressions. Optional integration tests only use local fake providers."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
import subprocess
import sys
import tempfile
import threading
import unittest

from clawket import hosts, plan, runner, store
from clawket.hosts import command, parse
from clawket.history import history
from clawket.report import usage


def stream(*events):
    return "\n".join(json.dumps(event) for event in events)


ANSWER = {"type": "item.completed", "item": {"type": "agent_message", "text": "ok"}}
DONE = {"type": "turn.completed", "usage": {
    "input_tokens": 100, "cached_input_tokens": 10, "output_tokens": 2,
}}
CLAUDE = {"type": "result", "subtype": "success", "is_error": False, "result": "ok",
          "stop_reason": "end_turn", "usage": {
              "input_tokens": 70, "cache_creation_input_tokens": 20,
              "cache_read_input_tokens": 10, "output_tokens": 2,
          }}


class SessionResults(unittest.TestCase):
    def test_totals_include_cache_once(self):
        for host, out in [("codex", stream(ANSWER, DONE)), ("claude", stream(CLAUDE))]:
            self.assertEqual(parse(host, out), ("ok", {"input": 100, "cached": 10, "output": 2}))

    def test_usage_is_not_raw_transcript(self):
        usage = {"input_tokens": True, "output_tokens": -2, "text": "PRIVATE"}
        self.assertEqual(parse("codex", stream(ANSWER, DONE | {"usage": usage})), ("ok", {}))

    def test_incomplete_claude_usage_cannot_imply_zero_cache(self):
        for field in ("cache_read_input_tokens", "cache_creation_input_tokens"):
            usage = CLAUDE["usage"].copy()
            del usage[field]
            self.assertNotIn("input", parse("claude", stream(CLAUDE | {"usage": usage}))[1])

    def test_codex_fails_closed(self):
        for out in [
            stream(ANSWER), stream(DONE), stream(ANSWER, DONE, DONE),
            stream(ANSWER, {"type": "turn.failed"}, DONE),
            stream(ANSWER, {"type": "turn.started"}, DONE),
            stream({"type": "item.completed", "item": {"type": "command_execution"}}, ANSWER, DONE),
        ]:
            with self.assertRaises(ValueError):
                parse("codex", out)

    def test_claude_fails_closed(self):
        for change in [
            {"subtype": "error_max_turns"}, {"is_error": True}, {"stop_reason": "max_tokens"},
            {"permission_denials": ["x"]}, {"result": " "},
        ]:
            with self.assertRaises(ValueError):
                parse("claude", stream(CLAUDE | change))

    def test_astra_nested_clawket_events(self):
        wrapper = {"type": "tool_call", "id": "t", "tool": "exec"}
        mcp = {"type": "mcp_tool_call", "id": "m", "tool": "read", "server": "clawket"}

        def trace(call):
            return stream({"type": "item.started", "item": wrapper},
                          {"type": "item.started", "item": call | {"status": "in_progress"}},
                          {"type": "item.completed", "item": call | {"status": "completed"}},
                          {"type": "item.completed", "item": wrapper}, ANSWER, DONE)

        self.assertEqual(parse("codex", trace(mcp), tools=True)[0], "ok")
        for call in [mcp | {"server": "other"}, mcp | {"tool": "shell"},
                     {"type": "command_execution"}, {"type": "tool_call", "tool": "unknown"}]:
            with self.assertRaises(ValueError):
                parse("codex", trace(call), tools=True)
        with self.assertRaises(ValueError):
            parse("codex", trace(mcp))
        with self.assertRaises(ValueError):
            parse("codex", stream({"type": "item.started", "item": wrapper},
                                  ANSWER, DONE), tools=True)

    def test_unknown_host(self):
        with self.assertRaises(ValueError):
            command("other")

    def test_failed_codex_call_must_match_a_local_refusal(self):
        content = [{"type": "text", "text": "write outside scope"}]
        args = {"edits": []}
        call = dict(id="id", type="mcp_tool_call", server="clawket", tool="edit", arguments=args)
        start = {"type": "item.started", "item": dict(call, status="in_progress")}
        failed = {"type": "item.completed", "item": dict(call, status="failed", result=dict(content=content))}
        raw = stream(start, failed, ANSWER, DONE)
        refused = [("edit", args, content)]
        self.assertEqual(parse("codex", raw, tools=True, refusals=refused)[0], "ok")
        for mismatch in ([], [("read", args, content)], [("edit", {"edits": [{}]}, content)]):
            with self.assertRaisesRegex(ValueError, "unconfirmed"):
                parse("codex", raw, tools=True, refusals=mismatch)
        failed["item"]["error"] = "transport error"
        with self.assertRaisesRegex(ValueError, "unconfirmed"):
            parse("codex", stream(start, failed, ANSWER, DONE), tools=True, refusals=refused)


class LocalProvider(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.server.requests.append(body)
        reply = self.server.reply(body)
        if "responses" in self.path:
            events = [
                {"type": "response.created", "response": {"id": "resp_123"}},
                {"type": "response.output_item.done", "item": {
                    "type": "message", "role": "assistant", "status": "completed", "id": "msg_123",
                    "content": [{"type": "output_text", "text": reply}],
                }},
                {"type": "response.completed", "response": {
                    "id": "resp_123", "status": "completed", "usage": {
                        "input_tokens": 100, "input_tokens_details": {"cached_tokens": 10},
                        "output_tokens": 2, "output_tokens_details": {"reasoning_tokens": 0},
                        "total_tokens": 102,
                    },
                }},
            ]
        else:
            events = [
                {"type": "message_start", "message": {
                    "id": "msg_123", "model": body["model"], "role": "assistant",
                    "type": "message", "content": [], "usage": {"input_tokens": 100, "output_tokens": 0},
                }},
                {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": reply}},
                {"type": "content_block_stop", "index": 0},
                {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                 "usage": {"output_tokens": 2}},
                {"type": "message_stop"},
            ]
        if isinstance(reply, tuple):
            tool, args = reply
            index = len(self.server.requests)
            if "responses" in self.path:
                events[1]["item"] = {"type": "function_call", "call_id": f"call_{index}",
                    "id": f"fc_{index}", "name": tool, "namespace": "mcp__clawket",
                    "arguments": json.dumps(args)}
                if tool == "exec_command":
                    del events[1]["item"]["namespace"]
            else:
                events[1]["content_block"] = {"type": "tool_use", "id": f"toolu_{index}",
                                               "name": tool if tool == "Bash" else "mcp__clawket__" + tool, "input": {}}
                events[2]["delta"] = {"type": "input_json_delta", "partial_json": json.dumps(args)}
                events[-2]["delta"]["stop_reason"] = "tool_use"
        data = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def isolated_env(base):
    temp = base / "scratch"
    temp.mkdir()
    for name in (".codex", ".claude"):
        (base / name).mkdir()
    return dict(HOME=str(base), PATH=os.environ["PATH"], TMPDIR=str(temp),
                ANTHROPIC_API_KEY="local-test", ANTHROPIC_BASE_URL="http://127.0.0.1:1",
                HTTPS_PROXY="http://127.0.0.1:1", HTTP_PROXY="http://127.0.0.1:1",
                NO_PROXY="127.0.0.1", GIT_ALLOW_PROTOCOL="file",
                CLAUDE_CONFIG_DIR=str(base / ".claude"), CODEX_HOME=str(base / ".codex"),
                CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1")


@unittest.skipUnless(os.getenv("CLAWKET_TEST_HOSTS") == "1", "requires installed host CLIs")
class OfflineClients(unittest.TestCase):
    def test_fresh_sessions(self):
        scratch = Path(".local/tmp").resolve()
        scratch.mkdir(parents=True, exist_ok=True)
        for host in ("claude", "codex"):
            with self.subTest(host=host), tempfile.TemporaryDirectory(dir=scratch) as tmp:
                with patch.dict(os.environ, isolated_env(Path(tmp)), clear=True):
                    self.local_provider(host, Path(tmp))

    def local_provider(self, host, base, *, installed=False):
        with ThreadingHTTPServer(("127.0.0.1", 0), LocalProvider) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            url = f"http://127.0.0.1:{server.server_port}"

            def local_command(host):
                args = command(host)
                if host == "codex":
                    args[-1:-1] = [
                        "-c", 'model_provider="mock"', "-c", 'model_providers.mock.name="mock"',
                        "-c", f'model_providers.mock.base_url="{url}"',
                        "-c", 'model_providers.mock.wire_api="responses"', "--model", "gpt-5",
                    ]
                return args

            try:
                with patch.dict(os.environ, ANTHROPIC_BASE_URL=url), \
                        patch.object(tempfile, "tempdir", os.environ["TMPDIR"]), \
                        patch.object(hosts, "command", local_command):
                    if installed:
                        self.development(host, base, server, url)
                    self.exercise(host, base, server)
                    self.live_tools(host, base, server)
                    self.staged_tools(host, base, server)
            finally:
                server.shutdown()

    def exercise(self, host, base, server):
        project = base / "work"
        project.mkdir()
        target = project / "report"
        target.write_text("initial")
        steps = []
        for goal, expected in [("add header", "HEADER"), ("add body", "BODY")]:
            check = base / (expected + ".py")
            check.write_text("import json, sys\n"
                             f"if {expected!r} in json.load(sys.stdin)['report']: print('PASS')\n")
            steps.append({"goal": goal, "check": str(check)})
        task = base / "task.json"
        task.write_text(json.dumps({"root": str(project), "host": host, "goal": "edit report",
                                    "history": {"title": "LOCAL_TITLE", "goal": "LOCAL_GOAL",
                                                "milestones": ["LOCAL_FIRST", "LOCAL_LAST"]},
                                    "steps": steps, "write": ["report"], "max_restarts": 1}))
        server.requests = []
        server.reply = lambda req: json.dumps({"changes": {
            "report": "HEADER BODY" if "add body" in json.dumps(req) else "HEADER"
        }})
        with closing(store.connect(project)) as db:
            self.assertEqual(runner.run(db, plan.load(task), "run"), "review")
            row = store.latest(db, project)
            self.assertEqual((row["step"], row["generation"], row["owner"], row["child"]),
                             (2, 2, None, None))
            self.assertEqual(target.read_text(), "HEADER BODY")
            self.assertEqual(len(server.requests), 2)
            self.assertIn("HEADER", json.dumps(server.requests[1]))
            self.assertNotIn("LOCAL_", json.dumps(server.requests))
            for req in server.requests:
                tools = {tool.get("name", tool["type"]) for tool in req.get("tools", [])}
                self.assertLessEqual(tools, {"message_user"} if host == "codex" else set())
                if host == "claude":
                    self.assertIn("Only propose changes", json.dumps(req))
            self.assertEqual(runner.run(db, plan.load(task), "review"), "done")
            item, = history(project, job=row["id"])
            self.assertEqual((item["title"], item["host"], item["dispatches"]), ("LOCAL_TITLE", host, 2))
            self.assertEqual(item["applied_milestones"], ["LOCAL_FIRST", "LOCAL_LAST"])
            self.assertIn("Manual review accepted", item["result_summary"])
            self.assertEqual(len(server.requests), 2)

            server.reply = lambda _: json.dumps({"changes": {"report": "HEADER", "other": "denied"}})
            with self.assertRaisesRegex(ValueError, "scope"):
                runner.run(db, plan.load(task), "run")
            self.assertEqual(store.latest(db, project)["state"], "paused")
            self.assertFalse((project / "other").exists())
            self.assertEqual(target.read_text(), "HEADER BODY")

            server.reply = lambda _: '{"blocked":true}'
            with self.assertRaisesRegex(ValueError, "blocked"):
                runner.run(db, plan.load(task), "resume")
            self.assertEqual(store.latest(db, project)["state"], "paused")
            self.assertEqual(target.read_text(), "HEADER BODY")

    def live_tools(self, host, base, server):
        project = base / "tools"
        project.mkdir()
        target = project / "report"
        target.write_text("PRIVATE_MARKER")
        (project / "ref").write_text("read only")
        task = base / "tools-task.json"
        spec = json.loads((base / "task.json").read_text())
        task.write_text(json.dumps(dict(spec, mode="tools", root=str(project), read=["ref"])))
        server.requests = []
        turns = [
            ("read", {"path": "report"}),
            ("edit", {"edits": [{"path": "report", "old": "PRIVATE_MARKER", "new": "HEADER"}]}),
            ("verify", {}), "READY",
            ("search", {"text": "HEADER"}),
            ("edit", {"edits": [{"path": "report", "old": "HEADER", "new": "HEADER BODY"}]}),
            ("verify", {}), "READY",
        ]
        server.reply = lambda req: turns[len(server.requests) - 1] if len(server.requests) <= len(turns) else "BLOCKED"
        with closing(store.connect(project)) as db:
            self.assertEqual(runner.run(db, plan.load(task), "run"), "review")
            self.assertEqual(len(server.requests), len(turns))
            self.assertNotIn("PRIVATE_MARKER", json.dumps(server.requests[0]))
            self.assertIn("PRIVATE_MARKER", json.dumps(server.requests[1]))
            self.assertNotIn("PRIVATE_MARKER", json.dumps(server.requests[4]))
            self.assertEqual(target.read_text(), "HEADER BODY")
            self.assertEqual(runner.run(db, plan.load(task), "review"), "done")
            turns[:] = [
                ("edit", {"edits": [{"path": "report", "old": "HEADER BODY", "new": "HEADER"},
                                     {"path": "ref", "old": "read only", "new": "changed"}]}),
                "READY"
            ]
            server.requests = []
            with self.assertRaises(ValueError):
                runner.run(db, plan.load(task), "run")
            self.assertIn("outside scope", json.dumps(server.requests[-1]))
            self.assertEqual(target.read_text(), "HEADER BODY")
            self.assertEqual((project / "ref").read_text(), "read only")
            for invalid in (["READY"], [
                ("edit", {"edits": [{"path": "report", "old": "HEADER BODY", "new": "HEADER"}]}),
                ("verify", {}),
                ("edit", {"edits": [{"path": "report", "old": "HEADER", "new": "unverified"}]}),
                "READY",
            ]):
                turns[:] = invalid
                server.requests = []
                with self.assertRaisesRegex(ValueError, "without a verified draft"):
                    runner.run(db, plan.load(task), "resume")
                self.assertEqual(target.read_text(), "HEADER BODY")

    def staged_tools(self, host, base, server):
        project = base / "stages"
        project.mkdir()
        frame, style = project / "frame", project / "style"
        frame.write_text("initial")
        style.write_text("plain")
        structure = base / "structure.py"
        structure.write_text('''import json, sys
if json.load(sys.stdin)["frame"] == "aligned":
    print("PASS")
else:
    print(json.dumps(dict(status="FAIL", rule="gap_px", path="frame", line=1, expected=8, actual=4)))
''')
        detail = base / "style.py"
        detail.write_text('import json,sys\nif json.load(sys.stdin)["style"]=="blue": print("PASS")')
        render = base / "render.py"
        png = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
               "+A8AAQUBAScY42YAAAAASUVORK5CYII=")
        render.write_text('import json,sys\nassert json.load(sys.stdin)["style"]=="blue"\n'
                          f'print(json.dumps(dict(metrics=dict(baseline_px=8),png={png!r})))')
        steps = [dict(goal="frame only", check=str(structure), write=["frame"], handoff=False,
                      note=dict(decision="keep aligned", reason="match reference")),
                 dict(goal="apply color", check=str(detail), write=["style"],
                      evidence=dict(script=str(render), image=True))]
        task = base / "stages.json"
        task.write_text(json.dumps(dict(root=str(project), host=host, mode="tools", goal="layout",
                                        write=["frame", "style"], steps=steps)))
        def edit(path, old, new):
            return "edit", dict(edits=[dict(path=path, old=old, new=new)])

        server.requests = []
        turns = [edit("style", "plain", "early"), edit("frame", "initial", "off"), ("verify", {}),
                 edit("frame", "off", "aligned"), ("verify", {}), edit("frame", "aligned", "late"),
                 edit("style", "plain", "blue"), ("verify", {}), "READY"]
        server.reply = lambda req: turns[len(server.requests) - 1] if len(server.requests) <= len(turns) else "BLOCKED"
        with closing(store.connect(project)) as db:
            self.assertEqual(runner.run(db, plan.load(task), "run"), "review")
            row = store.latest(db, project)
            self.assertEqual((row["step"], row["generation"], row["remaining"]), (2, 1, 0))
            report = usage(db, row, sessions=True)
            self.assertEqual(report["sessions"][0]["last_step"], 2)
            self.assertEqual(report["metrics"]["prefilter"], dict(tested=3, rejected=1, rate=1/3))
            self.assertIsNone(report["metrics"]["tokens_to_pass"])
            self.assertEqual((frame.read_text(), style.read_text()), ("aligned", "blue"))
            self.assertEqual(len(server.requests), len(turns))
            requests = [json.dumps(r) for r in server.requests]
            self.assertNotIn("apply color", requests[0])
            self.assertIn("outside scope", requests[1])
            self.assertIn("gap_px", requests[3])
            self.assertIn("apply color", requests[5])
            self.assertIn("match reference", requests[5])
            self.assertIn("baseline_px", requests[-1])
            self.assertIn(png, requests[-1])
            events = [tuple(e) for e in db.execute("SELECT action,detail FROM events WHERE job=?", (row["id"],))]
            self.assertEqual(sum(e[0] == "denied" for e in events), 2)
            self.assertEqual(sum(e[0] == "evidence" for e in events), 1)
            for raw in (png, "match reference", "baseline_px", "gap_px"):
                self.assertNotIn(raw, str(events))
            self.assertEqual(runner.run(db, plan.load(task), "review"), "done")

    def development(self, host, base, server, url):
        from test_handoff import trees, git
        from clawket.handoff import bind, restore
        repo, first, second = trees(base)
        for root in (first, second):
            (root / "report").write_text("PRIVATE_SOURCE")
        check = base / "pinned.py"
        check.write_text('import sys,json\nif "HEADER" in json.load(sys.stdin)["report"]: print("PASS")')
        task = base / "import.json"
        steps = [dict(goal="header", check=str(check), note=dict(decision="KEEP_HEADER", reason="layout")),
                 dict(goal="append body", check=str(check))]
        task.write_text(json.dumps(dict(root=str(first), goal="UPDATE_REPORT", steps=steps, host=host,
                                        worktrees=True, write=["report"])))
        server.requests = []
        server.reply = lambda req: '{"changes":{"report":"HEADER"}}'
        with closing(store.connect(first)) as db:
            self.assertEqual(runner.run(db, plan.load(task), "run"), "paused")
            job = store.latest(db, first)["id"]
            task.unlink()
            check.unlink()
            git(repo, "worktree", "remove", "--force", first)
            with self.assertRaises(ValueError):
                bind(db, job, 1, second)
            (second / "report").write_text("HEADER")
            bind(db, job, 1, second, 1)
            server.reply = lambda req: "OK"
            args = (["claude", "-p", "hello", "--tools", ""] if host == "claude" else [
                "codex", "exec", "--sandbox", "read-only", "-c", 'model_provider="mock"',
                "-c", 'model_providers.mock.name="mock"', "-c", f'model_providers.mock.base_url="{url}"',
                "-c", 'model_providers.mock.wire_api="responses"', "--model", "gpt-5", "hello"])
            for cwd in (repo, second):
                server.requests = []
                proc = subprocess.run(args, cwd=cwd, text=True, input="", capture_output=True, timeout=40)
                self.assertEqual(proc.returncode, 0, proc.stderr[-500:])
                data = json.dumps(server.requests)
                self.assertTrue(server.requests)
                for marker in (job, "KEEP_HEADER", "UPDATE_REPORT", "append body"):
                    self.assertEqual(marker in data, cwd == second, (marker, proc.stderr[-500:]))
                self.assertNotIn("PRIVATE_SOURCE", data)
                self.assertNotIn("pinned.py", data)
            # Start ordinary, opted-in clients in a real subproject. Only the
            # trusted installed hook can register the launch in the fixture DB.
            from clawket import interactive
            directory = repo / "characters"
            directory.mkdir()
            cli = '"$CLAWKET_PYTHON" -I -B "$CLAWKET_SESSION_CLI"'
            save = cli + " checkpoint --result CHECKED_LAYOUT --decision keep --next compare -- /usr/bin/true"
            if host == "claude":
                args = ["claude", "-p", "hello", "--tools", "Bash", "--allowedTools", "Bash"]
            else:
                args[3] = "workspace-write"
                args[4:4] = ["-c", f'sandbox_workspace_write.writable_roots=["{base}"]']
            for index in range(2):
                server.requests = []
                def interactive_reply(req):
                    if index or len(server.requests) != 1:
                        return "OK"
                    return ("exec_command", {"cmd": save}) if host == "codex" else ("Bash", {"command": save})
                server.reply = interactive_reply
                launch = [sys.executable, "-I", "-B", interactive.__file__, "launch", *args]
                proc = subprocess.run(launch, cwd=directory, text=True, input="", capture_output=True, timeout=40)
                self.assertEqual(proc.returncode, 0, proc.stderr[-500:])
                data = json.dumps(server.requests)
                self.assertTrue("Clawket interactive session registered" in data, proc.stderr[-500:])
                self.assertEqual("CHECKED_LAYOUT" in json.dumps(server.requests[0]), index == 1)
                row = db.execute("SELECT id,host FROM interactive_sessions WHERE root=? ORDER BY id DESC",
                                 (str(directory),)).fetchone()
                self.assertEqual(row["host"], host)
                if index == 0:
                    count = db.execute("SELECT count(*) FROM interactive_checkpoints WHERE owner=?",
                                       (row["id"],)).fetchone()[0]
                    self.assertEqual(count, 1, proc.stderr[-850:] + str([v[:260] for v in data.split("function_call_output")[1:]]))
            server.reply = lambda req: '{"changes":{"report":"HEADER BODY"}}'
            self.assertEqual(runner.run(db, restore(db, job), "resume"), "review")
            self.assertEqual((second / "report").read_text(), "HEADER BODY")
            self.assertEqual(runner.run(db, restore(db, job), "review"), "done")
