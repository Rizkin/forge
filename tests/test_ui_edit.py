"""The editors over HTTP (slice 3a): the token and Origin checks on the new endpoints, the hash guard (409), validation answers, the after-G2
pending change, proposals, Roles.md, Task fields and node prompts, the skills search, and a run whose second Review node shows in the timeline."""
import json, os, shutil, sys, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ui as tu  # noqa: E402
import test_ui_write as tuw  # noqa: E402
from forgelib import orchestration as orch, pending, render, vault  # noqa: E402

P = "proj"
ENDPOINTS = ("/api/orchestration", "/api/orchestration/decide", "/api/roles", "/api/roles/decide", "/api/prompt")


class Http(tuw.Base):
    """One server per class; every test starts from the fixture's notes again."""

    @classmethod
    def setUpClass(cls):
        patcher = mock.patch.dict(os.environ, {})  # the Fixture sets FORGE_SKILLS_STORE: give the environment back when the class is done
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        super().setUpClass()

    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"FORGE_SKILLS_STORE": self.f.store})  # restored after each test: test_skills reads the default
        env.start()
        self.addCleanup(env.stop)
        d = os.path.join(self.f.vault, "Forge", P)
        for rel in ("Orchestration.md", "Prompts"):
            p = os.path.join(d, rel)
            shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else (os.path.exists(p) and os.remove(p))
        shutil.rmtree(os.path.join(self.f.state, "proposals"), ignore_errors=True)
        with open(os.path.join(d, "Roles.md"), "w") as fh:
            fh.write(tu.ROLES_MD)
        vault._LISTING.clear()
        vault._CACHE.clear()

    def sha(self, rel):
        return vault.sha256_file(os.path.join(self.f.vault, "Forge", P, rel))

    def get(self, path):
        return self.req("GET", path, token=None, origin=None)

    def desired(self, task=None, **edit):
        d = self.get("/api/orchestration?project=proj" + (f"&task={task}" if task else ""))[1]["merged"]
        for nid, fields in edit.items():
            next(n for n in d["nodes"] if n["id"] == nid).update(fields)
        return d

    def orch_post(self, desired, level="project", task=None, sha="auto", **kw):
        if sha == "auto":
            sha = self.sha("Orchestration.md" if level == "project" else f"tasks/{task}-x.md") if level != "global" else None
        return self.req("POST", "/api/orchestration", dict({"project": P, "level": level, "task": task, "sha": sha, "desired": desired}, **kw))

    def approve(self):
        text = self.f_orch_text()
        doc = orch.parse_note(text)[1]
        vault.vault_write_guarded(self.f.cfg, f"{P}/Orchestration.md", render.set_frontmatter(text, {"approved_at": "2026-11-20T10:02Z", "approved_hash": orch.hash_field(doc)}), self.sha("Orchestration.md"))

    def f_orch_text(self):
        return open(os.path.join(self.f.vault, "Forge", P, "Orchestration.md")).read()


class Refusals(Http):
    def test_every_new_write_endpoint_needs_the_token_and_the_origin(self):
        n = len(self.activity())
        for path in ENDPOINTS:
            self.assertEqual(self.req("POST", path, {"project": P}, token=None)[0], 403, path)
            self.assertEqual(self.req("POST", path, {"project": P}, token="wrong")[0], 403, path)
            self.assertEqual(self.req("POST", path, {"project": P}, origin="http://evil.example")[0], 403, path)
            self.assertEqual(self.req("POST", path, {"project": P}, host="evil.example:80")[0], 403, path)
            self.assertEqual(self.req("PUT", path, {})[0], 405, path)
        self.assertFalse(os.path.exists(os.path.join(self.f.vault, "Forge", P, "Orchestration.md")))
        self.assertTrue(all(r["outcome"].startswith("refused") for r in self.activity()[n:]))

    def test_an_oversize_body_gets_its_413_every_time_not_a_reset_connection(self):
        for _ in range(25):
            self.assertEqual(self.req("POST", "/api/orchestration", raw=b"x" * 200_000)[0], 413)

    def test_an_unknown_project_is_a_404_and_the_new_get_routes_stay_get_only(self):
        for path in ENDPOINTS:
            self.assertEqual(self.req("POST", path, {"project": "nope", "level": "project"})[0], 404, path)
        self.assertEqual(self.req("POST", "/api/skills/search", {})[0], 405)


class OrchestrationEditing(Http):
    def test_the_read_side_carries_the_schema_and_the_write_guard_values(self):
        o = self.get("/api/orchestration?project=proj")[1]
        self.assertEqual(sorted(o["schema"]["kinds"]), sorted(orch.KINDS))
        self.assertEqual((o["edit"]["project_sha"], o["edit"]["task_sha"], o["edit"]["proposals"]), (None, None, []))
        self.assertEqual([p["node"] for p in o["edit"]["prompts"]], ["doc", "brief", "verify", "pr"])
        self.assertTrue(self.get("/api/orchestration?project=proj&task=C-03")[1]["edit"]["task_sha"])

    def test_a_save_before_g2_applies_and_the_page_reads_it_back(self):
        code, out = self.orch_post(self.desired(review={"max_reviewers": 2}), sha=None)
        self.assertEqual((code, out["applied"]), (200, True), out)
        o = self.get("/api/orchestration?project=proj")[1]
        self.assertEqual(o["levels"]["project"]["patch"], {"review": {"max_reviewers": 2}})
        self.assertEqual(o["edit"]["project_sha"], self.sha("Orchestration.md"))
        self.assertEqual(self.activity()[-1]["action"], "orchestration.save")
        self.assertEqual(self.activity()[-1]["outcome"], "applied")

    def test_a_stale_page_gets_a_409_and_the_note_is_not_touched(self):
        self.orch_post(self.desired(review={"max_reviewers": 2}), sha=None)
        stale = self.sha("Orchestration.md")
        with open(os.path.join(self.f.vault, "Forge", P, "Orchestration.md"), "a") as fh:
            fh.write("\nedited in Obsidian\n")
        before = self.f_orch_text()
        code, out = self.orch_post(self.desired(review={"max_reviewers": 1}), sha=stale)
        self.assertEqual((code, out["error"]), (409, "changed in Obsidian, reload"))
        self.assertEqual(self.f_orch_text(), before)
        self.assertEqual(self.activity()[-1]["outcome"], "conflict")

    def test_validation_refusals_come_back_per_node_and_write_nothing(self):
        code, out = self.orch_post(self.desired(fix={"max_rounds": 9}), sha=None)
        self.assertEqual(code, 422)
        self.assertTrue(any(e.startswith("node 'fix'") for e in out["errors"]), out)
        self.assertFalse(os.path.exists(os.path.join(self.f.vault, "Forge", P, "Orchestration.md")))

    def test_a_hard_gate_removal_is_refused_then_goes_through_with_the_confirm_flag(self):
        d = self.desired(verify={"on_fail_after_cap": "continue"})
        code, out = self.orch_post(d, sha=None)
        self.assertEqual(code, 422)
        self.assertIn("Verify", out["needs_confirm"][0])
        self.assertFalse(os.path.exists(os.path.join(self.f.vault, "Forge", P, "Orchestration.md")))
        code, out = self.orch_post(d, sha=None, confirm_remove_hard_gate=True)
        self.assertEqual(code, 200, out)
        self.assertEqual(self.get("/api/orchestration?project=proj")[1]["validation"], [])

    def test_after_g2_the_save_is_pending_and_apply_needs_the_second_click(self):
        self.orch_post(self.desired(review={"max_reviewers": 2}), sha=None)
        self.approve()
        code, out = self.orch_post(self.desired(review={"max_reviewers": 1}))
        self.assertEqual((code, out["pending"]), (200, True), out)
        o = self.get("/api/orchestration?project=proj")[1]
        self.assertEqual(o["edit"]["pending"]["project"]["base_ok"], True)
        self.assertIn("max_reviewers", o["edit"]["pending"]["project"]["diff"])
        self.assertEqual(o["levels"]["project"]["patch"], {"review": {"max_reviewers": 2}})
        body = {"project": P, "level": "project", "decision": "apply", "sha": self.sha("Orchestration.md")}
        self.assertEqual(self.req("POST", "/api/orchestration/decide", body)[0], 400)
        code, out = self.req("POST", "/api/orchestration/decide", dict(body, confirmed=True))
        self.assertEqual((code, out["applied"]), (200, True), out)
        o = self.get("/api/orchestration?project=proj")[1]
        self.assertEqual((o["levels"]["project"]["patch"], o["approved"]["matches"], o["edit"]["pending"]["project"]), ({"review": {"max_reviewers": 1}}, True, None))
        self.assertEqual([r["outcome"] for r in self.activity()[-3:]], ["pending", "refused: 400", "applied"])

    def test_discard_over_http(self):
        self.orch_post(self.desired(review={"max_reviewers": 2}), sha=None)
        self.approve()
        self.orch_post(self.desired(review={"max_reviewers": 1}))
        code, out = self.req("POST", "/api/orchestration/decide", {"project": P, "level": "project", "decision": "discard", "sha": self.sha("Orchestration.md")})
        self.assertEqual((code, out["discarded"]), (200, True))
        self.assertIsNone(self.get("/api/orchestration?project=proj")[1]["edit"]["pending"]["project"])

    def test_a_task_override_over_http_and_an_unknown_task(self):
        code, out = self.orch_post(self.desired("C-03", review={"max_reviewers": 1}), level="task", task="C-03")
        self.assertEqual((code, out["applied"]), (200, True), out)
        self.assertEqual(self.get("/api/orchestration?project=proj&task=C-03")[1]["levels"]["task"]["patch"], {"review": {"max_reviewers": 1}})
        self.assertEqual(self.orch_post({"v": 1}, level="task", task="C-99", sha=None)[0], 404)

    def test_a_global_edit_is_only_a_proposal_the_ui_can_list_and_discard_but_not_apply(self):
        default = open(orch.default_path(), "rb").read()
        code, out = self.orch_post(self.desired(merge={"method": "rebase"}), level="global")
        self.assertEqual(code, 200, out)
        self.assertEqual(open(orch.default_path(), "rb").read(), default)
        listed = self.get("/api/orchestration?project=proj")[1]["edit"]["proposals"]
        self.assertEqual([p["file"] for p in listed], [out["proposal"]])
        self.assertIn("apply-proposal", listed[0]["command"])
        body = {"project": P, "level": "global", "file": out["proposal"]}
        self.assertEqual(self.req("POST", "/api/orchestration/decide", dict(body, decision="apply", confirmed=True))[0], 400)
        self.assertEqual(self.req("POST", "/api/orchestration/decide", dict(body, decision="discard"))[0], 200)
        self.assertEqual(self.get("/api/orchestration?project=proj")[1]["edit"]["proposals"], [])

    def test_a_dry_run_validates_like_a_save_but_writes_and_logs_nothing(self):
        n = len(self.activity())
        code, out = self.orch_post(self.desired(review={"max_reviewers": 2}), sha=None, dry_run=True)
        self.assertEqual((code, out["dry_run"]), (200, True), out)
        code, out = self.orch_post(self.desired(fix={"max_rounds": 9}), sha=None, dry_run=True)
        self.assertEqual(code, 422)
        self.assertTrue(any(e.startswith("node 'fix'") for e in out["errors"]))
        code, out = self.orch_post(self.desired(verify={"on_fail_after_cap": "continue"}), sha=None, dry_run=True)
        self.assertEqual((code, len(out["needs_confirm"])), (422, 1))
        code, out = self.orch_post(self.desired(merge={"method": "rebase"}), level="global", dry_run=True)
        self.assertEqual((code, out["dry_run"]), (200, True))
        self.assertFalse(os.path.exists(os.path.join(self.f.vault, "Forge", P, "Orchestration.md")))
        self.assertFalse(os.path.isdir(os.path.join(self.f.state, "proposals")))
        self.assertEqual(len(self.activity()), n)

    def test_the_activity_log_holds_names_only(self):
        self.orch_post(self.desired(review={"max_reviewers": 7}, merge={"method": "rebase"}), sha=None)
        text = open(os.path.join(self.f.state, "ui", "activity.jsonl")).read()
        for marker in ("rebase", "max_reviewers", "patch", "SECRET"):
            self.assertNotIn(marker, text)

    def test_a_body_that_is_not_what_the_endpoint_expects_is_a_clean_refusal(self):
        for body in ({"project": P, "level": "bogus"}, {"project": P, "level": "project", "desired": [1], "sha": None}, {"project": P, "level": "project", "desired": {"v": 1}, "sha": "x"}):
            code, _ = self.req("POST", "/api/orchestration", body)
            self.assertIn(code, (400, 422), body)


class FieldsOverHttp(Http):
    def fields(self, task, fields, **kw):
        note = self.f_note(task)
        return self.req("POST", "/api/task/fields", dict({"project": P, "task": task, "sha": vault.sha256_file(note), "fields": fields}, **kw))

    def f_note(self, task):
        return os.path.join(self.f.vault, "Forge", P, "tasks", f"{task}-x.md")

    def test_verify_skills_can_be_set_and_the_caps_are_three_and_one(self):
        self.assertEqual(self.fields("C-05", {"skills": ["o/r:skills/k1"], "verify_skills": ["o/r:skills/v1"]})[0], 200)
        self.assertIn('verify_skills: ["o/r:skills/v1"]', open(self.f_note("C-05")).read())
        code, out = self.fields("C-05", {"skills": ["a:b/1", "a:b/2", "a:b/3", "a:b/4"]})
        self.assertEqual(code, 400)
        self.assertIn("at most 3", out["error"])
        code, out = self.fields("C-05", {"verify_skills": ["a:b/1", "a:b/2"]})
        self.assertEqual(code, 400)
        self.assertIn("at most 1 entry", out["error"])

    def test_after_g2_changing_roles_or_skills_needs_the_second_click_but_other_fields_do_not(self):
        self.orch_post(self.desired(), sha=None)
        self.approve()
        code, out = self.fields("C-05", {"roles": ["R2"]})
        self.assertEqual(code, 400, out)
        self.assertIn("confirmed", out["error"])
        self.assertEqual(self.fields("C-05", {"roles": ["R2"]}, confirmed=True)[0], 200)
        self.assertEqual(self.fields("C-05", {"roles": ["R2"], "tier": 3})[0], 200, "an unchanged list needs no confirm")
        self.assertEqual(self.fields("C-05", {"status": "doing"})[0], 200)

    def test_before_g2_the_edit_is_one_click(self):
        self.assertEqual(self.fields("C-05", {"roles": ["R2"]})[0], 200)


class RolesOverHttp(Http):
    def role(self, **kw):
        return dict({"name": "R1", "why": "why one", "owns": "src/a", "covers": ["C-01", "C-02"], "nearest_raw": "row 12, A, B",
                     "skills": [{"key": "o/r:skills/k1", "match": "RELATED", "gap_note": "misses x"}]}, **kw)

    def post(self, role, sha="auto", **kw):
        return self.req("POST", "/api/roles", dict({"project": P, "sha": self.sha("Roles.md") if sha == "auto" else sha, "orig_name": "R1", "role": role}, **kw))

    def test_the_read_side_has_the_hash_the_approval_state_and_every_task_for_the_pickers(self):
        r = self.get("/api/roles?project=proj")[1]
        self.assertEqual((r["note_sha"], r["approved"], r["pending_change"], r["labels"]), (self.sha("Roles.md"), False, None, ["EXACT", "RELATED", "NEAREST", "GAP"]))
        c1 = next(t for t in r["editable"] if t["id"] == "C-01")
        self.assertEqual((c1["roles"], c1["verify_skills"], c1["note_sha"]), (["R1"], ["o/r:skills/v1"], vault.sha256_file(os.path.join(self.f.vault, "Forge", P, "tasks", "C-01-x.md"))))

    def test_a_role_edit_before_g2_is_written_and_the_mismatch_list_refreshes(self):
        code, out = self.post(self.role(skills=[]))
        self.assertEqual((code, out["applied"]), (200, True), out)
        r = self.get("/api/roles?project=proj")[1]
        self.assertEqual(next(x for x in r["roles"] if x["name"] == "R1")["skills"], [])
        self.assertTrue(any(m["rule"] == 2 for m in r["mismatches"]), "C-01 uses k1, which is no longer in R1's table")
        self.assertEqual(self.activity()[-1]["action"], "roles.save")

    def test_a_stale_page_a_bad_key_and_a_missing_sha(self):
        stale = self.sha("Roles.md")
        with open(os.path.join(self.f.vault, "Forge", P, "Roles.md"), "a") as fh:
            fh.write("\nedited in Obsidian\n")
        self.assertEqual(self.post(self.role(), sha=stale)[0], 409)
        self.assertEqual(self.post(self.role(skills=[{"key": "x/y:z", "match": "EXACT"}]))[0], 422)
        self.assertEqual(self.post(self.role(), sha=None)[0], 400)

    def test_after_g2_the_edit_is_pending_and_the_page_can_apply_or_discard_it(self):
        self.orch_post(self.desired(), sha=None)
        self.approve()
        code, out = self.post(self.role(why="new why"))
        self.assertEqual((code, out["pending"]), (200, True), out)
        r = self.get("/api/roles?project=proj")[1]
        self.assertEqual((r["pending_change"]["base_ok"], r["approved"], r["unknown_lines"]), (True, True, []))
        self.assertEqual(next(x for x in r["roles"] if x["name"] == "R1")["why"], "why one")
        body = {"project": P, "decision": "apply", "sha": self.sha("Roles.md")}
        self.assertEqual(self.req("POST", "/api/roles/decide", body)[0], 400)
        self.assertEqual(self.req("POST", "/api/roles/decide", dict(body, confirmed=True))[0], 200)
        self.assertEqual(next(x for x in self.get("/api/roles?project=proj")[1]["roles"] if x["name"] == "R1")["why"], "new why")

    def test_the_activity_log_never_holds_role_text(self):
        self.post(self.role(why="UNIQUE-WHY-MARKER"))
        self.assertNotIn("UNIQUE-WHY-MARKER", open(os.path.join(self.f.state, "ui", "activity.jsonl")).read())


class Skills(Http):
    def setUp(self):
        super().setUp()
        p = os.path.join(self.f.store, "index.json")
        idx = json.load(open(p))
        idx["skills"]["o/r:skills/pw"] = {"name": "playwright testing", "description": "browser testing helper for web pages", "repository": "o/r", "commit": "abc1234",
                                          "license": "MIT", "words": 50, "sha256": "x", "url": "u", "file": "f", "references": []}
        idx["roles"] = [{"row": 3, "category": "Engineering", "role": "Frontend Developer", "status": "Related", "gap_note": "n", "skills": [{"rank": 1, "key": "o/r:skills/pw", "match": "RELATED"}]}]
        json.dump(idx, open(p, "w"))

    def test_search_returns_ranked_hits_without_the_skill_text(self):
        code, out = self.get("/api/skills/search?q=playwright+browser")
        self.assertEqual(code, 200)
        self.assertEqual(out["hits"][0]["key"], "o/r:skills/pw")
        self.assertEqual(sorted(out["hits"][0]), ["description", "key", "license", "score", "words"])

    def test_the_nearest_catalog_roles(self):
        out = self.get("/api/skills/role?name=Frontend+Developer")[1]
        self.assertEqual((out["roles"][0]["role"], out["roles"][0]["skills"][0]["key"]), ("Frontend Developer", "o/r:skills/pw"))

    def test_a_missing_query_is_a_400_and_a_missing_store_a_404(self):
        self.assertEqual(self.get("/api/skills/search")[0], 400)
        self.assertEqual(self.get("/api/skills/role?name=" + "x" * 300)[0], 400)
        os.environ["FORGE_SKILLS_STORE"] = os.path.join(self.f.root, "nowhere")
        self.assertEqual(self.get("/api/skills/search?q=playwright")[0], 404)


class Prompts(Http):
    def test_a_node_with_no_project_copy_shows_the_global_text_and_the_first_save_creates_the_copy(self):
        o = self.get("/api/prompt?project=proj&node=verify")[1]
        self.assertEqual((o["source"], o["sha"], o["project_text"]), ("global", None, None))
        self.assertIn("independent verifier", o["global_text"])
        code, out = self.req("POST", "/api/prompt", {"project": P, "node": "verify", "sha": None, "text": "VERIFY\nMy own rules."})
        self.assertEqual((code, out["applied"]), (200, True), out)
        o = self.get("/api/prompt?project=proj&node=verify")[1]
        self.assertEqual((o["source"], o["project_text"], o["sha"]), ("project", "VERIFY\nMy own rules.", out["sha"]))
        self.assertEqual(self.get("/api/orchestration?project=proj")[1]["edit"]["prompts"][2]["source"], "project")

    def test_a_second_save_needs_the_hash_and_a_stale_one_is_a_409(self):
        out = self.req("POST", "/api/prompt", {"project": P, "node": "doc", "sha": None, "text": "one"})[1]
        self.assertEqual(self.req("POST", "/api/prompt", {"project": P, "node": "doc", "sha": None, "text": "two"})[0], 409)
        self.assertEqual(self.req("POST", "/api/prompt", {"project": P, "node": "doc", "sha": "0" * 64, "text": "two"})[0], 409)
        self.assertEqual(self.req("POST", "/api/prompt", {"project": P, "node": "doc", "sha": out["sha"], "text": "two"})[0], 200)

    def test_only_nodes_that_have_a_prompt_and_text_that_is_safe(self):
        self.assertEqual(self.req("POST", "/api/prompt", {"project": P, "node": "check", "sha": None, "text": "x"})[0], 404)
        self.assertEqual(self.get("/api/prompt?project=proj&node=check")[0], 404)
        self.assertEqual(self.get("/api/prompt?project=proj")[0], 400)
        self.assertEqual(self.req("POST", "/api/prompt", {"project": P, "node": "doc", "sha": None, "text": "  "})[0], 422)
        self.assertEqual(self.req("POST", "/api/prompt", {"project": P, "node": "doc", "sha": None, "text": "key ghp_" + "a" * 36})[0], 422)
        self.assertEqual(self.req("POST", "/api/prompt", {"project": P, "node": "doc", "sha": "x", "text": "ok"})[0], 400)
        self.assertFalse(os.path.exists(os.path.join(self.f.vault, "Forge", P, "Prompts")))

    def test_the_activity_log_never_holds_prompt_text(self):
        self.req("POST", "/api/prompt", {"project": P, "node": "brief", "sha": None, "text": "UNIQUE-PROMPT-MARKER"})
        self.assertNotIn("UNIQUE-PROMPT-MARKER", open(os.path.join(self.f.state, "ui", "activity.jsonl")).read())


class SecondReviewNode(Http):
    """A pipeline with a second Review node, a run that has reached it, and what the UI shows for that run."""

    def test_the_new_node_shows_in_planned_versus_actual_and_the_run_counts_as_live(self):
        d = self.desired()
        at = [n["id"] for n in d["nodes"]].index("review") + 1
        d["nodes"].insert(at, {"id": "review2", "kind": "Review", "reviewers": ["kimi"], "max_reviewers": 1, "severity_gate": "blocker"})
        self.assertEqual(self.orch_post(d, sha=None)[0], 200)
        n = tu.NOW
        tu.spool(self.f.state, "C-03", [
            tu.rec("start", "task", "r3", n - 900, "C-03", trace="3" * 32),
            tu.rec("start", "node.build", "b1", n - 890, "C-03", "r3", {"stage": "build", "attempt": 1}, "3" * 32), tu.rec("end", "node.build", "b1", n - 600, "C-03", attrs={"outcome": "pass"}, trace="3" * 32),
            tu.rec("start", "node.review2", "n2", n - 100, "C-03", "r3", {"stage": "review2", "attempt": 1}, "3" * 32),
            tu.rec("start", "model.call", "m9", n - 90, "C-03", "n2", {"route": "cli:kimi", "model": "kimi", "forge.hb": 1}, "3" * 32),
            tu.rec("heartbeat", None, "m9", n - 10, "C-03", trace="3" * 32)])
        state = os.path.join(self.f.state, "runner", P, "C-03")
        tu.put(os.path.join(state, "state.json"), json.dumps({"task": "C-03", "project": P, "tier": 2, "stage": "review2", "attempt": 1, "fix_round": 0, "reviews": 1, "max_fix": 3,
                                                              "orch_digest": "d" * 64, "history": [["build", "pass", 290.0], ["review", "clean", 40.0]]}))
        from forgelib import uispool, vault as v
        uispool._SPOOL.clear()
        v._LISTING.clear()
        rows = {r["id"]: r for r in self.get("/api/orchestration?project=proj&task=C-03")[1]["actual"]}
        self.assertEqual((rows["build"]["status"], rows["build"]["actual"]["runs"]), ("done", 1))
        self.assertEqual((rows["review"]["status"], rows["review"]["actual"]["outcome"]), ("done", "clean"))
        self.assertEqual((rows["review2"]["status"], rows["review2"]["actual"]["models"], rows["review2"]["actual"]["routes"]), ("running", ["kimi"], ["cli:kimi"]))
        self.assertEqual(rows["verify"]["status"], "pending")
        self.assertEqual(rows["merge"]["status"], "pending", "a run the orchestration drives runs every node, so none is 'not run by the runner yet'")
        live = {t["id"]: t for t in self.get("/api/live?project=proj")[1]["tasks"]}
        self.assertEqual(live["C-03"]["step"], "review2")

    def test_a_run_between_nodes_with_no_open_span_is_still_live(self):
        tu.put(os.path.join(self.f.state, "runner", P, "C-05", "state.json"), json.dumps({"task": "C-05", "project": P, "tier": 2, "stage": "review2", "attempt": 0, "history": []}))
        tu.put(os.path.join(self.f.state, "runner", P, "C-04", "state.json"), json.dumps({"task": "C-04", "project": P, "tier": 2, "stage": "AwaitingGate", "attempt": 0, "history": []}))
        from forgelib import uispool
        uispool._SPOOL.clear()
        ids = [t["id"] for t in self.get("/api/live?project=proj")[1]["tasks"]]
        self.assertIn("C-05", ids)
        self.assertNotIn("C-04", ids)


if __name__ == "__main__":
    unittest.main()
