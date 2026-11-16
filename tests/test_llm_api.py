"""Slice 3b: GET /api/llm and the two panel writes, through the real UI server (token, Origin, activity log)."""
import json, os, shutil, sys, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
import test_ui_write as tw  # noqa: E402
from forgelib import local_llm, local_llm_versions as ver, uillm  # noqa: E402

CHORE = "error_label"
SECRET_INPUT = "DECISIONTEXT-do-not-show"


class Api(tw.Base):
    @classmethod
    def setUpClass(cls):
        cls._env = mock.patch.dict(os.environ, {})   # the UI Fixture sets FORGE_SKILLS_STORE and friends: give them back, test_skills reads the default
        cls._env.start()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._env.stop()

    def setUp(self):
        super().setUp()
        self.f.cfg.pop("local_llm", None)
        shutil.rmtree(os.path.join(self.f.state, "local_llm"), ignore_errors=True)   # the server and its state folder are shared by the class

    def decisions(self, n, version="v1", ok=True):
        for i in range(n):
            local_llm._append_decision({"ts": "t", "chore": CHORE, "prompt_version": version, "input": f"{SECRET_INPUT} {i}", "output": '{"class": "auth"}',
                                        "check": {"result": "pass" if ok else "fail", "rule": "ok"}, "route_used": "local", "seconds": 0.1, "truth": None})

    def promote_v2(self):
        n = ver.create(CHORE, 1, system="Better prompt.", examples=None, schema=None, source="fast")
        ver.promote(CHORE, n, seq=local_llm.counter(), scores={"passed": 12, "total": 12})
        return n

    def active(self):
        return ver.active(CHORE)["version"]

    def llm_activity(self, start=0):
        return [r for r in self.activity()[start:] if r["action"].startswith("llm.") or r["action"] == "write"]


class Read(Api):
    def test_status_is_json_and_shows_the_route_off_without_a_local_llm_section(self):
        code, out = self.req("GET", "/api/llm", token=None, origin=None)
        self.assertEqual(code, 200)
        self.assertEqual(out["route"]["state"], "off")
        self.assertEqual(set(out["chores"]), {"error_label", "quota_reset", "status_line", "lessons_draft"})
        for key in ("decisions", "since_fast", "next_fast_at", "next_deep_at", "pending", "reviews", "shadows", "proposals"):
            self.assertIn(key, out)

    def test_status_carries_counts_versions_and_rates_but_no_decision_text(self):
        self.f.cfg["local_llm"] = {"enabled": True, "url": "http://127.0.0.1:9", "model": "lfm3"}
        self.decisions(30)
        self.decisions(10, ok=False)
        self.promote_v2()
        code, out = self.req("GET", "/api/llm", token=None, origin=None)
        self.assertEqual(code, 200)
        self.assertEqual(out["route"]["state"], "fallback")
        self.assertEqual((out["decisions"], out["next_fast_at"]), (40, 50))
        c = out["chores"][CHORE]
        self.assertEqual((c["active"], c["previous"], [v["version"] for v in c["versions"]]), (2, 1, [1, 2]))
        self.assertAlmostEqual(c["versions"][0]["pass_rate"], 0.75)
        self.assertNotIn(SECRET_INPUT, json.dumps(out))

    def test_viewing_changes_nothing_and_writes_no_activity(self):
        self.decisions(3)
        before, n = self.active(), len(self.activity())
        for _ in range(3):
            self.req("GET", "/api/llm", token=None, origin=None)
        self.assertEqual((self.active(), len(self.activity())), (before, n))

    def test_a_post_to_the_read_route_is_still_refused(self):
        self.assertEqual(self.req("POST", "/api/llm", {})[0], 405)


class Rollback(Api):
    def test_without_the_token_or_the_origin_nothing_moves(self):
        self.decisions(5)
        self.promote_v2()
        n = len(self.activity())
        for kw in ({"token": None}, {"token": "wrong"}, {"origin": None}, {"origin": "http://evil.example"}, {"host": "evil.example:80"}):
            self.assertEqual(self.req("POST", "/api/llm/rollback", {"chore": CHORE}, **kw)[0], 403, kw)
        self.assertEqual(self.active(), 2)
        rows = self.activity()[n:]
        self.assertEqual({r["action"] for r in rows}, {"write"})
        self.assertTrue(all(r["target"] == "llm.rollback" and r["outcome"].startswith("refused") for r in rows))

    def test_one_click_rolls_back_and_logs_it_in_the_activity_log_and_the_review_log(self):
        self.decisions(5)
        self.promote_v2()
        n = len(self.activity())
        code, out = self.req("POST", "/api/llm/rollback", {"chore": CHORE})   # no `confirmed` needed: one click
        self.assertEqual((code, out), (200, {"ok": True, "chore": CHORE, "from": 2, "to": 1}))
        self.assertEqual(self.active(), 1)
        self.assertEqual(local_llm.load_prompt(CHORE)["version"], 1)
        rows = self.activity()[n:]
        self.assertEqual([(r["action"], r["target"], r["outcome"]) for r in rows], [("llm.rollback", f"{CHORE} v2 to v1", "ok")])
        log = [json.loads(l) for l in open(os.path.join(self.f.state, "local_llm", "reviews.jsonl"))]
        self.assertEqual((log[-1]["kind"], log[-1]["by"]), ("rollback", "ui"))

    def test_a_named_version_works_and_a_bad_one_is_a_400(self):
        self.promote_v2()
        n3 = ver.create(CHORE, 2, system="Third.", examples=None, schema=None, source="fast")
        ver.promote(CHORE, n3, seq=1, scores={})
        self.assertEqual(self.req("POST", "/api/llm/rollback", {"chore": CHORE, "to": "v1"})[1]["to"], 1)
        for bad in ("two", -1, 1.5, True, "v", "../x"):
            self.assertEqual(self.req("POST", "/api/llm/rollback", {"chore": CHORE, "to": bad})[0], 400, bad)

    def test_nothing_to_roll_back_to_is_a_409_and_an_unknown_chore_a_400(self):
        code, out = self.req("POST", "/api/llm/rollback", {"chore": CHORE})
        self.assertEqual(code, 409)
        self.assertEqual(self.req("POST", "/api/llm/rollback", {"chore": "gate_decision"})[0], 400)
        self.assertEqual(self.req("POST", "/api/llm/rollback", {"chore": "../../etc"})[0], 400)
        self.assertEqual(self.req("POST", "/api/llm/rollback", {})[0], 400)
        self.assertEqual(self.active(), 1)

    def test_the_activity_line_holds_names_and_numbers_only(self):
        self.decisions(5)
        self.promote_v2()
        self.req("POST", "/api/llm/rollback", {"chore": CHORE})
        self.assertNotIn(SECRET_INPUT, json.dumps(self.activity()))


class Deep(Api):
    def test_the_button_starts_a_detached_deep_review_and_logs_it(self):
        seen = {}

        class P:
            def __init__(self, argv, **kw):
                seen.update(argv=argv, kw=kw)
        n = len(self.activity())
        with mock.patch.object(uillm.subprocess, "Popen", P):
            code, out = self.req("POST", "/api/llm/deep", {})
        self.assertEqual((code, out["started"]), (202, True))
        self.assertEqual(seen["argv"][1:], ["review", "--deep"])
        self.assertTrue(seen["argv"][0].endswith("/bin/llm-loop"))
        self.assertIs(seen["kw"]["start_new_session"], True)
        self.assertEqual([(r["action"], r["outcome"]) for r in self.activity()[n:]], [("llm.deep", "started")])

    def test_it_needs_the_token_like_every_write(self):
        with mock.patch.object(uillm.subprocess, "Popen") as p:
            self.assertEqual(self.req("POST", "/api/llm/deep", {}, token="wrong")[0], 403)
            self.assertEqual(self.req("POST", "/api/llm/deep", {}, origin="http://evil.example")[0], 403)
        p.assert_not_called()

    def test_a_missing_launcher_is_an_error_not_a_crash(self):
        with mock.patch.object(uillm.subprocess, "Popen", side_effect=OSError("gone")):
            self.assertEqual(self.req("POST", "/api/llm/deep", {})[0], 500)


if __name__ == "__main__":
    unittest.main()
