"""The Roles.md writer (slice 3a): one role block at a time, unknown lines kept, the after-G2 pending change, the skill store check."""
import os, sys, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ui as tu  # noqa: E402
from forgelib import orchestration as orch, orchsave, pending, render, rolesedit, uiroles, vault  # noqa: E402

P = "proj"
K1, V1 = "o/r:skills/k1", "o/r:skills/v1"


def role(**kw):
    return dict({"name": "R1", "why": "why one", "owns": "src/a", "covers": ["C-01", "C-02"], "nearest_raw": "row 12, Architecture and Engineering, Related",
                 "skills": [{"key": K1, "match": "RELATED", "gap_note": "misses x"}]}, **kw)


class Base(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {})  # the Fixture sets FORGE_SKILLS_STORE: restore the environment after each test, other test files read it
        env.start()
        self.addCleanup(env.stop)
        self.f = tu.Fixture()
        self.cfg = self.f.cfg
        os.environ.update(FORGE_STATE_DIR=self.f.state, FORGE_SKILLS_STORE=self.f.store)
        self.path = os.path.join(self.f.vault, "Forge", P, "Roles.md")

    def text(self):
        with open(self.path, encoding="utf-8", newline="") as fh:
            return fh.read()

    def sha(self):
        return vault.sha256_file(self.path)

    def save(self, r, orig="R1", **kw):
        return rolesedit.save(self.cfg, dict({"project": P, "sha": self.sha(), "orig_name": orig, "role": r}, **kw))

    def approve(self):
        self.orch_path = os.path.join(self.f.vault, "Forge", P, "Orchestration.md")
        text = orch.render_note(P, {"v": 1})
        vault.vault_write_guarded(self.cfg, f"{P}/Orchestration.md", render.set_frontmatter(text, {"approved_at": "2026-11-20T10:02Z", "approved_hash": orch.hash_field({"v": 1})}), None)


class Clean(Base):
    def test_a_skill_row_takes_its_repo_and_commit_from_the_verified_store(self):
        got, err = rolesedit.clean(self.cfg, role())
        self.assertIsNone(err)
        self.assertEqual(got["skills"], [{"key": K1, "repo": "o/r", "commit": "abc1234", "match": "RELATED", "gap_note": "misses x"}])

    def test_a_key_that_is_not_in_the_store_is_refused(self):
        got, err = rolesedit.clean(self.cfg, role(skills=[{"key": "x/y:skills/z", "match": "EXACT"}]))
        self.assertIsNone(got)
        self.assertIn("not in the local skills store", err)

    def test_a_row_without_a_key_must_be_a_gap(self):
        self.assertIn("GAP", rolesedit.clean(self.cfg, role(skills=[{"key": "", "match": "RELATED"}]))[1])
        got, err = rolesedit.clean(self.cfg, role(skills=[{"key": "", "match": "GAP", "gap_note": "nothing for y"}]))
        self.assertEqual((err, got["skills"][0]["key"]), (None, ""))

    def test_labels_names_and_task_ids_are_checked(self):
        for bad in (role(skills=[{"key": K1, "match": "BEST"}]), role(name=""), role(name="Verifier skill"), role(name="Pending (x)"),
                    role(covers=["not an id"]), role(covers="C-01"), role(skills=[{"key": "", "match": "GAP"}] * 21)):
            self.assertIsNotNone(rolesedit.clean(self.cfg, bad)[1], bad)

    def test_free_text_is_one_line_and_cannot_break_the_table(self):
        got, _ = rolesedit.clean(self.cfg, role(why="a\nb | c", skills=[{"key": K1, "match": "EXACT", "gap_note": "x | y\nz"}]))
        self.assertEqual(got["why"], "a b / c")
        self.assertEqual(got["skills"][0]["gap_note"], "x / y z")


class Edit(Base):
    def edit(self, text, orig, **kw):
        return rolesedit.edit(text, orig, rolesedit.clean(self.cfg, role(**kw))[0])

    def test_the_four_lines_and_the_table_are_replaced_and_the_rest_of_the_file_is_untouched(self):
        old = self.text()
        new = self.edit(old, "R1", why="changed why", skills=[{"key": V1, "match": "NEAREST", "gap_note": "close"}])
        self.assertIn("- **Why this project needs it:** changed why", new)
        self.assertIn("| `o/r:skills/v1` | o/r | abc1234 | NEAREST | close |", new)
        self.assertNotIn("misses x", new)
        r2_old, r2_new = old[old.index("## R2"):], new[new.index("## R2"):]
        self.assertEqual(r2_old, r2_new)
        self.assertEqual(old[:old.index("## R1")], new[:new.index("## R1")])

    def test_a_line_the_editor_does_not_know_stays_where_it_was(self):
        old = self.text().replace("- **Owns:** src/a\n", "- **Owns:** src/a\nA hand-written note about R1 that no field holds.\n")
        new = self.edit(old, "R1", owns="src/a, src/c")
        self.assertIn("A hand-written note about R1 that no field holds.", new)
        parsed = uiroles.parse(new)
        self.assertEqual([x for x in parsed["unknown"] if "hand-written" not in x[1]], [])

    def test_the_parser_reads_back_what_was_written(self):
        new = self.edit(self.text(), "R1", why="w", owns="o", covers=["C-01"], skills=[{"key": K1, "match": "EXACT", "gap_note": ""}, {"key": "", "match": "GAP", "gap_note": "none for z"}])
        r1 = uiroles.parse(new)["roles"][0]
        self.assertEqual((r1["name"], r1["why"], r1["owns"], r1["covers"]), ("R1", "w", "o", ["C-01"]))
        self.assertEqual([(s["key"], s["match"], s["gap_note"]) for s in r1["skills"]], [(K1, "EXACT", ""), (None, "GAP", "none for z")])
        self.assertEqual(uiroles.parse(new)["unknown"], [])

    def test_the_verifier_section_and_the_older_pending_list_survive(self):
        parsed = uiroles.parse(self.edit(self.text(), "R1", why="w"))
        self.assertEqual((parsed["verifier"], len(parsed["pending"])), ([V1], 1))

    def test_a_missing_labelled_line_is_added(self):
        old = self.text().replace("- **Owns:** src/a\n", "")
        new = self.edit(old, "R1", owns="src/a")
        self.assertEqual(uiroles.parse(new)["roles"][0]["owns"], "src/a")

    def test_a_role_with_no_table_gets_one(self):
        old = "---\ntype: roles\n---\n# R\n\n## Solo\n- **Why this project needs it:** w\n"
        new = rolesedit.edit(old, "Solo", rolesedit.clean(self.cfg, role(name="Solo"))[0])
        self.assertEqual(uiroles.parse(new)["roles"][0]["skills"][0]["key"], K1)

    def test_a_rename_changes_the_heading_only(self):
        new = self.edit(self.text(), "R1", name="R1 renamed")
        self.assertEqual([r["name"] for r in uiroles.parse(new)["roles"]], ["R1 renamed", "R2"])

    def test_a_name_that_is_taken_and_a_role_that_is_not_there_are_refused(self):
        with self.assertRaises(ValueError):
            self.edit(self.text(), "R1", name="R2")
        with self.assertRaises(ValueError):
            self.edit(self.text(), "Nope")

    def test_a_new_role_goes_in_before_the_verifier_section(self):
        new = rolesedit.edit(self.text(), None, rolesedit.clean(self.cfg, role(name="R3", covers=["C-05"]))[0])
        parsed = uiroles.parse(new)
        self.assertEqual([r["name"] for r in parsed["roles"]], ["R1", "R2", "R3"])
        self.assertLess(new.index("## R3"), new.index("## Verifier skill"))
        self.assertEqual((parsed["verifier"], len(parsed["pending"]), parsed["unknown"]), ([V1], 1, []))


class Save(Base):
    def test_before_g2_the_file_is_rewritten_through_the_guard(self):
        code, out = self.save(role(why="new why"))
        self.assertEqual((code, out["applied"]), (200, True), out)
        self.assertIn("new why", self.text())

    def test_crlf_line_endings_are_kept(self):
        with open(self.path, "w", newline="") as fh:
            fh.write(tu.ROLES_MD.replace("\n", "\r\n"))
        self.save(role(why="new why"))
        raw = open(self.path, "rb").read()
        self.assertIn(b"new why", raw)
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))

    def test_a_file_that_changed_since_the_page_read_it_is_refused(self):
        stale = self.sha()
        with open(self.path, "a") as fh:
            fh.write("\nan Obsidian edit\n")
        with self.assertRaises(vault.GuardConflict):
            rolesedit.save(self.cfg, {"project": P, "sha": stale, "orig_name": "R1", "role": role(why="x")})

    def test_a_refused_role_writes_nothing(self):
        before = self.text()
        self.assertEqual(self.save(role(skills=[{"key": "x/y:z", "match": "EXACT"}]))[0], 422)
        self.assertEqual(self.save(role(name="R2"))[0], 422)
        self.assertEqual(self.text(), before)

    def test_no_change_is_reported_as_unchanged(self):
        r = uiroles.parse(self.text())["roles"][0]
        same = {"name": r["name"], "why": r["why"], "owns": r["owns"], "covers": r["covers"], "nearest_raw": r["nearest_raw"],
                "skills": [{"key": s["key"] or "", "match": s["match"], "gap_note": s["gap_note"]} for s in r["skills"]]}
        before = self.text()
        out = self.save(same)[1]
        self.assertEqual((out.get("unchanged"), self.text()), (True, before))


class AfterG2(Base):
    def setUp(self):
        super().setUp()
        self.approve()
        self.before = self.text()

    def test_an_edit_after_g2_waits_in_a_pending_section_and_the_roles_stay_as_they_were(self):
        code, out = self.save(role(why="new why"))
        self.assertEqual((code, out["pending"]), (200, True), out)
        text = self.text()
        self.assertEqual(pending.strip(text), self.before)
        self.assertEqual(uiroles.parse(text)["roles"][0]["why"], "why one")
        self.assertRegex(out["diff"], r"(?m)^\+- \*\*Why this project needs it:\*\* new why")
        self.assertEqual(uiroles.parse(text)["unknown"], [])

    def test_apply_needs_the_second_click_and_then_writes_the_proposed_file(self):
        self.save(role(why="new why"))
        body = {"project": P, "decision": "apply", "sha": self.sha()}
        self.assertEqual(rolesedit.decide(self.cfg, body)[0], 400)
        self.assertNotIn("new why", pending.strip(self.text()))
        code, out = rolesedit.decide(self.cfg, dict(body, confirmed=True))
        self.assertEqual((code, out["applied"]), (200, True), out)
        text = self.text()
        self.assertEqual((pending.HEADING in text, uiroles.parse(text)["roles"][0]["why"]), (False, "new why"))
        self.assertEqual(uiroles.parse(text)["verifier"], [V1])

    def test_discard_leaves_the_file_as_it_was(self):
        self.save(role(why="new why"))
        code, out = rolesedit.decide(self.cfg, {"project": P, "decision": "discard", "sha": self.sha()})
        self.assertEqual((code, out["discarded"], self.text()), (200, True, self.before))

    def test_a_pending_change_on_a_file_that_moved_on_is_refused(self):
        self.save(role(why="new why"))
        text = self.text()
        vault.vault_write_guarded(self.cfg, f"{P}/Roles.md", text.replace("- **Owns:** src/b", "- **Owns:** src/b, src/z"), self.sha())
        code, out = rolesedit.decide(self.cfg, {"project": P, "decision": "apply", "confirmed": True, "sha": self.sha()})
        self.assertEqual(code, 409, out)
        self.assertIn("src/z", self.text())

    def test_a_second_edit_replaces_the_first_pending_change(self):
        self.save(role(why="first"))
        self.save(role(why="second"))
        self.assertEqual(self.text().count(pending.HEADING), 1)
        self.assertIn("second", pending.find(self.text())["payload"])
        self.assertNotIn("first", pending.find(self.text())["payload"])

    def test_the_status_of_the_pending_change_is_reported(self):
        self.assertIsNone(rolesedit.pending_of(self.cfg, P))
        self.save(role(why="new why"))
        got = rolesedit.pending_of(self.cfg, P)
        self.assertEqual(got["base_ok"], True)
        self.assertIn("new why", got["diff"])
        self.assertTrue(orchsave.project_approved(self.cfg, P))


if __name__ == "__main__":
    unittest.main()
