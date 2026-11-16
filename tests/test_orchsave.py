"""The orchestration editor's save path (slice 3a): each level, refusals, before and after G2, the hard-gate confirm, proposals."""
import copy, json, os, shutil, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ui as tu  # noqa: E402
from forgelib import common, orchestration as orch, orchsave, pending, render, runner, vault  # noqa: E402

P = "proj"


def node(doc, nid):
    return next(n for n in doc["nodes"] if n["id"] == nid)


class Base(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {})  # the Fixture sets FORGE_SKILLS_STORE: restore the environment after each test, other test files read it
        env.start()
        self.addCleanup(env.stop)
        self.f = tu.Fixture()
        self.cfg = self.f.cfg
        os.environ["FORGE_STATE_DIR"] = self.f.state
        self.note = os.path.join(self.f.vault, "Forge", P, "Orchestration.md")
        self.task_note = os.path.join(self.f.vault, "Forge", P, "tasks", "C-03-x.md")

    def desired(self, task=None, **edit):
        d = copy.deepcopy(orch.load(P, task, cfg=self.cfg)["merged"])
        for nid, fields in edit.items():
            node(d, nid).update(fields)
        return d

    def sha(self, path=None):
        return vault.sha256_file(path or self.note)

    def body(self, desired, level="project", task=None, sha="auto", **extra):
        path = self.note if level == "project" else self.task_note
        return dict({"project": P, "level": level, "task": task, "desired": desired, "sha": self.sha(path) if sha == "auto" else sha}, **extra)

    def save(self, desired, **kw):
        return orchsave.save(self.cfg, self.body(desired, **kw))

    def text(self, path=None):
        with open(path or self.note, encoding="utf-8") as fh:
            return fh.read()

    def approve(self):
        """What G2 does: set approved_at and approved_hash from the project block."""
        text = self.text()
        doc = orch.parse_note(text)[1]
        vault.vault_write_guarded(self.cfg, f"{P}/Orchestration.md", render.set_frontmatter(text, {"approved_at": "2026-11-20T10:02Z", "approved_hash": orch.hash_field(doc)}), self.sha())


class LevelDocument(unittest.TestCase):
    ABOVE = {"v": 1, "lanes": 5, "tier_caps": {"2": 2}, "nodes": [{"id": "a", "kind": "Check", "on_fail": "fix"}, {"id": "b", "kind": "Merge", "method": "squash"}]}

    def test_the_same_nodes_give_a_patch_of_the_changed_fields_only(self):
        d = copy.deepcopy(self.ABOVE)
        d["nodes"][1]["method"] = "rebase"
        d["lanes"] = 3
        self.assertEqual(orchsave.level_doc(self.ABOVE, d, None), {"v": 1, "lanes": 3, "patch": {"b": {"method": "rebase"}}})

    def test_a_removed_field_is_null_in_the_patch(self):
        d = copy.deepcopy(self.ABOVE)
        del d["nodes"][0]["on_fail"]
        self.assertEqual(orchsave.level_doc(self.ABOVE, d, None)["patch"], {"a": {"on_fail": None}})

    def test_a_new_order_a_new_node_or_a_removed_node_gives_the_full_list(self):
        for mutate in (lambda d: d["nodes"].reverse(), lambda d: d["nodes"].append({"id": "c", "kind": "Gate", "gate": "X"}), lambda d: d["nodes"].pop(0)):
            d = copy.deepcopy(self.ABOVE)
            mutate(d)
            got = orchsave.level_doc(self.ABOVE, d, None)
            self.assertEqual(got["nodes"], d["nodes"])
            self.assertNotIn("patch", got)

    def test_a_level_that_was_a_full_copy_stays_a_full_copy(self):
        got = orchsave.level_doc(self.ABOVE, copy.deepcopy(self.ABOVE), {"v": 1, "nodes": self.ABOVE["nodes"]})
        self.assertEqual(got["nodes"], self.ABOVE["nodes"])

    def test_the_merge_of_a_level_document_is_what_was_asked_for(self):
        d = copy.deepcopy(self.ABOVE)
        d["nodes"][0]["on_fail"] = "stop"
        del d["nodes"][1]["method"]
        d["tier_caps"]["3"] = 4
        merged, problems = orch.merge([self.ABOVE, orchsave.level_doc(self.ABOVE, d, None)])
        self.assertEqual((merged["nodes"], merged["tier_caps"], problems), (d["nodes"], d["tier_caps"], []))


class ProjectLevel(Base):
    def test_before_g2_the_first_save_creates_the_note_with_the_block_and_the_table(self):
        code, out = self.save(self.desired(review={"max_reviewers": 2}), sha=None)
        self.assertEqual((code, out["applied"]), (200, True), out)
        text = self.text()
        self.assertIn('"max_reviewers": 2', text)
        self.assertIn("| 7 | review | Review |", text)
        self.assertEqual(orch.load(P, cfg=self.cfg)["merged"]["nodes"][6]["max_reviewers"], 2)
        self.assertEqual(vault.split_note(text)[0].get("approved_hash"), "")

    def test_a_second_save_replaces_the_block_and_the_table_and_keeps_what_a_person_wrote(self):
        self.save(self.desired(review={"max_reviewers": 2}), sha=None)
        with open(self.note, "a") as fh:
            fh.write("\n## My own notes\nkeep this line\n")
        code, out = self.save(self.desired(review={"max_reviewers": 1}, merge={"method": "rebase"}))
        self.assertEqual(code, 200, out)
        text = self.text()
        self.assertIn("keep this line", text)
        self.assertEqual(text.count("```forge-orchestration"), 1)
        self.assertIn("rebase", text)
        self.assertEqual(text.count("| 7 | review |"), 1)
        self.assertEqual(orch.load(P, cfg=self.cfg)["validation"], [])

    def test_a_note_that_changed_since_the_page_read_it_is_refused(self):
        self.save(self.desired(review={"max_reviewers": 2}), sha=None)
        stale = self.sha()
        with open(self.note, "a") as fh:
            fh.write("\nan Obsidian edit\n")
        before = self.text()
        with self.assertRaises(vault.GuardConflict):
            orchsave.save(self.cfg, self.body(self.desired(review={"max_reviewers": 1}), sha=stale))
        self.assertEqual(self.text(), before)

    def test_a_missing_sha_for_an_existing_note_is_a_conflict_not_an_overwrite(self):
        self.save(self.desired(review={"max_reviewers": 2}), sha=None)
        with self.assertRaises(vault.GuardConflict):
            self.save(self.desired(review={"max_reviewers": 1}), sha=None)

    def test_validation_refusals_come_back_and_nothing_is_written(self):
        code, out = self.save(self.desired(fix={"max_rounds": 9}, review={"severity_gate": "huge"}), sha=None)
        self.assertEqual(code, 422)
        self.assertTrue(any("node 'fix'" in e and "above the cap" in e for e in out["errors"]), out)
        self.assertTrue(any("node 'review'" in e and "severity_gate" in e for e in out["errors"]), out)
        self.assertFalse(os.path.exists(self.note))

    def test_a_reorder_writes_the_full_node_list_and_loads_back_in_that_order(self):
        d = self.desired()
        nodes = d["nodes"]
        i, j = [n["id"] for n in nodes].index("check"), [n["id"] for n in nodes].index("review")
        nodes[i], nodes[j] = nodes[j], nodes[i]
        code, out = self.save(d, sha=None)
        self.assertEqual(code, 200, out)
        doc = orch.parse_note(self.text())[1]
        self.assertIn("nodes", doc)
        self.assertNotIn("patch", doc)
        self.assertEqual([n["id"] for n in orch.load(P, cfg=self.cfg)["merged"]["nodes"]], [n["id"] for n in nodes])

    def test_a_second_review_node_with_another_reviewer_family(self):
        d = self.desired()
        at = [n["id"] for n in d["nodes"]].index("review") + 1
        d["nodes"].insert(at, {"id": "review2", "kind": "Review", "label": "Second review", "reviewers": ["kimi"], "max_reviewers": 1, "severity_gate": "blocker"})
        code, out = self.save(d, sha=None)
        self.assertEqual(code, 200, out)
        merged = orch.load(P, cfg=self.cfg)["merged"]
        self.assertEqual([n["id"] for n in merged["nodes"]][at - 1:at + 1], ["review", "review2"])
        self.assertEqual(node(merged, "review2")["reviewers"], ["kimi"])

    def test_nothing_changed_writes_nothing(self):
        self.save(self.desired(review={"max_reviewers": 2}), sha=None)
        before, sha = self.text(), self.sha()
        code, out = self.save(self.desired())
        self.assertEqual((code, out.get("unchanged")), (200, True))
        self.assertEqual((self.text(), self.sha()), (before, sha))

    def test_the_saved_note_is_never_written_with_the_confirm_flag_unless_a_hard_gate_needs_it(self):
        self.save(self.desired(review={"max_reviewers": 2}), sha=None)
        self.assertNotIn("confirm_remove_hard_gate", self.text())

    def test_a_project_save_creates_only_the_note(self):
        before = sorted(os.listdir(os.path.join(self.f.vault, "Forge", P)))
        self.save(self.desired(review={"max_reviewers": 2}), sha=None)
        self.assertEqual(sorted(os.listdir(os.path.join(self.f.vault, "Forge", P))), sorted(before + ["Orchestration.md"]))


class AfterG2(Base):
    def setUp(self):
        super().setUp()
        self.save(self.desired(review={"max_reviewers": 2}), sha=None)
        self.approve()
        self.approved_block = orch.extract_block(self.text())

    def test_an_edit_after_g2_writes_a_pending_change_and_leaves_the_block_alone(self):
        code, out = self.save(self.desired(review={"max_reviewers": 1}))
        self.assertEqual((code, out["pending"]), (200, True), out)
        self.assertRegex(out["diff"], r'(?m)^-\s+"max_reviewers": 2')
        self.assertRegex(out["diff"], r'(?m)^\+\s+"max_reviewers": 1')
        self.assertEqual(orch.extract_block(self.text()), self.approved_block)
        self.assertEqual(pending.find(self.text())["kind"], "orchestration")
        self.assertEqual(orch.load(P, cfg=self.cfg)["merged"]["nodes"][6]["max_reviewers"], 2)

    def test_apply_needs_the_second_click_then_replaces_the_block_and_the_hash_and_removes_the_section(self):
        self.save(self.desired(review={"max_reviewers": 1}))
        body = {"project": P, "level": "project", "decision": "apply", "sha": self.sha()}
        code, _ = orchsave.decide(self.cfg, body)
        self.assertEqual(code, 400)
        self.assertEqual(orch.extract_block(self.text()), self.approved_block)
        code, out = orchsave.decide(self.cfg, dict(body, confirmed=True))
        self.assertEqual((code, out["applied"]), (200, True), out)
        text = self.text()
        self.assertNotIn(pending.HEADING, text)
        loaded = orch.load(P, cfg=self.cfg)
        self.assertEqual(loaded["merged"]["nodes"][6]["max_reviewers"], 1)
        self.assertTrue(loaded["approved"]["matches"])
        self.assertNotEqual(loaded["approved"]["approved_at"], "2026-11-20T10:02Z")

    def test_discard_removes_the_section_and_changes_nothing_else(self):
        self.save(self.desired(review={"max_reviewers": 1}))
        code, out = orchsave.decide(self.cfg, {"project": P, "level": "project", "decision": "discard", "sha": self.sha()})
        self.assertEqual((code, out["discarded"]), (200, True))
        self.assertEqual(orch.extract_block(self.text()), self.approved_block)
        self.assertNotIn(pending.HEADING, self.text())
        self.assertTrue(orch.load(P, cfg=self.cfg)["approved"]["matches"])

    def test_a_new_save_replaces_the_pending_change(self):
        self.save(self.desired(review={"max_reviewers": 1}))
        self.save(self.desired(merge={"method": "rebase"}))
        self.assertEqual(self.text().count(pending.HEADING), 1)
        self.assertIn("rebase", pending.find(self.text())["payload"])
        self.assertNotIn('"max_reviewers": 1', pending.find(self.text())["payload"])

    def test_a_pending_change_whose_base_moved_is_refused_not_applied(self):
        self.save(self.desired(review={"max_reviewers": 1}))
        text = self.text()
        moved = orchsave.set_block(text, {"v": 1, "patch": {"merge": {"method": "merge"}}})
        vault.vault_write_guarded(self.cfg, f"{P}/Orchestration.md", moved, self.sha())
        code, out = orchsave.decide(self.cfg, {"project": P, "level": "project", "decision": "apply", "confirmed": True, "sha": self.sha()})
        self.assertEqual(code, 409, out)
        self.assertIn("changed since", out["error"])

    def test_apply_with_no_pending_change_is_a_404(self):
        orchsave.decide(self.cfg, {"project": P, "level": "project", "decision": "discard", "sha": self.sha()})
        code, _ = orchsave.decide(self.cfg, {"project": P, "level": "project", "decision": "discard", "sha": self.sha()})
        self.assertEqual(code, 404)

    def test_a_stale_page_cannot_save_or_decide(self):
        stale = self.sha()
        with open(self.note, "a") as fh:
            fh.write("\nedited in Obsidian\n")
        with self.assertRaises(vault.GuardConflict):
            orchsave.save(self.cfg, self.body(self.desired(review={"max_reviewers": 1}), sha=stale))

    def test_a_run_that_already_started_keeps_the_pipeline_and_digest_it_started_with(self):
        merged = orch.load(P, cfg=self.cfg)["merged"]
        st = runner.State(task="C-03", project=P, worktree="/w", base="main", base_sha="x", brief="", check="true", tier=2, orch=merged, orch_digest=orch.digest(merged))
        rd = tempfile.mkdtemp(dir=tu.TMP)
        common.write_atomic(os.path.join(rd, "state.json"), json.dumps(runner.asdict(st)))
        self.save(self.desired(review={"max_reviewers": 1}))
        orchsave.decide(self.cfg, {"project": P, "level": "project", "decision": "apply", "confirmed": True, "sha": self.sha()})
        saved = runner.load_state(rd)
        self.assertEqual(saved.orch_digest, orch.digest(merged))
        self.assertEqual(node(saved.orch, "review")["max_reviewers"], 2)
        self.assertNotEqual(orch.load(P, cfg=self.cfg)["digest"], saved.orch_digest)


class HardGates(Base):
    def drop_verify_stop(self):
        return self.desired(verify={"on_fail_after_cap": "continue"})

    def test_weakening_a_hard_gate_is_refused_until_the_dialog_confirms_it_and_nothing_is_written(self):
        code, out = self.save(self.drop_verify_stop(), sha=None)
        self.assertEqual(code, 422)
        self.assertEqual(len(out["needs_confirm"]), 1)
        self.assertIn("Verify", out["needs_confirm"][0])
        self.assertFalse(os.path.exists(self.note))

    def test_the_confirm_saves_it_and_the_flag_is_stored_so_the_runner_still_accepts_the_pipeline(self):
        code, out = self.save(self.drop_verify_stop(), sha=None, confirm_remove_hard_gate=True)
        self.assertEqual(code, 200, out)
        self.assertIs(orch.parse_note(self.text())[1].get("confirm_remove_hard_gate"), True)
        self.assertEqual(orch.load(P, cfg=self.cfg)["validation"], [])

    def test_a_confirm_sent_when_nothing_needs_it_stores_no_flag(self):
        self.save(self.desired(review={"max_reviewers": 2}), sha=None, confirm_remove_hard_gate=True)
        self.assertNotIn("confirm_remove_hard_gate", self.text())

    def test_the_flag_stays_while_the_weakening_stays_and_unrelated_edits_do_not_ask_again(self):
        self.save(self.drop_verify_stop(), sha=None, confirm_remove_hard_gate=True)
        d = self.desired()
        code, out = self.save(dict(d, nodes=[dict(n, max_reviewers=1) if n["id"] == "review" else n for n in d["nodes"]]))
        self.assertEqual(code, 200, out)
        self.assertIs(orch.parse_note(self.text())[1].get("confirm_remove_hard_gate"), True)

    def test_a_second_weakening_asks_again_even_though_a_flag_is_already_stored(self):
        self.save(self.drop_verify_stop(), sha=None, confirm_remove_hard_gate=True)
        d = self.desired()
        d["nodes"] = [n for n in d["nodes"] if n["id"] != "g3"]
        code, out = self.save(d)
        self.assertEqual(code, 422)
        self.assertTrue(any("G3" in m for m in out["needs_confirm"]), out)

    def test_restoring_the_gate_drops_the_flag(self):
        self.save(self.drop_verify_stop(), sha=None, confirm_remove_hard_gate=True)
        code, out = self.save(self.desired(verify={"on_fail_after_cap": "hard_stop"}))
        self.assertEqual(code, 200, out)
        self.assertNotIn("confirm_remove_hard_gate", self.text())

    def test_removing_the_g3_node_and_dropping_a_project_gate_each_need_the_confirm(self):
        d = self.desired()
        d["nodes"] = [n for n in d["nodes"] if n["id"] != "g3"]
        self.assertEqual(self.save(d, sha=None)[0], 422)
        d2 = self.desired()
        d2["project_gates"] = ["G1"]
        code, out = self.save(d2, sha=None)
        self.assertEqual(code, 422)
        self.assertTrue(any("G2" in m for m in out["needs_confirm"]))

    def test_after_g2_the_confirm_is_asked_at_save_time_and_travels_in_the_pending_change(self):
        self.save(self.desired(review={"max_reviewers": 2}), sha=None)
        self.approve()
        self.assertEqual(self.save(self.drop_verify_stop())[0], 422)
        self.assertNotIn(pending.HEADING, self.text())
        code, out = self.save(self.drop_verify_stop(), confirm_remove_hard_gate=True)
        self.assertEqual((code, out["pending"], out["confirmed"]), (200, True, True))
        self.assertIn("confirm_remove_hard_gate", pending.find(self.text())["payload"])
        orchsave.decide(self.cfg, {"project": P, "level": "project", "decision": "apply", "confirmed": True, "sha": self.sha()})
        self.assertEqual(orch.load(P, cfg=self.cfg)["validation"], [])


class TaskLevel(Base):
    def test_a_task_override_goes_into_the_task_note_and_leaves_the_rest_of_the_note_alone(self):
        before = self.text(self.task_note)
        code, out = self.save(self.desired("C-03", review={"max_reviewers": 1}), level="task", task="C-03")
        self.assertEqual((code, out["applied"]), (200, True), out)
        text = self.text(self.task_note)
        self.assertTrue(text.startswith(before.rstrip("\n")))
        self.assertIn(orch.HEADING, text)
        self.assertIn("SECRET BODY MARKER for C-03", text)
        self.assertEqual(node(orch.load(P, "C-03", cfg=self.cfg)["merged"], "review")["max_reviewers"], 1)
        self.assertEqual(node(orch.load(P, "C-02", cfg=self.cfg)["merged"], "review")["max_reviewers"], 3)

    def test_the_task_patch_is_relative_to_the_project_level(self):
        self.save(self.desired(merge={"method": "rebase"}), sha=None)
        self.save(self.desired("C-03", review={"max_reviewers": 1}), level="task", task="C-03")
        doc = orch.load(P, "C-03", cfg=self.cfg)["levels"]["task"]
        self.assertEqual(doc["patch"], {"review": {"max_reviewers": 1}})
        self.assertEqual(node(orch.load(P, "C-03", cfg=self.cfg)["merged"], "merge")["method"], "rebase")

    def test_a_second_task_save_replaces_the_override_section(self):
        self.save(self.desired("C-03", review={"max_reviewers": 1}), level="task", task="C-03")
        self.save(self.desired("C-03", review={"max_reviewers": 2}), level="task", task="C-03")
        self.assertEqual(self.text(self.task_note).count(orch.HEADING), 1)
        self.assertEqual(node(orch.load(P, "C-03", cfg=self.cfg)["merged"], "review")["max_reviewers"], 2)

    def test_after_g2_a_task_override_waits_for_the_ok_like_the_project_note(self):
        self.save(self.desired(), sha=None)
        self.approve()
        code, out = self.save(self.desired("C-03", review={"max_reviewers": 1}), level="task", task="C-03")
        self.assertEqual((code, out["pending"]), (200, True), out)
        self.assertIsNone(orch.load(P, "C-03", cfg=self.cfg)["levels"]["task"])
        code, out = orchsave.decide(self.cfg, {"project": P, "level": "task", "task": "C-03", "decision": "apply", "confirmed": True, "sha": self.sha(self.task_note)})
        self.assertEqual((code, out["applied"]), (200, True), out)
        self.assertEqual(node(orch.load(P, "C-03", cfg=self.cfg)["merged"], "review")["max_reviewers"], 1)
        self.assertNotIn(pending.HEADING, self.text(self.task_note))

    def test_a_task_note_that_changed_since_the_page_read_it_is_refused(self):
        stale = self.sha(self.task_note)
        with open(self.task_note, "a") as fh:
            fh.write("\nan Obsidian edit\n")
        with self.assertRaises(vault.GuardConflict):
            orchsave.save(self.cfg, self.body(self.desired("C-03", review={"max_reviewers": 1}), level="task", task="C-03", sha=stale))


class Proposals(Base):
    def forge_file(self):
        with open(orch.default_path(), "rb") as fh:
            return fh.read()

    def test_a_global_edit_becomes_a_proposal_and_no_forge_file_or_vault_note_changes(self):
        before, vault_before = self.forge_file(), sorted(os.listdir(os.path.join(self.f.vault, "Forge", P)))
        d = self.desired(merge={"method": "rebase"})
        code, out = orchsave.propose(self.cfg, {"project": P, "desired": d})
        self.assertEqual(code, 200, out)
        self.assertEqual(self.forge_file(), before)
        self.assertEqual(sorted(os.listdir(os.path.join(self.f.vault, "Forge", P))), vault_before)
        pdir = os.path.join(self.f.state, "proposals")
        self.assertEqual(sorted(os.listdir(pdir)), sorted([out["proposal"], out["proposal"][:-5] + ".diff"]))
        self.assertIn("+", out["diff"])
        self.assertIn("apply-proposal", out["command"])
        listed = orchsave.list_proposals()
        self.assertEqual([(p["file"], p["base_ok"]) for p in listed], [(out["proposal"], True)])

    def test_a_proposal_that_does_not_validate_is_refused_and_writes_no_file(self):
        code, out = orchsave.propose(self.cfg, {"project": P, "desired": self.desired(fix={"max_rounds": 9})})
        self.assertEqual(code, 422)
        self.assertFalse(os.path.isdir(os.path.join(self.f.state, "proposals")) and os.listdir(os.path.join(self.f.state, "proposals")))

    def test_a_global_hard_gate_weakening_needs_the_confirm_too(self):
        d = self.desired(verify={"on_fail_after_cap": "continue"})
        self.assertEqual(orchsave.propose(self.cfg, {"project": P, "desired": d})[0], 422)
        self.assertEqual(orchsave.propose(self.cfg, {"project": P, "desired": d, "confirm_remove_hard_gate": True})[0], 200)

    def test_discard_removes_both_files_and_only_proposal_names_are_accepted(self):
        out = orchsave.propose(self.cfg, {"project": P, "desired": self.desired(merge={"method": "merge"})})[1]
        self.assertEqual(orchsave.discard_proposal("../../etc/passwd")[0], 400)
        self.assertEqual(orchsave.discard_proposal(out["proposal"])[0], 200)
        self.assertEqual(os.listdir(os.path.join(self.f.state, "proposals")), [])

    def test_other_files_in_the_proposals_folder_are_not_listed(self):
        os.makedirs(os.path.join(self.f.state, "proposals"))
        for name in ("local-llm-20261116.md", "orchestration-notes.txt"):
            open(os.path.join(self.f.state, "proposals", name), "w").write("x")
        self.assertEqual(orchsave.list_proposals(), [])


class ApplyProposal(Base):
    def setUp(self):
        super().setUp()
        self.forge = tempfile.mkdtemp(dir=tu.TMP)
        os.makedirs(os.path.join(self.forge, "reference"))
        shutil.copy(orch.default_path(), os.path.join(self.forge, "reference", "orchestration.json"))
        self.dest = os.path.join(self.forge, "reference", "orchestration.json")

    def propose(self, **edit):
        confirm = edit.pop("confirm", False)
        code, out = orchsave.propose(self.cfg, {"project": P, "desired": self.desired(**edit), "confirm_remove_hard_gate": confirm})
        self.assertEqual(code, 200, out)
        return os.path.join(self.f.state, "proposals", out["proposal"])

    def test_applying_rewrites_the_default_in_its_own_style_and_prints_the_diff(self):
        ok, msg, diff = orchsave.apply_proposal(self.propose(merge={"method": "rebase"}), forge_dir=self.forge)
        self.assertTrue(ok, msg)
        self.assertIn("rebase", diff)
        with open(self.dest) as fh:
            text = fh.read()
        self.assertEqual(node(json.loads(text), "merge")["method"], "rebase")
        self.assertEqual(sum(1 for l in text.splitlines() if l.startswith('  {"id"')), 13)
        self.assertEqual(orch.validate(json.loads(text)), [])

    def test_check_writes_nothing(self):
        before = open(self.dest).read()
        ok, _, diff = orchsave.apply_proposal(self.propose(merge={"method": "rebase"}), forge_dir=self.forge, write=False)
        self.assertTrue(ok)
        self.assertTrue(diff)
        self.assertEqual(open(self.dest).read(), before)

    def test_a_proposal_made_against_an_older_default_is_refused(self):
        path = self.propose(merge={"method": "rebase"})
        d = json.load(open(self.dest))
        d["lanes"] = 4
        open(self.dest, "w").write(json.dumps(d))
        ok, msg, _ = orchsave.apply_proposal(path, forge_dir=self.forge)
        self.assertFalse(ok)
        self.assertIn("changed since", msg)

    def test_a_hard_gate_weakening_needs_the_flag_on_the_command_line_as_well(self):
        path = self.propose(verify={"on_fail_after_cap": "continue"}, confirm=True)
        before = open(self.dest).read()
        ok, msg, _ = orchsave.apply_proposal(path, forge_dir=self.forge)
        self.assertFalse(ok)
        self.assertIn("--confirm-remove-hard-gate", msg)
        self.assertEqual(open(self.dest).read(), before)
        self.assertTrue(orchsave.apply_proposal(path, forge_dir=self.forge, confirm_hard_gate=True)[0])

    def test_a_file_that_is_not_a_proposal_is_refused(self):
        bad = os.path.join(self.f.state, "x.json")
        open(bad, "w").write("[1]")
        self.assertFalse(orchsave.apply_proposal(bad, forge_dir=self.forge)[0])

    def test_the_command_line_applies_a_proposal(self):
        import subprocess
        path = self.propose(merge={"method": "merge"})
        env = dict(os.environ, FORGE_STATE_DIR=self.f.state)
        bin_ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin", "orchestration")
        r = subprocess.run([sys.executable, bin_, "apply-proposal", path, "--check"], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("nothing written", r.stdout)
        r = subprocess.run([sys.executable, bin_, "apply-proposal", os.path.join(self.f.state, "nope.json")], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 1)


class ChatApproval(Base):
    """`bin/orchestration pending`: the user's "approve" in a Forge chat does what the diff dialog's second click does."""

    def cli(self, *args):
        import subprocess
        env = dict(os.environ, FORGE_CONFIG=self.f.config_file, FORGE_STATE_DIR=self.f.state)
        bin_ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin", "orchestration")
        return subprocess.run([sys.executable, bin_, "pending", "--project", P, *args], capture_output=True, text=True, env=env, timeout=60)

    def setUp(self):
        super().setUp()
        self.save(self.desired(review={"max_reviewers": 2}), sha=None)
        self.approve()

    def test_nothing_pending_says_so(self):
        r = self.cli()
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "no pending change"), r.stderr)

    def test_show_prints_the_diff_and_changes_nothing(self):
        self.save(self.desired(review={"max_reviewers": 1}))
        before = self.text()
        r = self.cli()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r'(?m)^\+\s+"max_reviewers": 1')
        self.assertIn("--apply", r.stdout)
        self.assertEqual(self.text(), before)

    def test_apply_replaces_the_block_and_the_hash_like_the_second_click(self):
        self.save(self.desired(review={"max_reviewers": 1}))
        r = self.cli("--apply")
        self.assertEqual((r.returncode, r.stdout.strip().splitlines()[-1]), (0, "applied"), r.stderr + r.stdout)
        loaded = orch.load(P, cfg=self.cfg)
        self.assertEqual((loaded["merged"]["nodes"][6]["max_reviewers"], loaded["approved"]["matches"]), (1, True))
        self.assertNotIn(pending.HEADING, self.text())

    def test_discard_drops_the_section(self):
        self.save(self.desired(review={"max_reviewers": 1}))
        r = self.cli("--discard")
        self.assertEqual((r.returncode, r.stdout.strip().splitlines()[-1]), (0, "discarded"), r.stderr)
        self.assertNotIn(pending.HEADING, self.text())

    def test_a_stale_pending_change_is_refused(self):
        self.save(self.desired(review={"max_reviewers": 1}))
        vault.vault_write_guarded(self.cfg, f"{P}/Orchestration.md", orchsave.set_block(self.text(), {"v": 1, "patch": {"merge": {"method": "merge"}}}), self.sha())
        r = self.cli("--apply")
        self.assertEqual(r.returncode, 1)
        self.assertIn("changed since", r.stdout)


class Starters(unittest.TestCase):
    def test_every_kind_has_a_starter_and_each_starter_is_a_valid_node_in_a_valid_pipeline(self):
        self.assertEqual(sorted(orch.STARTER), sorted(orch.KINDS))
        base = json.load(open(orch.default_path()))
        for kind, fields in orch.STARTER.items():
            doc = copy.deepcopy(base)
            ids = [n["id"] for n in doc["nodes"]]
            at = ids.index("build") if kind in ("Doc", "Brief") else ids.index("merge" if kind == "Merge" else "pr")  # a builder reads the doc and brief, nothing merges unverified or before G3 (G-07 F03)
            doc["nodes"].insert(at, dict({"id": "extra", "kind": kind}, **fields))
            self.assertEqual(orch.validate(doc), [], kind)

    def test_the_schema_lists_every_kind_with_its_fields(self):
        s = orch.schema()
        self.assertEqual(sorted(s["kinds"]), sorted(orch.KINDS))
        self.assertIn("reviewers", s["kinds"]["Review"])
        self.assertEqual(s["severity"], ["blocker", "major", "minor"])


if __name__ == "__main__":
    unittest.main()
