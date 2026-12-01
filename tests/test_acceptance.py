import datetime, json, os, subprocess, sys, tempfile, unittest
from unittest import mock

BIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin")
sys.path.insert(0, BIN)
from forgelib import acceptance, vault

DAY = datetime.date(2026, 11, 30)

STORY = """---
type: story
status: doing
epic: "[[Epic-csv]]"
project: p
updated: 2026-11-30
---
# Story: CSV summary

The user sees totals for one or more CSV files.

> [!example]- Acceptance examples
> | id | Given/When/Then | What the user sees | Result |
> | --- | --- | --- | --- |
> | S-01 | Given one CSV, when I run summary, then I see its totals | totals on stdout | pass/fail |
> | S-02 | Given two CSVs, when I run summary, then I see both totals | both totals | pass/fail |
> | S-03 | Given an empty CSV, when I run summary, then I see a clear message | "no rows" | pass/fail |
"""


def task(name, status="done"):
    return "---\ntype: task\nstatus: %s\nstory: \"[[Story-csv]]\"\nepic: \"[[Epic-csv]]\"\nproject: p\n---\n# %s\n" % (status, name)


def row(ident, result, evidence, reason=""):
    return {"id": ident, "result": result, "evidence": evidence, "reason": reason or evidence}


def packed(rows, happy=("S-01", "S-02"), error=("S-03",), drift="none", by="verifier"):
    block = acceptance.render(rows, list(happy), list(error), drift, by, DAY,
                              acceptance._example_digest(STORY), acceptance._tasks_digest(None))
    return acceptance._replace(STORY, block)


GOOD = [row("S-01", "pass", "`forge summary a.csv` printed total 42"),
        row("S-02", "pass", "`forge summary a.csv b.csv` printed both totals"),
        row("S-03", "pass", "an empty file printed 'no rows' on the board")]


class Examples(unittest.TestCase):
    def test_the_approved_table_is_read_in_order(self):
        ids, refused = acceptance.approved_examples(STORY)
        self.assertEqual((ids, refused), (["S-01", "S-02", "S-03"], []))

    def test_a_story_without_examples_is_refused(self):
        text = "---\ntype: story\n---\n# Story\n\nNo table here.\n"
        ids, refused = acceptance.approved_examples(text)
        self.assertEqual(ids, [])
        self.assertTrue(refused)

    def test_a_duplicate_id_is_refused(self):
        text = STORY.replace("| S-03 |", "| S-01 |")
        _, refused = acceptance.approved_examples(text)
        self.assertTrue([r for r in refused if "more than once" in r], refused)


class Check(unittest.TestCase):
    def test_a_full_pack_passes_and_stays_within_the_visible_cap(self):
        r = acceptance.check(packed(GOOD))
        self.assertEqual(r["refused"], [], r["refused"])
        self.assertEqual((r["verdict"], r["failed"]), ("PASS", []))
        self.assertLessEqual(r["visible_lines"], acceptance.VISIBLE_CAP)

    def test_a_failing_example_fails_the_verdict_and_is_named(self):
        rows = [GOOD[0], row("S-02", "fail", "only the first total printed", "the second file was ignored"), GOOD[2]]
        text = packed(rows)
        r = acceptance.check(text)
        self.assertEqual(r["refused"], [], r["refused"])
        self.assertEqual(r["verdict"], "FAIL")
        self.assertEqual(r["failed"], ["S-02"])
        self.assertIn("S-02 fails", text)
        self.assertIn("> - Failing: S-02", text)

    def test_a_missing_example_is_refused(self):
        r = acceptance.check(packed([GOOD[0], GOOD[1]]))
        self.assertTrue([x for x in r["refused"] if "S-03 is not in the pack" in x], r["refused"])

    def test_an_extra_row_is_refused(self):
        rows = GOOD + [row("S-99", "pass", "something else")]
        r = acceptance.check(packed(rows))
        self.assertTrue([x for x in r["refused"] if "S-99 is not an approved example" in x], r["refused"])

    def test_unit_test_evidence_is_refused(self):
        rows = [row("S-01", "pass", "pytest tests/test_csv.py passed"), GOOD[1], GOOD[2]]
        r = acceptance.check(packed(rows))
        self.assertTrue([x for x in r["refused"] if "not acceptance evidence" in x], r["refused"])

    def test_a_placeholder_evidence_is_refused(self):
        rows = [row("S-01", "pass", "<transcript>"), GOOD[1], GOOD[2]]
        r = acceptance.check(packed(rows))
        self.assertTrue([x for x in r["refused"] if "placeholder" in x], r["refused"])

    def test_a_placeholder_drift_line_is_refused(self):
        r = acceptance.check(packed(GOOD, drift="<drift>"))
        self.assertTrue([x for x in r["refused"] if "Spec drift" in x], r["refused"])

    def test_the_happy_path_must_be_approved(self):
        r = acceptance.check(packed(GOOD, happy=("S-99",)))
        self.assertTrue([x for x in r["refused"] if "not approved" in x], r["refused"])

    def test_one_or_two_error_paths_are_required(self):
        for err in ((), ("S-03", "S-01", "S-02")):
            r = acceptance.check(packed(GOOD, error=err))
            self.assertTrue([x for x in r["refused"] if "1 or 2 error paths" in x], (err, r["refused"]))

    def test_the_builder_may_not_write_the_pack(self):
        r = acceptance.check(packed(GOOD, by="builder tier 3"))
        self.assertTrue([x for x in r["refused"] if "never the builder" in x], r["refused"])

    def test_more_than_five_visible_lines_is_refused(self):
        block = acceptance.render(GOOD, ["S-01", "S-02"], ["S-03"], "none", "verifier", DAY,
                                  acceptance._example_digest(STORY), acceptance._tasks_digest(None))
        block = block.replace("> - Spec drift: none", "> - Extra one\n> - Extra two\n> - Spec drift: none")
        r = acceptance.check(acceptance._replace(STORY, block))
        self.assertTrue([x for x in r["refused"] if "visible part is 6" in x], r["refused"])

    def test_a_title_that_disagrees_with_the_rows_is_refused(self):
        text = packed(GOOD).replace("Acceptance pack: PASS", "Acceptance pack: FAIL")
        r = acceptance.check(text)
        self.assertTrue([x for x in r["refused"] if "title says FAIL" in x], r["refused"])

    def test_no_pack_at_all_is_refused(self):
        r = acceptance.check(STORY)
        self.assertTrue([x for x in r["refused"] if "no acceptance pack" in x], r["refused"])


class Record(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="acceptance-")
        self.vault = os.path.join(self.tmp, "vault")
        self.proj = os.path.join(self.vault, "Forge", "p")
        os.makedirs(self.proj)
        self.cfg_file = os.path.join(self.tmp, "config.toml")
        with open(self.cfg_file, "w") as f:
            f.write(f'[vault]\npath = "{self.vault}"\n')

    def write(self, name, text):
        with open(os.path.join(self.proj, name), "w") as f:
            f.write(text)

    def read(self, name):
        return open(os.path.join(self.proj, name)).read()

    def run_cli(self, *args, cfg=None):
        env = dict(os.environ, FORGE_CONFIG=cfg or self.cfg_file)
        return subprocess.run([sys.executable, os.path.join(BIN, "acceptance"), *args],
                              capture_output=True, text=True, env=env)

    def record(self, data, *extra, cfg=None):
        path = os.path.join(self.tmp, "pack.json")
        with open(path, "w") as f:
            json.dump(data, f)
        return self.run_cli("record", "--project", "p", "--story", "csv", "--input", path, *extra, cfg=cfg)

    def data(self, rows, happy=("S-01", "S-02"), error=("S-03",), drift="none", by="verifier"):
        return {"examples": rows, "happy": list(happy), "error": list(error), "drift": drift, "by": by}

    def test_record_writes_a_folded_pack_and_check_passes(self):
        self.write("Story-csv.md", STORY)
        self.write("T-001-one.md", task("T-001"))
        self.write("T-002-two.md", task("T-002"))
        r = self.record(self.data(GOOD))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("wrote the acceptance pack", r.stdout)
        text = self.read("Story-csv.md")
        self.assertIn(acceptance.BEGIN, text)
        self.assertIn("> [!check]- Acceptance pack: PASS", text)
        self.assertIn("| S-02 | pass |", text)
        c = self.run_cli("check", "--project", "p", "--story", "csv")
        self.assertEqual(c.returncode, 0, c.stdout)
        self.assertIn("ok: Story-csv's acceptance pack passes", c.stdout)

    def test_the_proof_a_combined_flow_failure_fails_the_story_and_names_the_example(self):
        self.write("Story-csv.md", STORY)
        self.write("T-001-one.md", task("T-001"))
        self.write("T-002-two.md", task("T-002"))
        rows = [GOOD[0], row("S-02", "fail", "only the first file's total printed", "the second file was ignored"), GOOD[2]]
        r = self.record(self.data(rows))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("wrote the acceptance pack", r.stdout)
        c = self.run_cli("check", "--project", "p", "--story", "csv")
        self.assertEqual(c.returncode, 1, c.stdout)
        self.assertIn("example: S-02 fail", c.stdout)
        self.assertIn("failing: S-02", c.stdout)
        self.assertIn("only the first file's total printed", c.stdout)
        self.assertIn("the second file was ignored", self.read("Story-csv.md"))
        self.assertIn("> - Failing: S-02", self.read("Story-csv.md"))

    def test_incomplete_story_is_refused_by_record_and_check(self):
        self.write("Story-csv.md", STORY)
        self.write("T-001-one.md", task("T-001", "done"))
        self.write("T-002-two.md", task("T-002", "doing"))
        r = self.record(self.data(GOOD))
        self.assertEqual(r.returncode, 1)
        self.assertIn("runs when the last Task is done", r.stdout)
        c = self.run_cli("check", "--project", "p", "--story", "csv")
        self.assertEqual(c.returncode, 1)
        self.assertIn("runs when the last Task is done", c.stdout)
        self.assertNotIn(acceptance.BEGIN, self.read("Story-csv.md"))

    def test_check_refuses_a_complete_story_without_a_pack(self):
        self.write("Story-csv.md", STORY)
        self.write("T-001-one.md", task("T-001"))
        c = self.run_cli("check", "--project", "p", "--story", "csv")
        self.assertEqual(c.returncode, 1)
        self.assertIn("no acceptance pack", c.stdout)

    def test_record_refuses_unit_test_evidence_and_writes_nothing(self):
        self.write("Story-csv.md", STORY)
        self.write("T-001-one.md", task("T-001"))
        rows = [row("S-01", "pass", "pytest tests/test_csv.py passed"), GOOD[1], GOOD[2]]
        r = self.record(self.data(rows))
        self.assertEqual(r.returncode, 1)
        self.assertIn("not acceptance evidence", r.stdout)
        self.assertNotIn(acceptance.BEGIN, self.read("Story-csv.md"))

    def test_record_refuses_the_builder_as_the_writer(self):
        self.write("Story-csv.md", STORY)
        self.write("T-001-one.md", task("T-001"))
        r = self.record(self.data(GOOD), "--by", "builder")
        self.assertEqual(r.returncode, 1)
        self.assertIn("never the builder", r.stdout)

    def test_record_replaces_the_pack_in_place(self):
        self.write("Story-csv.md", STORY)
        self.write("T-001-one.md", task("T-001"))
        self.assertEqual(self.record(self.data(GOOD)).returncode, 0)
        self.assertEqual(self.record(self.data(GOOD)).returncode, 0)
        self.assertEqual(self.read("Story-csv.md").count(acceptance.BEGIN), 1)

    def test_missing_story_and_unreadable_config_fail_closed(self):
        r = self.run_cli("check", "--project", "p", "--story", "ghost")
        self.assertEqual(r.returncode, 1)
        self.assertIn("no Story-ghost.md", r.stdout)
        self.write("Story-csv.md", STORY)
        c = self.run_cli("check", "--project", "p", "--story", "csv", cfg=os.path.join(self.tmp, "missing.toml"))
        self.assertEqual(c.returncode, 1)
        self.assertIn("cannot run the check", c.stdout)

    def test_a_task_in_the_tasks_folder_counts(self):
        self.write("Story-csv.md", STORY)
        os.makedirs(os.path.join(self.proj, "tasks"))
        with open(os.path.join(self.proj, "tasks", "T-001-one.md"), "w") as f:
            f.write(task("T-001"))
        c = self.run_cli("check", "--project", "p", "--story", "csv")
        self.assertIn("no acceptance pack", c.stdout)


class GuardedRecord(unittest.TestCase):
    """check-c6 major: `record`'s vault guard must hash the bytes it actually read, so a Story edit that lands between the
    read and the write is never clobbered and a Story deleted in that window is never recreated."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="acceptance-guard-")
        self.story = os.path.join(self.tmp, "Forge", "p", "Story-csv.md")
        os.makedirs(os.path.dirname(self.story))
        with open(self.story, "w") as f:
            f.write(STORY)
        with open(os.path.join(os.path.dirname(self.story), "T-001-one.md"), "w") as f:
            f.write(task("T-001"))
        self.cfg = {"vault": {"path": self.tmp, "forge_dir": "Forge"}}

    def data(self):
        return {"examples": GOOD, "happy": ["S-01", "S-02"], "error": ["S-03"], "drift": "none", "by": "verifier"}

    def record_with_edit_during(self, edit):
        real_check = acceptance.check

        def hooked(new, today=None, tasks=None):
            edit()
            return real_check(new, today, tasks=tasks)

        with mock.patch.object(acceptance, "check", hooked):
            return acceptance.record(self.cfg, "p", "csv", self.data())

    def test_a_story_edited_after_the_read_is_never_clobbered(self):
        def edit():
            with open(self.story, "a") as f:
                f.write("\nEdited in Obsidian while the verifier ran.\n")
        with self.assertRaises(vault.GuardConflict):
            self.record_with_edit_during(edit)
        after = open(self.story).read()
        self.assertIn("Edited in Obsidian", after)
        self.assertNotIn(acceptance.BEGIN, after)

    def test_a_story_deleted_after_the_read_is_never_recreated(self):
        def edit():
            os.remove(self.story)
        with self.assertRaises(vault.GuardConflict):
            self.record_with_edit_during(edit)
        self.assertFalse(os.path.exists(self.story))


class Binding(unittest.TestCase):
    """Astra round-2 major (stale pack): a PASS pack is bound to the approved examples' full text and to each Task's
    name, status and updated, so it cannot outlive the flow it verified. A missing or different binding is refused."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="acceptance-bound-")
        self.proj = os.path.join(self.tmp, "vault", "Forge", "p")
        os.makedirs(self.proj)
        self.cfg_file = os.path.join(self.tmp, "config.toml")
        with open(self.cfg_file, "w") as f:
            f.write(f'[vault]\npath = "{os.path.join(self.tmp, "vault")}"\n')
        self.write("Story-csv.md", STORY)
        self.write("T-001-one.md", self.task("T-001", "2026-11-29"))

    @staticmethod
    def task(name, updated, status="done"):
        return task(name, status).replace("project: p\n", "project: p\nupdated: %s\n" % updated)

    def write(self, name, text):
        with open(os.path.join(self.proj, name), "w") as f:
            f.write(text)

    def read(self, name):
        with open(os.path.join(self.proj, name)) as f:
            return f.read()

    def cli(self, *args):
        env = dict(os.environ, FORGE_CONFIG=self.cfg_file)
        return subprocess.run([sys.executable, os.path.join(BIN, "acceptance"), *args], capture_output=True, text=True, env=env)

    def record(self):
        path = os.path.join(self.tmp, "pack.json")
        with open(path, "w") as f:
            json.dump({"examples": GOOD, "happy": ["S-01", "S-02"], "error": ["S-03"], "drift": "none", "by": "verifier"}, f)
        r = self.cli("record", "--project", "p", "--story", "csv", "--input", path)
        self.assertEqual(r.returncode, 0, r.stdout)

    def check(self):
        return self.cli("check", "--project", "p", "--story", "csv")

    def test_a_pack_still_passes_when_nothing_changed(self):
        self.record()
        c = self.check()
        self.assertEqual(c.returncode, 0, c.stdout)
        self.assertIn("forge:bound", self.read("Story-csv.md"))

    def test_the_binding_is_invisible_and_inside_the_sentinels(self):
        self.record()
        text = self.read("Story-csv.md")
        start, end = text.index(acceptance.BEGIN), text.index(acceptance.END)
        self.assertTrue(start < text.index("forge:bound") < end)
        bound = [l for l in text.splitlines() if "forge:bound" in l]
        self.assertTrue(all(l.startswith("<!--") for l in bound), bound)

    def test_a_pack_goes_stale_when_the_story_gains_a_task(self):
        self.record()
        self.write("T-002-two.md", self.task("T-002", "2026-11-30"))
        c = self.check()
        self.assertEqual(c.returncode, 1, c.stdout)
        self.assertIn("Tasks changed", c.stdout)

    def test_a_pack_goes_stale_when_a_task_is_revised(self):
        self.record()
        self.write("T-001-one.md", self.task("T-001", "2026-12-01"))
        c = self.check()
        self.assertEqual(c.returncode, 1, c.stdout)
        self.assertIn("Tasks changed", c.stdout)

    def test_a_pack_goes_stale_when_a_task_status_changes(self):
        self.record()
        self.write("T-001-one.md", self.task("T-001", "2026-11-29", status="blocked"))
        c = self.check()
        self.assertEqual(c.returncode, 1, c.stdout)

    def test_a_pack_goes_stale_when_the_example_wording_changes(self):
        self.record()
        self.write("Story-csv.md", self.read("Story-csv.md").replace("then I see both totals", "then I see both totals in one table"))
        c = self.check()
        self.assertEqual(c.returncode, 1, c.stdout)
        self.assertIn("approved acceptance examples changed", c.stdout)

    def test_a_pack_with_no_binding_is_refused(self):
        self.record()
        text = "\n".join(l for l in self.read("Story-csv.md").splitlines() if "forge:bound" not in l) + "\n"
        self.write("Story-csv.md", text)
        c = self.check()
        self.assertEqual(c.returncode, 1, c.stdout)
        self.assertIn("not bound", c.stdout)

    def test_re_recording_after_a_change_binds_the_new_flow(self):
        self.record()
        self.write("T-002-two.md", self.task("T-002", "2026-11-30"))
        self.assertEqual(self.check().returncode, 1)
        self.record()
        self.assertEqual(self.check().returncode, 0)

    def test_check_with_a_binding_but_no_task_list_is_refused(self):
        self.record()
        r = acceptance.check(self.read("Story-csv.md"))
        self.assertTrue([x for x in r["refused"] if "Tasks changed" in x], r["refused"])


class StageOrder(unittest.TestCase):
    """Astra round-2 major (stage order): record and check refuse while any Task is not done, so the Story-level check must
    come after the step that records the last Task done, and before the next ticket."""

    def test_the_story_check_follows_the_step_that_records_the_last_task_done(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "stages", "5-validate.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        record_step = text.index("7. **Record.**")
        paragraph = text.index("**Story-level flow check (C6).**")
        self.assertLess(record_step, paragraph)
        self.assertLess(paragraph, text.index("8. **Next ticket.**"))
        self.assertIn("after step 7", text[paragraph:text.index("8. **Next ticket.**")])


if __name__ == "__main__":
    unittest.main()
