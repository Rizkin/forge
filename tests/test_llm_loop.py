"""Slice 3b: the improvement loop, against a fake Ollama (answers decided by markers in the prompt) and a fake `claude` (canned reviews)."""
import hashlib, json, os, stat, subprocess, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(ROOT, "bin"))
sys.path.insert(0, HERE)
from forgelib import common, local_llm, local_llm_evals as ev, local_llm_loop as loop, local_llm_versions as ver  # noqa: E402
from test_local_llm import Base, free_port  # noqa: E402

TMP = tempfile.mkdtemp(prefix="forge-llm-loop-test-")
CHORE = "error_label"
GOOD, BAD = '{"class": "auth"}', '{"class": "balance"}'
# which of the ten test cases (tail 0 .. tail 9) a prompt variant gets wrong; the active v1 has no marker and gets 8 and 9 wrong
WRONG = {"[GOOD]": set(), "[EQUAL]": {8, 9}, "[LOWER]": {0, 1, 2, 3, 4, 8, 9}, "[REGRESS]": {0}, "": {8, 9}}


class ScriptedOllama:
    """/api/chat answers by the marker in the system prompt: a test-set case (`tail N`) is right unless N is in the variant's wrong set;
    any other input (a replayed decision) is answered well unless the prompt carries [SHADOWBAD], which answers with garbage."""

    def __init__(self):
        self.requests = []
        self.up = True
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                data = json.dumps({"models": [{"name": "lfm3:latest"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                if not outer.up:
                    self.send_response(500)
                    self.end_headers()
                    return
                system = next((m["content"] for m in body["messages"] if m["role"] == "system"), "")
                text = body["messages"][-1]["content"]
                marker = next((k for k in WRONG if k and k in system), "")
                if text.startswith("Error tail:\ntail "):
                    content = BAD if int(text.rsplit(" ", 1)[1]) in WRONG[marker] else GOOD
                else:
                    content = "garbage" if "[SHADOWBAD]" in system else GOOD
                data = json.dumps({"model": "lfm3", "message": {"role": "assistant", "content": content}, "done": True,
                                   "prompt_eval_count": 5, "eval_count": 3}).encode()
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


CLAUDE = """#!/bin/bash
PATH=/usr/bin:/bin
model=""
while [ $# -gt 0 ]; do [ "$1" = "--model" ] && model="$2"; shift; done
cat > "$FAKE_CLAUDE_DIR/stdin-$model.txt"
echo "$model" >> "$FAKE_CLAUDE_DIR/calls.log"
if [ -f "$FAKE_CLAUDE_DIR/fail-$model" ]; then echo "usage limit reached" >&2; exit 1; fi
cat "$FAKE_CLAUDE_DIR/reply-$model.json"
"""


class LoopCase(Base):
    def setUp(self):
        super().setUp()
        self.ollama = ScriptedOllama()
        self.addCleanup(self.ollama.close)
        self.cdir = tempfile.mkdtemp(dir=TMP)
        with open(os.path.join(self.bin, "claude"), "w") as f:
            f.write(CLAUDE)
        os.chmod(os.path.join(self.bin, "claude"), 0o755)
        self.evals = tempfile.mkdtemp(dir=TMP)
        with open(os.path.join(self.evals, CHORE + ".jsonl"), "w") as f:
            for i in range(10):
                f.write(json.dumps({"input": f"Error tail:\ntail {i}", "expect": "auth", "match": "enum"}) + "\n")
        p = mock.patch.object(ev, "FORGE_EVALS", self.evals)
        p.start()
        self.addCleanup(p.stop)
        self.clock = [10_000.0]
        self.loop = loop.Loop(cfg=self.cfg(url=f"http://127.0.0.1:{self.ollama.port}", timeout_s=5), now=lambda: self.clock[0])

    def env(self, *a, **k):
        e = super().env()
        e["FAKE_CLAUDE_DIR"] = self.cdir
        return e

    def reply(self, model, obj=None, raw=None):
        with open(os.path.join(self.cdir, f"reply-{model}.json"), "w") as f:
            f.write(json.dumps({"type": "result", "result": raw if raw is not None else json.dumps(obj)}))

    def claude_fails(self, model, on=True):
        p = os.path.join(self.cdir, f"fail-{model}")
        if on:
            open(p, "w").close()
        elif os.path.exists(p):
            os.remove(p)

    def calls(self):
        p = os.path.join(self.cdir, "calls.log")
        return open(p).read().split() if os.path.exists(p) else []

    def sent(self, model):
        return open(os.path.join(self.cdir, f"stdin-{model}.txt")).read()

    def log(self, n=1, chore=CHORE, version="v1", ok=True, text="live input", truth=None):
        for i in range(n):
            local_llm._append_decision({"ts": "t", "chore": chore, "prompt_version": version, "input": f"{text} {i}", "output": GOOD,
                                        "check": {"result": "pass" if ok else "fail", "rule": "ok"}, "route_used": "local", "seconds": 0.1, "truth": truth})

    def fast_reply(self, marker="[GOOD]", **extra):
        body = {"scores": [{"seq": 1, "score": 4}], "fixes": ["be exact"], "chores": {CHORE: {"patch": {"append": marker + " answer with the label only"}}}}
        body.update(extra)
        self.reply("haiku", body)

    def active(self):
        return ver.active(CHORE)["version"]


class FastReview(LoopCase):
    def test_a_patch_that_scores_higher_with_no_regression_is_promoted(self):
        self.log(25)
        self.fast_reply("[GOOD]")
        rec = self.loop.review_fast()
        self.assertEqual(rec["chores"][CHORE]["outcome"], "promoted")
        self.assertEqual((rec["chores"][CHORE]["cand"], rec["chores"][CHORE]["active"]), ("10/10", "8/10"))
        self.assertEqual(self.active(), 2)
        self.assertEqual(local_llm.load_prompt(CHORE)["version"], 2)  # the chores now use it
        self.assertEqual(ver.read(CHORE, 1)["status"], "previous")

    def test_equal_score_with_no_regression_is_promoted(self):
        self.log(25)
        self.fast_reply("[EQUAL]")
        self.assertEqual(self.loop.review_fast()["chores"][CHORE]["outcome"], "promoted")

    def test_a_lower_score_is_discarded_with_the_reason(self):
        self.log(25)
        self.fast_reply("[LOWER]")
        out = self.loop.review_fast()["chores"][CHORE]
        self.assertEqual(out["outcome"], "discarded")
        self.assertIn("score 3 < 8", out["reason"])
        self.assertEqual(self.active(), 1)
        self.assertEqual(ver.read(CHORE, 2)["status"], "discarded")

    def test_one_regressed_case_discards_a_candidate_with_a_higher_score(self):
        self.log(25)
        self.fast_reply("[REGRESS]")   # 9 of 10 against 8 of 10, but it now fails tail 0
        out = self.loop.review_fast()["chores"][CHORE]
        self.assertEqual(out["outcome"], "discarded")
        self.assertIn("regressed", out["reason"])
        self.assertEqual(self.active(), 1)

    def test_the_review_record_is_kept_and_shown_in_status(self):
        self.log(25)
        self.fast_reply("[GOOD]")
        self.loop.review_fast()
        rows = [json.loads(l) for l in open(loop.reviews_path())]
        self.assertEqual((rows[0]["kind"], rows[0]["status"], rows[0]["model"], rows[0]["range"]), ("fast", "done", "haiku", [1, 25]))
        self.assertEqual(rows[0]["mean_score"], 4)
        self.assertEqual(self.loop.status(probe=False)["reviews"][0]["chores"][CHORE]["outcome"], "promoted")
        self.assertEqual(stat.S_IMODE(os.stat(loop.reviews_path()).st_mode), 0o600)

    def test_haiku_gets_only_the_last_25_decisions_and_the_active_prompt(self):
        self.log(40, text="DECISIONMARK")
        self.fast_reply("[GOOD]")
        self.loop.review_fast()
        sent = self.sent("haiku")
        self.assertIn("#40 ", sent)
        self.assertIn("#16 ", sent)
        self.assertNotIn("#15 ", sent)
        self.assertIn("You label the tail of a failed command-line tool run", sent)
        self.assertEqual(self.calls(), ["haiku"])

    def test_a_patch_over_ten_lines_or_with_a_missing_old_text_makes_no_candidate(self):
        self.log(25)
        self.reply("haiku", {"chores": {CHORE: {"patch": {"append": "\n".join(f"line {i}" for i in range(11))}}}})
        out = self.loop.review_fast()["chores"][CHORE]
        self.assertEqual(out["outcome"], "none")
        self.assertIn("limit is 10", out["reason"])
        self.reply("haiku", {"chores": {CHORE: {"patch": {"replace": [{"old": "text that is not there", "new": "x"}]}}}})
        self.assertIn("exactly once", self.loop.review_fast()["chores"][CHORE]["reason"])
        self.assertEqual(ver.numbers(CHORE), [])  # nothing was even created

    def test_examples_are_added_only_when_the_chores_own_check_accepts_the_answer(self):
        self.log(25)
        self.reply("haiku", {"chores": {CHORE: {"examples": [{"input": "Error tail:\nnew one", "output": GOOD},
                                                             {"input": "Error tail:\nbad one", "output": '{"class": "banana"}'},
                                                             {"input": "Error tail:\nthird", "output": BAD}, {"input": "x", "output": GOOD}]}}})
        self.loop.review_fast()
        n = ver.numbers(CHORE)[-1]
        self.assertEqual([e["input"] for e in ver.read(CHORE, n)["examples"]][-2:], ["Error tail:\nnew one", "Error tail:\nthird"])  # two at most, valid only
        self.assertLessEqual(len(ver.read(CHORE, n)["examples"]), 6)

    def test_unknown_chores_and_non_json_replies_change_nothing(self):
        self.log(25)
        self.reply("haiku", {"chores": {"nuke_everything": {"patch": {"append": "[GOOD] x"}}}})
        self.assertEqual(self.loop.review_fast()["chores"], {})
        self.reply("haiku", raw="I think the model is fine.")
        self.assertEqual(self.loop.review_fast()["status"], "invalid")
        self.assertIsNone(self.loop.pending("fast"))   # an answer that is not JSON is not a quota problem
        self.assertEqual(self.active(), 1)

    def test_the_local_model_down_during_evaluation_promotes_nothing(self):
        self.log(25)
        self.fast_reply("[GOOD]")
        self.ollama.up = False
        out = self.loop.review_fast()["chores"][CHORE]
        self.assertEqual((out["outcome"], self.active()), ("error", 1))

    def test_a_chore_with_no_test_cases_cannot_be_promoted(self):
        os.remove(os.path.join(self.evals, CHORE + ".jsonl"))
        self.log(25)
        self.fast_reply("[GOOD]")
        self.assertEqual(self.loop.review_fast()["chores"][CHORE]["reason"], "no test cases")


class Pool(LoopCase):
    def test_haiku_cannot_add_to_the_pool_or_set_truth(self):
        self.log(25)
        self.fast_reply("[GOOD]", verdicts=[{"seq": 1, "expect": "auth"}], pool=[{"input": "x", "expect": "auth"}], truth={"1": "auth"})
        self.reply("haiku", {"scores": [{"seq": 1, "score": 5}], "verdicts": [{"seq": 1, "expect": "auth"}], "chores": {CHORE: {
            "patch": {"append": "[GOOD] x"}, "truth": "auth", "pool": [{"input": "y", "expect": "auth", "match": "enum"}]}}})
        self.loop.review_fast()
        self.assertEqual(ev.load_pool(CHORE), [])
        self.assertIsNone(local_llm.read_decisions()[0]["truth"])

    def test_opus_verdicts_become_truth_and_pool_cases(self):
        self.log(30, text="Error tail:\nlive")
        self.reply("opus", {"root_cause": "x", "chores": {}, "recommendations": [],
                            "verdicts": [{"seq": 3, "expect": "rate_limit"}, {"seq": 4, "expect": "banana"}, {"seq": 999, "expect": "auth"},
                                         {"seq": 5, "expect": "unknown"}]})
        rec = self.loop.review_deep()
        self.assertEqual(rec["verdicts"], 2)
        pool = ev.load_pool(CHORE)
        self.assertEqual([(c["expect"], c["match"], c["source"]) for c in pool], [("rate_limit", "enum", "opus"), ("unknown", "enum", "opus")])
        rows = {r["seq"]: r for r in local_llm.read_decisions()}
        self.assertEqual(rows[3]["truth"]["source"], "opus")
        self.assertIsNone(rows[4]["truth"])
        self.assertIn(ev.case_id(CHORE, rows[3]["input"]), [c["id"] for c in ev.cases(CHORE)])

    def test_code_truth_for_a_status_line_goes_into_the_pool(self):
        self.log(1, chore="status_line", text="Task: T-9\nStage: Build\nFix round: 0\nState: running\n#")
        self.log(1, chore="status_line", text="free text with no fields")
        self.assertEqual(self.loop.truth_pass(), 1)
        rows = local_llm.read_decisions()
        self.assertEqual(rows[0]["truth"], {"source": "code", "match": "rule", "expect": {"task": "T-9", "stage": "Build"}})
        self.assertIsNone(rows[1]["truth"])
        self.assertEqual(self.loop.truth_pass(), 0)  # idempotent


class Retry(LoopCase):
    def test_one_timed_out_call_is_tried_again_but_a_dead_server_still_gives_up(self):
        rec = ver.read_or_seed(CHORE, 1)
        calls = []

        def flaky(s, text, schema, validate, stored):
            calls.append(1)
            return local_llm._Local(reached=len(calls) > 1, raw=GOOD)
        with mock.patch.object(local_llm, "_ask_local", flaky):
            self.assertEqual(self.loop.ask(rec, "Error tail:\ntail 0"), GOOD)
        self.assertEqual(len(calls), 2)
        self.ollama.up = False
        self.assertIsNone(self.loop.ask(rec, "Error tail:\ntail 0"))


class LoggedInputs(LoopCase):
    """The decision log redacts and collapses whitespace: everything the loop reads back must work on that one-line form."""

    def test_task_and_stage_are_read_back_from_a_logged_status_line_input(self):
        self.ollama_cfg = self.loop.cfg
        local_llm.chore("status_line", "Task: T-9\nStage: Build\nFix round: 2\nState: running", cfg=self.loop.cfg, haiku=False,
                        schema=local_llm.load_prompt("status_line")["schema"], validate=lambda v: True)
        row = local_llm.read_decisions()[-1]
        self.assertNotIn("\n", row["input"])
        self.assertEqual(ev.derive_ctx("status_line", row["input"]), {"task": "T-9", "stage": "Build"})
        self.assertEqual(self.loop.truth_pass(), 1)
        self.assertEqual(local_llm.read_decisions()[-1]["truth"]["expect"], {"task": "T-9", "stage": "Build"})

    def test_a_stage_with_a_space_and_the_original_multiline_form_both_parse(self):
        self.assertEqual(ev.derive_ctx("status_line", "Task: T-9 Stage: Code Review Fix round: 1 State: running"), {"task": "T-9", "stage": "Code Review"})
        self.assertEqual(ev.derive_ctx("status_line", "Task: T-9\nStage: Build\nFix round: 0\nState: running"), {"task": "T-9", "stage": "Build"})
        self.assertEqual(ev.derive_ctx("status_line", "no fields here"), {})

    def test_a_replayed_logged_input_passes_the_chores_check_for_a_good_answer(self):
        self.assertTrue(ev.check_ok("status_line", "Task: T-9 Stage: Build Fix round: 2 State: running", '{"line": "T-9 Build, fix round 2"}'))
        self.assertFalse(ev.check_ok("status_line", "Task: T-9 Stage: Build Fix round: 2 State: running", '{"line": "T-9 only"}'))


class DeepReview(LoopCase):
    def deep_reply(self, marker="[GOOD]", **extra):
        body = {"root_cause": "labels drift", "chores": {CHORE: {"system": ver.read_or_seed(CHORE, 1)["system"] + " " + marker}},
                "verdicts": [], "recommendations": ["Move the label check into bin/build.", "Add a fifth class."]}
        body.update(extra)
        self.reply("opus", body)

    def test_a_deep_candidate_that_passes_the_test_set_goes_to_shadow_not_live(self):
        self.log(60)
        self.deep_reply("[GOOD]")
        out = self.loop.review_deep()["chores"][CHORE]
        self.assertEqual(out["outcome"], "shadow")
        self.assertEqual(self.active(), 1)
        self.assertEqual(ver.read(CHORE, 2)["status"], "shadow")
        self.assertEqual(self.loop.shadows()[CHORE]["seen"], 0)

    def test_a_deep_candidate_that_fails_the_test_set_never_runs_in_shadow(self):
        self.log(60)
        self.deep_reply("[REGRESS]")
        self.assertEqual(self.loop.review_deep()["chores"][CHORE]["outcome"], "discarded")
        self.assertEqual(self.loop.shadows(), {})

    def test_shadow_promotes_when_the_candidate_passes_at_least_as_often(self):
        self.log(10)
        self.deep_reply("[GOOD]")
        self.loop.review_deep()
        self.log(50, text="after the candidate")      # the live version passes all of these; so does the candidate
        self.assertEqual(self.loop.advance_shadows(), [CHORE])
        self.assertEqual(self.active(), 2)
        self.assertEqual(self.loop.shadows(), {})
        self.assertEqual(self.loop.reviews()[-1]["chores"][CHORE]["outcome"], "promoted")
        self.assertEqual(self.ollama.requests[-1]["messages"][-1]["content"], "after the candidate 49")

    def test_shadow_discards_when_the_candidate_passes_less_often(self):
        self.log(10)
        self.deep_reply("[GOOD] [SHADOWBAD]")
        self.loop.review_deep()
        self.log(50, text="after the candidate")
        self.assertEqual(self.loop.advance_shadows(), [CHORE])
        self.assertEqual((self.active(), ver.read(CHORE, 2)["status"]), (1, "discarded"))
        self.assertIn("0/50", self.loop.reviews()[-1]["chores"][CHORE]["reason"])

    def test_shadow_waits_for_fifty_decisions_and_counts_only_the_ones_it_has_seen(self):
        self.log(10)
        self.deep_reply("[GOOD]")
        self.loop.review_deep()
        self.log(20, text="later")
        self.assertEqual(self.loop.advance_shadows(), [])
        self.assertEqual(self.loop.shadows()[CHORE]["seen"], 20)
        n_calls = len(self.ollama.requests)
        self.assertEqual(self.loop.advance_shadows(), [])
        self.assertEqual(len(self.ollama.requests), n_calls)   # nothing is replayed twice
        self.log(30, text="later still")
        self.assertEqual(self.loop.advance_shadows(), [CHORE])

    def test_a_shadow_run_survives_the_local_model_being_down(self):
        self.log(10)
        self.deep_reply("[GOOD]")
        self.loop.review_deep()
        self.log(50, text="x")
        self.ollama.up = False
        self.assertEqual(self.loop.advance_shadows(), [])
        self.ollama.up = True
        self.assertEqual(self.loop.advance_shadows(), [CHORE])

    def test_while_a_shadow_runs_fast_reviews_leave_that_chore_alone(self):
        self.log(40)
        self.deep_reply("[GOOD]")
        self.loop.review_deep()
        self.fast_reply("[GOOD]")
        self.assertEqual(self.loop.review_fast()["chores"][CHORE]["outcome"], "held")
        self.assertEqual(ver.numbers(CHORE), [1, 2])

    def test_harness_recommendations_go_to_a_proposal_file_only(self):
        self.log(10)
        self.deep_reply("[GOOD]")
        rec = self.loop.review_deep()
        path = os.path.join(local_llm._state_root(), "proposals", rec["proposal"])
        text = open(path).read()
        self.assertTrue(rec["proposal"].startswith("local-llm-") and rec["proposal"].endswith(".md"))
        self.assertIn("Move the label check into bin/build.", text)
        self.assertIn("labels drift", text)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual([p["name"] for p in self.loop.status(probe=False)["proposals"]], [rec["proposal"]])

    def test_a_redesigned_schema_that_drops_a_key_is_ignored_and_the_old_one_kept(self):
        self.log(10)
        self.deep_reply("[GOOD]")
        body = json.loads(json.loads(open(os.path.join(self.cdir, "reply-opus.json")).read())["result"])
        body["chores"][CHORE]["schema"] = {"type": "object", "properties": {"label": {"type": "string"}}, "required": ["label"]}
        self.reply("opus", body)
        self.loop.review_deep()
        self.assertEqual(ver.read(CHORE, 2)["schema"], ver.read_or_seed(CHORE, 1)["schema"])


class AutoRollback(LoopCase):
    def promote_v2(self):
        self.log(50, version="v1", ok=True)
        self.fast_reply("[GOOD]")
        self.loop.review_fast()
        self.assertEqual(self.active(), 2)

    def test_a_promoted_version_more_than_ten_points_worse_is_rolled_back(self):
        self.promote_v2()
        self.log(40, version="v2", ok=True)
        self.log(10, version="v2", ok=False)   # 80% against the predecessor's 100%
        self.assertEqual(self.loop.check_rollback(), [CHORE])
        self.assertEqual((self.active(), ver.read(CHORE, 2)["status"]), (1, "rolled_back"))
        last = self.loop.reviews()[-1]
        self.assertEqual((last["kind"], last["by"]), ("rollback", "auto"))
        self.assertIn("80%", last["chores"][CHORE]["reason"])
        self.assertEqual(self.loop.check_rollback(), [])   # and only once

    def test_exactly_ten_points_down_is_kept(self):
        self.promote_v2()
        self.log(45, version="v2", ok=True)
        self.log(5, version="v2", ok=False)    # 90% against 100%: not more than 10 points
        self.assertEqual(self.loop.check_rollback(), [])
        self.assertEqual(self.active(), 2)
        self.assertTrue(ver.active(CHORE)["rb_checked"])

    def test_it_waits_for_fifty_decisions_of_the_new_version(self):
        self.promote_v2()
        self.log(49, version="v2", ok=False)
        self.assertEqual(self.loop.check_rollback(), [])
        self.assertFalse(ver.active(CHORE)["rb_checked"])

    def test_only_the_first_fifty_count(self):
        self.promote_v2()
        self.log(50, version="v2", ok=True)
        self.log(30, version="v2", ok=False)
        self.assertEqual(self.loop.check_rollback(), [])

    def test_a_hand_rollback_is_logged_and_cancels_a_shadow(self):
        self.promote_v2()
        self.log(10)
        body = {"root_cause": "x", "chores": {CHORE: {"system": ver.read(CHORE, 2)["system"] + " [GOOD] more"}}, "recommendations": []}
        self.reply("opus", body)
        self.loop.review_deep()
        self.assertIn(CHORE, self.loop.shadows())
        self.assertEqual(self.loop.rollback(CHORE, by="ui"), (2, 1))
        self.assertEqual(self.loop.shadows(), {})
        self.assertEqual(self.active(), 1)
        self.assertEqual([r["kind"] for r in self.loop.reviews()[-2:]], ["shadow", "rollback"])
        with self.assertRaises(ValueError):
            self.loop.rollback("no_such_chore")


class Deferral(LoopCase):
    def test_a_failing_claude_defers_and_the_chores_keep_their_active_version(self):
        self.log(25)
        self.fast_reply("[GOOD]")
        self.claude_fails("haiku")
        rec = self.loop.review_fast()
        self.assertEqual((rec["status"], rec["retry_in_s"], rec["tries"]), ("deferred", 900, 1))
        self.assertEqual(self.active(), 1)
        value, route = self.chore(schema=local_llm.load_prompt(CHORE)["schema"], validate=local_llm.CHECKS[CHORE], cfg=self.loop.cfg)
        self.assertEqual(route, "local")

    def test_retry_after_900_then_3600_and_at_most_one_pending_per_kind(self):
        self.log(25)
        self.fast_reply("[GOOD]")
        self.claude_fails("haiku")
        self.loop.tick()
        self.assertEqual(self.calls(), ["haiku"])
        self.loop.tick()   # not due yet
        self.clock[0] += 899
        self.loop.tick()
        self.assertEqual(self.calls(), ["haiku"])
        self.clock[0] += 2
        self.loop.tick()   # the first retry fails too: the next one waits 3600
        self.assertEqual((self.calls(), self.loop.pending("fast")["tries"]), (["haiku", "haiku"], 2))
        self.assertAlmostEqual(self.loop.pending("fast")["next_at"] - self.clock[0], 3600)
        self.clock[0] += 3600
        self.claude_fails("haiku", False)
        self.loop.tick()
        self.assertEqual(self.calls(), ["haiku"] * 3)
        self.assertIsNone(self.loop.pending("fast"))
        self.assertEqual(self.active(), 2)
        self.assertEqual([r["status"] for r in self.loop.reviews() if r["kind"] == "fast"], ["deferred", "deferred", "done"])
        self.assertEqual(len([f for f in os.listdir(loop.state_dir()) if f.startswith("pending-")]), 0)

    def test_a_missing_claude_defers_too(self):
        self.log(25)
        self.have_claude = False
        self.assertEqual(self.loop.review_fast()["status"], "deferred")

    def test_deep_defers_on_its_own_pending_slot(self):
        self.log(25)
        self.claude_fails("opus")
        self.assertEqual(self.loop.review_deep()["status"], "deferred")
        self.assertIsNotNone(self.loop.pending("deep"))
        self.assertIsNone(self.loop.pending("fast"))


class Triggers(LoopCase):
    def test_fast_is_due_each_time_the_counter_crosses_a_multiple_of_25(self):
        self.log(24)
        self.assertIsNone(self.loop.due("fast"))
        self.log(1)
        self.assertEqual(self.loop.due("fast"), "counter")
        self.fast_reply("[GOOD]")
        self.loop.tick()
        self.assertEqual(self.loop.cursor()["fast_at"], 25)
        self.assertIsNone(self.loop.due("fast"))
        self.log(24)
        self.assertIsNone(self.loop.due("fast"))
        self.log(1)
        self.assertEqual(self.loop.due("fast"), "counter")

    def test_the_counter_survives_log_rotation(self):
        with mock.patch.object(local_llm, "DECISIONS_MAX", 10):
            self.log(26)
        self.assertEqual(len(local_llm.read_decisions()), 10)
        self.assertEqual(self.loop.due("fast"), "counter")

    def test_deep_is_due_every_1000_decisions(self):
        with mock.patch.object(local_llm, "counter", return_value=999):
            self.assertIsNone(self.loop.due("deep"))
        with mock.patch.object(local_llm, "counter", return_value=1000):
            self.assertEqual(self.loop.due("deep"), "counter")
            self.loop.set_cursor(deep_at=1000)
            self.assertIsNone(self.loop.due("deep"))

    def test_early_deep_needs_more_than_20_percent_failures_over_the_last_100(self):
        self.log(80, ok=True)
        self.log(20, ok=False)         # exactly 20%: not enough
        self.assertIsNone(self.loop.due("deep"))
        self.log(1, ok=False)          # the last 100 now hold 21 failures
        self.assertEqual(self.loop.due("deep"), "early")

    def test_early_deep_needs_a_full_window_and_waits_100_decisions_after_the_last_deep(self):
        self.log(50, ok=False)
        self.assertIsNone(self.loop.due("deep"))   # only 50 decisions: not a rate yet
        self.log(60, ok=False)
        self.assertEqual(self.loop.due("deep"), "early")
        self.loop.set_cursor(deep_at=local_llm.counter())
        self.assertIsNone(self.loop.due("deep"))
        self.log(99, ok=False)
        self.assertIsNone(self.loop.due("deep"))
        self.log(1, ok=False)
        self.assertEqual(self.loop.due("deep"), "early")

    def test_tick_starts_a_due_deep_review_through_opus(self):
        self.log(100, ok=False)
        self.reply("opus", {"root_cause": "x", "chores": {}, "recommendations": []})
        self.fast_reply("[GOOD]")
        did = self.loop.tick()
        self.assertEqual([(r["kind"], r["trigger"]) for r in did["ran"]], [("deep", "early"), ("fast", "counter")])
        self.assertEqual(self.calls(), ["opus", "haiku"])

    def test_a_second_pass_while_one_works_does_nothing(self):
        self.log(25)
        with self.loop.lock() as got:
            self.assertTrue(got)
            self.assertEqual(loop.Loop(cfg=self.loop.cfg).tick(), {"skipped": "another loop pass is running"})
        self.assertEqual(self.calls(), [])

    def test_with_the_route_off_nothing_runs(self):
        self.log(25)
        off = loop.Loop(cfg={"local_llm": {"enabled": False}})
        self.assertEqual(off.tick(), {"skipped": "the local route is off"})
        self.assertEqual(self.calls(), [])


class Status(LoopCase):
    def test_status_reports_counters_versions_and_pass_rates(self):
        self.log(30, ok=True)
        self.log(10, ok=False)
        s = self.loop.status()
        self.assertEqual((s["route"]["state"], s["decisions"], s["since_fast"], s["next_fast_at"], s["next_deep_at"]), ("on", 40, 40, 50, 1000))
        c = s["chores"][CHORE]
        self.assertEqual((c["active"], c["decisions"], c["cases"]), (1, 40, 10))
        self.assertEqual(c["versions"][0]["decisions"], 40)
        self.assertAlmostEqual(c["versions"][0]["pass_rate"], 0.75)

    def test_the_route_pill_says_fallback_when_the_server_is_gone(self):
        gone = loop.Loop(cfg=self.cfg(url=f"http://127.0.0.1:{free_port()}"))
        self.assertEqual(gone.route_state()["state"], "fallback")
        self.assertEqual(loop.Loop(cfg={}).route_state()["state"], "off")


class Safety(LoopCase):
    def forge_digest(self):
        h = hashlib.sha256()
        for dp, dn, fn in os.walk(ROOT):
            dn[:] = sorted(d for d in dn if d not in (".git", "node_modules", "__pycache__"))
            for f in sorted(fn):
                p = os.path.join(dp, f)
                try:
                    h.update(p.encode() + open(p, "rb").read())
                except OSError:
                    pass
        return h.hexdigest()

    def test_the_loop_never_changes_a_forge_file(self):
        self.log(60)
        self.fast_reply("[GOOD]")
        self.deep = None
        before = self.forge_digest()
        self.loop.review_fast()
        self.reply("opus", {"root_cause": "x", "chores": {CHORE: {"system": ver.read(CHORE, 2)["system"] + " [GOOD] more"}}, "recommendations": ["change code"]})
        self.loop.review_deep()
        self.loop.rollback(CHORE)
        self.assertEqual(self.forge_digest(), before)

    def test_the_cli_writes_only_under_the_state_folder(self):
        self.log(25)
        self.fast_reply("[GOOD]")
        cfg = os.path.join(TMP, "cli-config.toml")
        with open(common.CFG) as f:
            import re
            text = re.sub(r"(?ms)^\[local_llm\].*?(?=^\[|\Z)", "", f.read())
        with open(cfg, "w") as f:
            f.write(text + f'\n[local_llm]\nenabled = true\nurl = "http://127.0.0.1:{self.ollama.port}"\nmodel = "lfm3"\nkeep_alive = "30m"\ntimeout_s = 5\n')
        env = dict(os.environ, FORGE_CONFIG=cfg, FORGE_STATE_DIR=self.state, PATH=self.bin + ":" + os.environ["PATH"], FAKE_CLAUDE_DIR=self.cdir,
                   HOME=tempfile.mkdtemp(dir=TMP), TMPDIR=TMP)
        before = self.forge_digest()
        home_before = set(os.listdir(env["HOME"]))
        r = subprocess.run([sys.executable, os.path.join(ROOT, "bin", "llm-loop"), "review", "--fast"], env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.forge_digest(), before)
        self.assertEqual(set(os.listdir(env["HOME"])), home_before)
        self.assertEqual(ver.active(CHORE)["version"], 2)
        out = subprocess.run([sys.executable, os.path.join(ROOT, "bin", "llm-loop"), "status", "--json"], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(json.loads(out.stdout)["chores"][CHORE]["active"], 2)

    def test_what_is_sent_to_claude_is_redacted_decision_content_and_nothing_goes_to_an_event(self):
        key = "sk-ant-api03-" + "a" * 40
        for _ in range(25):
            self.chore(prompt="Error tail:\nSECRETMARK " + key, schema=local_llm.load_prompt(CHORE)["schema"], validate=local_llm.CHECKS[CHORE])
        self.fast_reply("[GOOD]")
        self.loop.review_fast()
        sent = self.sent("haiku")
        self.assertIn("SECRETMARK", sent)        # the reviewer sees the content it needs...
        self.assertNotIn(key, sent)              # ...redacted, as it was when logged
        ev_dir = os.path.join(self.state, "events")
        for dp, _, fn in os.walk(ev_dir):
            for f in fn:
                self.assertNotIn("SECRETMARK", open(os.path.join(dp, f)).read())


if __name__ == "__main__":
    unittest.main()
