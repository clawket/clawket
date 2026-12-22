from base64 import b64decode, b64encode
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import zlib

from clawket import plan, store
from clawket.feedback import CheckFailure, RepeatedFailure, diagnostic, evidence
from clawket.report import usage
from clawket.workspace import Workspace


class ScopedTools(unittest.TestCase):
    def setUp(self):
        tmp = Path(".local/tmp").resolve()
        tmp.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=tmp)
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        self.root = base / "repo"
        self.root.mkdir()
        (self.root / "code.py").write_text("zero\nvalue = 0\nzero\n")
        (self.root / "empty").touch()
        (self.root / "ref").write_text("other\n" * 256 + "this line is private until read")
        checker = base / "ok.py"
        checker.write_text("print('PASS')")
        self.task = base / "task.json"
        self.task.write_text(json.dumps(dict(
            root=str(self.root), mode="tools", host="codex", goal="fix price",
            read=["ref"], write=["code.py", "new.txt", "empty"],
            steps=[{"goal": "use 1", "check": str(checker)}])))
        self.plan = plan.load(self.task)
        with patch.dict(os.environ, XDG_DATA_HOME=str(base / "state")):
            self.db = store.connect(self.root)
        self.addCleanup(self.db.close)
        self.job = store.claim(self.db, self.plan, "run")
        self.job.event("bound", child=123, state="running")
        self.ws = Workspace(self.plan, self.job, 0)

    def call(self, name, **args):
        return self.ws.dispatch(name, args)

    def test_read_on_demand(self):
        self.assertNotIn("private until read", plan.prompt(self.plan, 0))
        self.assertIn("private until read", self.call("read", path="ref", start=257))
        self.assertNotIn("private until read", self.call("read", path="ref", limit=2))
        self.assertIn("code.py", self.call("search", text="value"))
        self.assertIn("value = 0", self.call("read", path="code.py"))
        for args in (dict(path="../code.py"), dict(path="ref", start=-1),
                     dict(path="/etc/hosts"), dict(path="code.py", limit=True)):
            with self.assertRaises(ValueError):
                self.call("read", **args)

    def test_edit_is_atomic_and_requires_unique_matches(self):
        valid = dict(path="code.py", old="value = 0", new="value = 1")
        for invalid in (dict(path="ref", old="other", new="no"),
                        dict(path="code.py", old="zero", new="one"),
                        dict(path="../other", old="", new="oops")):
            with self.assertRaises(ValueError):
                self.call("edit", edits=[valid, invalid])
            self.assertEqual(self.ws.files, self.plan.files)
        self.call("edit", edits=[valid, dict(path="new.txt", old="", new="added")])
        self.assertIn("value = 1", self.call("read", path="code.py"))
        self.assertIn("value = 0", (self.root / "code.py").read_text())
        self.assertFalse((self.root / "new.txt").exists())
        with self.assertRaises(ValueError):
            self.call("edit", edits=[valid])

    def test_invalid_commands_never_spawn(self):
        for name in ("exec", "bash", "launch", "cancel", "approve"):
            with self.assertRaises(ValueError):
                self.call(name, command="echo unsafe")

    def test_read_escaped_single_line_and_empty_file(self):
        value = '가"\t' * 15000
        self.call("edit", edits=[dict(path="empty", old="", new=value)])
        combined = ""
        while True:
            page = self.call("read", path="empty", limit=1, offset=len(combined))
            self.assertLessEqual(len(page), 12000)
            data = json.loads(page)
            combined += data["content"]
            if "next_offset" not in data:
                break
            self.assertEqual(data["next_offset"], len(combined))
        self.assertEqual(combined, value)
        for invalid in (len(value) + 1, False, -1):
            with self.assertRaises(ValueError):
                self.call("read", path="empty", offset=invalid)
        with self.assertRaisesRegex(ValueError, "exactly once"):
            self.call("edit", edits=[dict(path="new.txt", old="", new="aaa"),
                                     dict(path="new.txt", old="aa", new="b")])

    def test_edit_invalidates_previous_check(self):
        self.call("edit", edits=[dict(path="empty", old="", new="a")])
        self.assertEqual(self.ws.dispatch("verify", {}, lambda _: True), "PASS")
        self.call("edit", edits=[dict(path="empty", old="a", new="b")])
        self.assertIsNone(self.ws.checked)
        self.assertIn("FAIL", self.ws.dispatch("verify", {}, lambda _: False))
        self.assertFalse(self.ws.checked)

    def test_revoked_or_stale_calls_fail_before_read(self):
        self.job.event("closing", state="checking")
        with self.assertRaises(ValueError):
            self.call("read", path="ref")
        self.job.event("bound", state="running")
        self.db.execute("update jobs set generation = generation + 1")
        with self.assertRaises(ValueError):
            self.call("read", path="ref")

    def test_replay_is_bound_to_payload_and_live_session(self):
        verify = Mock(return_value=True)
        folder = self.root.parent

        def request(call, name, **args):
            (folder / "request").write_text(json.dumps(dict(id=call, name=name, args=args)))
            self.ws.poll(folder, verify)
            output = folder / "response"
            response = json.loads(output.read_text())
            output.unlink()
            return response

        edit = dict(path="empty", old="", new="a")
        response = request(1, "edit", edits=[edit])
        self.assertEqual(response, request(1, "edit", edits=[edit]))
        self.assertFalse(response["isError"])
        passed = request(2, "verify")
        request(3, "edit", edits=[dict(path="empty", old="a", new="b")])
        self.assertEqual(passed, request(2, "verify"))
        self.assertIsNone(self.ws.checked)
        verify.assert_called_once()
        with self.assertRaisesRegex(ValueError, "different content"):
            request(1, "read", path="ref")
        self.job.event("checking", state="checking")
        with self.assertRaisesRegex(ValueError, "stale"):
            request(2, "verify")
        self.assertFalse((folder / "response").exists())

    def test_handoff_prompt_does_not_grow_with_history(self):
        step = self.plan.task["steps"][0]
        self.plan.task["steps"] = [dict(step, goal=f"obsolete step {n} " + "x" * 3000) for n in range(200)]
        self.plan.task["steps"].extend([dict(step, goal="prior"), dict(step, goal="current")])
        payload = plan.prompt(self.plan, 201)
        self.assertLess(len(payload), 1000)
        self.assertNotIn("obsolete", payload)
        self.assertEqual(json.loads(payload)["last_verified"], "prior")
        self.assertEqual(json.loads(payload)["step"], "current")

    def test_changed_inputs_pause_before_read(self):
        (self.root / "ref").write_text("stale")
        with self.assertRaises(ValueError):
            self.call("read", path="ref")

    def test_only_public_diagnostics_and_approved_images(self):
        safe = dict(status="FAIL", rule="layout", path="code.py", line=1, expected=8, actual=4)
        self.assertEqual(diagnostic(json.dumps(safe), self.plan.files), safe)
        for extra in [dict(stdout="private"), dict(actual="private"), dict(path="unlisted"),
                      dict(rule="private text here"), dict(actual=float("nan")), dict(line=0)]:
            self.assertEqual(diagnostic(json.dumps(safe | extra), self.plan.files), {})
        for text in ("private", "{}", '{"status":"FAIL","rule":"x","rule":"y"}', "[" * 1200):
            self.assertEqual(diagnostic(text, self.plan.files), {})
        for data in (dict(metrics=dict(private="raw")), dict(metrics=dict(error=float("inf"))),
                     dict(metrics={}), dict(metrics=dict(pixels=1), extra="raw")):
            with self.assertRaises(ValueError):
                evidence(json.dumps(data), True)
        image = json.dumps(dict(metrics=dict(pixels=1), png="aGVsbG8="))
        with self.assertRaisesRegex(ValueError, "not approved"):
            evidence(image, False)
        with self.assertRaisesRegex(ValueError, "PNG"):
            evidence(image, True)

    def test_repeated_verify_stops_without_rerunning_checker(self):
        self.call("edit", edits=[dict(path="empty", old="", new="x")])
        checker = Mock(side_effect=CheckFailure("id", {"rule": "columns", "path": "ref"}))
        reply = json.loads(self.ws.dispatch("verify", {}, checker))
        self.assertEqual(reply["rule"], "columns")
        self.assertIn("writable", reply["action"])
        with self.assertRaises(RepeatedFailure):
            self.ws.dispatch("verify", {}, checker)
        checker.assert_called_once()

    def test_project_preview_rejects_invalid_pixels_and_removes_metadata(self):
        png = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
                        "+A8AAQUBAScY42YAAAAASUVORK5CYII=")

        def chunk(kind, body):
            return len(body).to_bytes(4, "big") + kind + body + zlib.crc32(kind + body).to_bytes(4, "big")

        def check(data):
            return evidence(json.dumps({"metrics": {"px": 1}, "png": b64encode(data).decode()}), True)

        header, end = png[:33], png[-12:]
        private = chunk(b"tEXt", b"description\0private")
        self.assertEqual(b64decode(check(header + private + png[33:])["png"]), png)
        for bad in (header + b"private" + end, header + end, png[:42] + b"x" + png[43:],
                    header + chunk(b"IDAT", b"private") + end,
                    header + chunk(b"IDAT", zlib.compress(b"\x00" * 5000)) + end,
                    header + chunk(b"IDAT", zlib.compress(b"\x09\x00\x00")) + end):
            with self.assertRaisesRegex(ValueError, "PNG"):
                check(bad)

    def test_comparisons_only_within_the_same_rule_and_target(self):
        old = ""
        for value, rule in [(5, "width"), (8, "other"), (4, "width"), (7, "width")]:
            self.call("edit", edits=[dict(path="empty", old=old, new=str(value))])
            old = str(value)
            check = Mock(side_effect=CheckFailure("id", dict(rule=rule, expected=10, actual=value)))
            if value == 7:
                with self.assertRaises(RepeatedFailure):
                    self.ws.dispatch("verify", {}, check)
            else:
                self.ws.dispatch("verify", {}, check)
        status = usage(self.db, self.job.current())
        self.assertEqual(status["metrics"]["convergence"], dict(compared=1, improved=1, rate=1))
        self.assertNotIn("width", str(status))
