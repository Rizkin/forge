import json, os, stat, sys, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
TMP = tempfile.mkdtemp(prefix="forge-local-llm-test-")
sys.path.insert(0, BIN)
from forgelib import common, events, local_llm  # noqa: E402

MARKER = "PROMPTMARKER-diff --git a/x b/x"
ANSWER_MARKER = "ANSWERMARKER-secret-ish text"
SCHEMA = {"type": "object", "properties": {"class": {"type": "string", "enum": list(events.ERROR_CLASSES)}}, "required": ["class"]}


def is_label(v):
    return v.get("class") in events.ERROR_CLASSES


class FakeOllama:
    """A stdlib Ollama stand-in. mode: good | badjson | text | wrongclass | slow | http500."""

    def __init__(self):
        self.mode, self.requests, self.content = "good", [], '{"class": "auth"}'
        self.tags = ["lfm3:latest"]
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.requests.append({"path": self.path, "body": None})
                data = json.dumps({"models": [{"name": n} for n in outer.tags]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append({"path": self.path, "body": body})
                if outer.mode == "slow":
                    time.sleep(1.5)
                if outer.mode == "http500":
                    self.send_response(500)
                    self.end_headers()
                    self.wfile.write(b'{"error":"boom"}')
                    return
                content = {"badjson": "not json {", "text": "- a lesson\n- another", "wrongclass": '{"class": "banana"}'}.get(outer.mode, outer.content)
                out = {"model": "lfm3", "message": {"role": "assistant", "content": content}, "done": True, "done_reason": "stop",
                       "prompt_eval_count": 41, "eval_count": 9, "total_duration": 1}
                data = json.dumps(out).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def spool(state, project="lp", task="T-1"):
    path = os.path.join(state, "events", project, task + ".jsonl")
    return [json.loads(l) for l in open(path).read().splitlines()] if os.path.exists(path) else []


class Base(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(dir=TMP)
        saved = {k: os.environ.get(k) for k in ("FORGE_STATE_DIR", "FORGE_PARENT_SPAN", "FORGE_TRACE_RUN", "FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE")}
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in saved.items()])
        os.environ["FORGE_STATE_DIR"] = self.state
        for k in ("FORGE_PARENT_SPAN", "FORGE_TRACE_RUN", "FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE"):
            os.environ.pop(k, None)
        self.fake = FakeOllama()
        self.addCleanup(self.fake.close)
        self.bin = tempfile.mkdtemp(dir=TMP)
        self.claude_log = os.path.join(self.bin, "calls.log")
        self.claude_reply = json.dumps({"type": "result", "result": '{"class": "unknown"}',
                                        "modelUsage": {"claude-haiku-5-5": {"inputTokens": 3, "outputTokens": 9}}})
        self.have_claude = True
        script = os.path.join(self.bin, "claude")
        with open(script, "w") as f:
            f.write('#!/bin/bash\necho "$@" >> "$FAKE_CLAUDE_LOG"\nprintf \'%s\' "$FAKE_CLAUDE_REPLY"\n')
        os.chmod(script, 0o755)
        self.empty = tempfile.mkdtemp(dir=TMP)
        for target in (mock.patch.object(common, "tier1_env", side_effect=self.env),
                       mock.patch.object(common, "load_secrets", return_value={}),
                       mock.patch.object(common, "_secret_values", None)):
            target.start()
            self.addCleanup(target.stop)

    def env(self, *a, **k):
        return {"PATH": self.bin if self.have_claude else self.empty,
                "FAKE_CLAUDE_LOG": self.claude_log, "FAKE_CLAUDE_REPLY": self.claude_reply}

    def cfg(self, **over):
        c = {"enabled": True, "url": f"http://127.0.0.1:{self.fake.port}", "model": "lfm3", "keep_alive": "30m", "timeout_s": 0.5}
        c.update(over)
        return {"local_llm": c}

    def claude_calls(self):
        return open(self.claude_log).read().splitlines() if os.path.exists(self.claude_log) else []

    def chore(self, name="error_label", prompt=MARKER, **kw):
        kw.setdefault("cfg", self.cfg())
        kw.setdefault("project", "lp")
        kw.setdefault("task", "T-1")
        return local_llm.chore(name, prompt, **kw)

    def rows(self):
        p = local_llm.decisions_path()
        return [json.loads(l) for l in open(p).read().splitlines()] if os.path.exists(p) else []


class Routes(Base):
    def test_good_json_answers_locally_and_sends_the_documented_request(self):
        value, route = self.chore(schema=SCHEMA, validate=is_label)
        self.assertEqual((value, route), ({"class": "auth"}, "local"))
        req = self.fake.requests[0]
        self.assertEqual(req["path"], "/api/chat")
        b = req["body"]
        self.assertIs(b["think"], False)
        self.assertIs(b["stream"], False)
        self.assertEqual(b["format"], SCHEMA)
        self.assertEqual(b["model"], "lfm3")
        self.assertEqual(b["keep_alive"], "30m")
        self.assertEqual(b["options"], {"temperature": 0, "num_ctx": 8192, "num_predict": 512})  # G-07 L06: the answer is capped
        self.assertEqual(b["messages"][-1], {"role": "user", "content": MARKER})
        self.assertEqual(self.claude_calls(), [])

    def test_bad_json_falls_back_to_haiku(self):
        self.fake.mode = "badjson"
        value, route = self.chore(schema=SCHEMA, validate=is_label)
        self.assertEqual((value, route), ({"class": "unknown"}, "haiku"))
        sent = "\n".join(self.claude_calls())
        self.assertIn("--model haiku", sent)
        self.assertIn("--output-format json", sent)

    def test_an_answer_failing_validate_falls_back_to_haiku(self):
        self.fake.mode = "wrongclass"
        self.assertEqual(self.chore(schema=SCHEMA, validate=is_label), ({"class": "unknown"}, "haiku"))

    def test_http_error_falls_back_to_haiku(self):
        self.fake.mode = "http500"
        self.assertEqual(self.chore(schema=SCHEMA, validate=is_label)[1], "haiku")

    def test_a_slow_answer_times_out_and_falls_back_to_haiku(self):
        self.fake.mode = "slow"
        t0 = time.monotonic()
        self.assertEqual(self.chore(schema=SCHEMA, validate=is_label)[1], "haiku")
        self.assertLess(time.monotonic() - t0, 1.4)

    def test_no_server_falls_back_to_haiku(self):
        cfg = self.cfg(url=f"http://127.0.0.1:{free_port()}")
        self.assertEqual(self.chore(schema=SCHEMA, validate=is_label, cfg=cfg)[1], "haiku")

    def test_no_server_and_no_claude_gives_the_template(self):
        self.have_claude = False
        cfg = self.cfg(url=f"http://127.0.0.1:{free_port()}")
        self.assertEqual(self.chore(schema=SCHEMA, validate=is_label, cfg=cfg, template={"class": "unknown"}),
                         ({"class": "unknown"}, "template"))
        self.assertEqual(self.chore(schema=SCHEMA, validate=is_label, cfg=cfg), (None, "template"))

    def test_a_callable_template_is_called(self):
        self.have_claude = False
        cfg = self.cfg(enabled=False)
        self.assertEqual(self.chore(cfg=cfg, template=lambda: "made up"), ("made up", "template"))

    def test_haiku_false_skips_haiku_and_goes_to_the_template(self):
        self.fake.mode = "badjson"
        self.assertEqual(self.chore(schema=SCHEMA, validate=is_label, haiku=False, template={"class": "unknown"}),
                         ({"class": "unknown"}, "template"))
        self.assertEqual(self.claude_calls(), [])

    def test_haiku_reply_that_does_not_parse_gives_the_template(self):
        self.fake.mode = "badjson"
        self.claude_reply = json.dumps({"type": "result", "result": "sorry, no"})
        self.assertEqual(self.chore(schema=SCHEMA, validate=is_label, template={"class": "unknown"}), ({"class": "unknown"}, "template"))

    def test_disabled_goes_straight_to_haiku_and_never_touches_the_server(self):
        self.assertEqual(self.chore(schema=SCHEMA, cfg=self.cfg(enabled=False))[1], "haiku")
        self.assertEqual(self.fake.requests, [])

    def test_a_missing_local_llm_section_means_disabled(self):
        self.assertEqual(self.chore(schema=SCHEMA, cfg={})[1], "haiku")
        self.assertEqual(self.fake.requests, [])

    def test_without_a_schema_the_text_comes_back_as_is(self):
        self.fake.mode = "text"
        self.assertEqual(self.chore("lessons_draft"), ("- a lesson\n- another", "local"))

    def test_haiku_gets_the_stored_system_text_ahead_of_the_prompt(self):
        self.fake.mode = "badjson"
        self.chore("error_label", validate=is_label)
        sent = "\n".join(self.claude_calls())
        self.assertIn(local_llm.load_prompt("error_label")["system"][:40], sent)
        self.assertIn(MARKER, sent)

    def test_a_given_haiku_prompt_is_sent_verbatim_without_the_system_text(self):
        self.fake.mode = "badjson"
        self.chore("error_label", validate=is_label, haiku_prompt="CUSTOM-HAIKU-TEXT")
        sent = "\n".join(self.claude_calls())
        self.assertIn("CUSTOM-HAIKU-TEXT", sent)
        self.assertNotIn(local_llm.load_prompt("error_label")["system"][:40], sent)
        self.assertNotIn(MARKER, sent)

    def test_a_structured_haiku_answer_is_checked_too(self):
        self.fake.mode = "badjson"
        self.claude_reply = json.dumps({"type": "result", "result": '{"class": "banana"}'})
        self.assertEqual(self.chore(schema=SCHEMA, validate=is_label, template={"class": "unknown"}), ({"class": "unknown"}, "template"))

    def test_the_result_carries_haiku_usage_for_the_ledger(self):
        self.fake.mode = "badjson"
        r = local_llm.run("error_label", MARKER, cfg=self.cfg(), schema=SCHEMA, validate=is_label, project="lp", task="T-1")
        self.assertEqual(r.route, "haiku")
        self.assertEqual([(u["in"], u["out"]) for u in r.usage], [(3, 9)])

    def test_a_validate_that_raises_counts_as_failed(self):
        def boom(v):
            raise ValueError("x")
        self.assertEqual(self.chore(schema=SCHEMA, validate=boom), (None, "template"))  # Haiku's structured answer is checked by the same rule


class Spans(Base):
    def call_spans(self):
        return [r for r in spool(self.state) if r["name"] == "model.call"]

    def attrs(self):
        merged = {}
        for r in self.call_spans():
            merged.update(r["attrs"])
        return merged

    def test_a_local_answer_emits_one_span_with_route_model_tokens_and_seconds(self):
        self.chore(schema=SCHEMA, validate=is_label)
        recs = self.call_spans()
        self.assertEqual([r["type"] for r in recs], ["start", "end"])
        a = self.attrs()
        self.assertEqual((a["route"], a["model"], a["outcome"], a["node"]), ("local", "lfm3", "pass", "error_label"))
        self.assertEqual((a["tokens_in"], a["tokens_out"]), (41, 9))
        self.assertIn("seconds", a)

    def test_fallback_routes_are_marked(self):
        self.fake.mode = "badjson"
        self.chore(schema=SCHEMA, validate=is_label)
        self.assertEqual((self.attrs()["route"], self.attrs()["outcome"]), ("haiku", "fallthrough"))

    def test_the_template_route_is_an_error_outcome(self):
        self.have_claude = False
        self.chore(schema=SCHEMA, cfg=self.cfg(enabled=False), template={"class": "unknown"})
        self.assertEqual((self.attrs()["route"], self.attrs()["outcome"]), ("template", "error"))

    def test_no_prompt_or_answer_text_reaches_the_spool_or_the_error_log(self):
        self.fake.content = json.dumps({"class": "auth", "why": ANSWER_MARKER})
        self.chore(schema=SCHEMA, validate=is_label)
        self.fake.mode = "badjson"
        self.chore(schema=SCHEMA, validate=is_label)
        text = open(os.path.join(self.state, "events", "lp", "T-1.jsonl")).read()
        self.assertTrue(text)
        errlog = os.path.join(self.state, "errors.log")
        text += open(errlog).read() if os.path.exists(errlog) else ""
        for needle in (MARKER, ANSWER_MARKER, "diff --git"):
            self.assertNotIn(needle, text)


class DecisionLog(Base):
    def test_a_local_answer_writes_one_row_with_every_field(self):
        self.chore(schema=SCHEMA, validate=is_label)
        (row,) = self.rows()
        self.assertEqual(set(row), {"ts", "chore", "prompt_version", "input", "output", "check", "route_used", "seconds", "truth", "seq"})
        self.assertEqual((row["chore"], row["route_used"], row["truth"]), ("error_label", "local", None))
        self.assertEqual(row["check"]["result"], "pass")
        self.assertIn("PROMPTMARKER", row["input"])
        self.assertEqual(json.loads(row["output"]), {"class": "auth"})
        self.assertIsInstance(row["seconds"], float)

    def test_the_file_and_its_folder_are_private(self):
        self.chore(schema=SCHEMA, validate=is_label)
        p = local_llm.decisions_path()
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(p)).st_mode), 0o700)
        self.assertTrue(p.startswith(self.state))

    def test_input_and_output_go_through_the_redact_helper(self):
        secret = "sk-" + "A1b2C3d4" * 4
        self.fake.content = json.dumps({"class": "auth", "note": secret})
        self.chore(prompt="line one\nline two token=" + secret, schema=SCHEMA, validate=is_label)
        (row,) = self.rows()
        self.assertNotIn(secret, json.dumps(row))
        self.assertIn("<redacted>", row["input"])
        self.assertNotIn("\n", row["input"])

    def test_a_failed_check_and_the_fallback_route_are_recorded(self):
        self.fake.mode = "wrongclass"
        self.chore(schema=SCHEMA, validate=lambda v: "label not in ERROR_CLASSES" if not is_label(v) else True)
        (row,) = self.rows()
        self.assertEqual(row["route_used"], "haiku")
        self.assertEqual(row["check"], {"result": "fail", "rule": "label not in ERROR_CLASSES"})

    def test_bad_json_is_a_decision_with_a_failed_check(self):
        self.fake.mode = "badjson"
        self.chore(schema=SCHEMA, validate=is_label)
        (row,) = self.rows()
        self.assertEqual((row["check"]["result"], row["check"]["rule"]), ("fail", "json"))

    def test_calls_that_did_not_reach_the_model_write_no_row(self):
        self.chore(schema=SCHEMA, cfg=self.cfg(enabled=False))
        self.chore(schema=SCHEMA, cfg=self.cfg(url=f"http://127.0.0.1:{free_port()}"))
        self.fake.mode = "slow"
        self.chore(schema=SCHEMA, validate=is_label)
        self.fake.mode = "http500"
        self.chore(schema=SCHEMA, validate=is_label)
        self.assertEqual(self.rows(), [])

    def test_rotation_keeps_the_last_5000_rows_and_the_mode(self):
        p = local_llm.decisions_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            for i in range(5000):
                f.write(json.dumps({"n": i}) + "\n")
        os.chmod(p, 0o600)
        self.chore(schema=SCHEMA, validate=is_label)
        rows = self.rows()
        self.assertEqual(len(rows), 5000)
        self.assertEqual(rows[0], {"n": 1})
        self.assertEqual(rows[-1]["chore"], "error_label")
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)

    def test_the_log_is_never_read_by_the_observability_code(self):
        for name in ("obs.py", "events.py"):
            with open(os.path.join(BIN, "forgelib", name)) as f:
                self.assertNotIn("decisions.jsonl", f.read())


class PromptStore(Base):
    CHORES = ("lessons_draft", "error_label", "status_line", "task_note_status", "quota_reset")

    def test_every_chore_has_a_valid_v1_file_in_templates(self):
        for name in self.CHORES:
            p = local_llm.load_prompt(name)
            self.assertEqual(p["version"], 1, name)
            self.assertTrue(p["system"], name)
            self.assertLessEqual(len(p["examples"]), 6, name)
            self.assertTrue(os.path.exists(os.path.join(HERE, "..", "templates", "local_llm", name + ".json")), name)

    def test_the_error_label_enum_is_the_events_enum(self):
        self.assertEqual(local_llm.load_prompt("error_label")["schema"]["properties"]["class"]["enum"], list(events.ERROR_CLASSES))

    def test_every_example_passes_its_own_chore_check(self):
        for name in self.CHORES:
            for ex in local_llm.load_prompt(name)["examples"]:
                value = ex["output"] if name == "lessons_draft" else json.loads(ex["output"])
                self.assertIs(local_llm.CHECKS[name](value, **ex.get("ctx", {})), True, (name, ex["output"]))

    def test_the_stored_prompt_and_examples_go_to_the_model_in_order(self):
        self.chore("error_label", schema=None, validate=is_label)
        msgs = self.fake.requests[0]["body"]["messages"]
        p = local_llm.load_prompt("error_label")
        self.assertEqual(msgs[0], {"role": "system", "content": p["system"]})
        self.assertEqual([m["role"] for m in msgs[1:-1]], ["user", "assistant"] * len(p["examples"]))
        self.assertEqual(msgs[-1]["content"], MARKER)

    def test_the_stored_schema_is_used_when_the_caller_gives_none(self):
        self.chore("error_label", validate=is_label)
        self.assertEqual(self.fake.requests[0]["body"]["format"], local_llm.load_prompt("error_label")["schema"])

    def test_the_decision_row_names_the_prompt_version(self):
        self.chore("error_label", validate=is_label)
        self.assertEqual(self.rows()[0]["prompt_version"], "v1")

    def test_an_active_pointer_in_the_state_folder_selects_another_version(self):
        d = os.path.join(self.state, "local_llm", "prompts", "error_label")
        os.makedirs(d)
        json.dump({"version": 2, "system": "SYS2", "examples": [], "schema": SCHEMA}, open(os.path.join(d, "v2.json"), "w"))
        json.dump({"version": 2}, open(os.path.join(d, "active.json"), "w"))
        self.chore("error_label", validate=is_label)
        self.assertEqual(self.fake.requests[0]["body"]["messages"][0]["content"], "SYS2")
        self.assertEqual(self.rows()[0]["prompt_version"], "v2")

    def test_a_broken_active_pointer_falls_back_to_v1(self):
        d = os.path.join(self.state, "local_llm", "prompts", "error_label")
        os.makedirs(d)
        open(os.path.join(d, "active.json"), "w").write("{nope")
        self.assertEqual(local_llm.load_prompt("error_label")["version"], 1)

    def test_an_unknown_chore_has_no_stored_prompt_and_still_works(self):
        self.assertEqual(self.chore("no_such_chore", schema=SCHEMA, validate=is_label)[1], "local")
        self.assertEqual(self.rows()[0]["prompt_version"], "none")
        self.assertEqual(self.fake.requests[0]["body"]["messages"], [{"role": "user", "content": MARKER}])


class Checks(unittest.TestCase):
    def test_lessons_accepts_bullets_only(self):
        ok = local_llm.CHECKS["lessons_draft"]
        self.assertIs(ok("- one\n- two"), True)
        self.assertIs(ok("- No new lessons."), True)
        self.assertIsNot(ok("Here are the lessons:\n- one"), True)
        self.assertIsNot(ok(""), True)
        self.assertIsNot(ok("\n".join(f"- {i}" for i in range(16))), True)
        self.assertIs(ok("\n".join(f"- {i}" for i in range(15))), True)

    def test_lessons_rejects_anything_the_redact_pass_would_change(self):
        ok = local_llm.CHECKS["lessons_draft"]
        self.assertIsNot(ok("- key sk-" + "Ab1" * 10), True)
        self.assertIsNot(ok("- " + "x" * 60), True)

    def test_error_label_must_be_in_the_enum(self):
        ok = local_llm.CHECKS["error_label"]
        self.assertIs(ok({"class": "auth"}), True)
        self.assertIsNot(ok({"class": "banana"}), True)
        self.assertIsNot(ok({}), True)
        self.assertIsNot(ok("auth"), True)

    def test_quota_reset_must_parse_as_hh_mm(self):
        ok = local_llm.CHECKS["quota_reset"]
        self.assertIs(ok({"reset": "14:30"}), True)
        self.assertIs(ok({"reset": None}), True)
        self.assertIsNot(ok({"reset": "25:00"}), True)
        self.assertIsNot(ok({"reset": "2:30 pm"}), True)

    def test_status_line_is_short_and_names_the_task_and_stage(self):
        ok = local_llm.CHECKS["status_line"]
        self.assertIs(ok({"line": "T-004 Review, fix round 1"}, task="T-004", stage="Review"), True)
        self.assertIsNot(ok({"line": "all good"}, task="T-004", stage="Review"), True)
        self.assertIsNot(ok({"line": "T-004 Review " + "x" * 120}, task="T-004", stage="Review"), True)

    def test_task_note_status_allows_only_listed_keys(self):
        ok = local_llm.CHECKS["task_note_status"]
        self.assertIs(ok({"stage": "Review", "progress": "2 of 3 reviewers done"}), True)
        self.assertIsNot(ok({"stage": "Review", "status": "done"}), True)


class NeverBreaks(Base):
    def test_a_broken_event_layer_does_not_break_the_chore(self):
        with mock.patch.object(events, "start", side_effect=RuntimeError("x")):
            self.assertEqual(self.chore(schema=SCHEMA, validate=is_label)[1], "local")

    def test_an_unwritable_decision_log_does_not_break_the_chore(self):
        with mock.patch.object(local_llm, "_append_decision", side_effect=OSError("disk")):
            self.assertEqual(self.chore(schema=SCHEMA, validate=is_label)[1], "local")


if __name__ == "__main__":
    unittest.main()
