import os, re, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
sys.path.insert(0, BIN)
from forgelib import common, gates, priorart  # noqa: E402

GH, NPM, SAAS = "https://github.com/acme/notes", "https://www.npmjs.com/package/notes", "https://notes.example.com"


BRIEF = {
    "Outcome": "I can find any note I wrote in under five seconds",
    "User and trigger": "me, when I remember a note but not where it is",
    "Success measure": "I used it 5 times in a week and found the note each time",
    "Constraints": "hosting: none, runs locally; cost: $0; privacy: notes never leave the machine; latency: under 1 s; irreversible: none",
    "Exclusions": "sync, sharing, editing",
    "Risks": "1. the index goes stale; 2. big vaults are slow; 3. odd encodings",
    "Appetite": "time: 2 days; cost: $5",
    "Review date": "2026-12-30",
}


def brief_section(fields=None):
    fields = BRIEF if fields is None else fields
    return "\n".join(["## Brief", *(f"- {k}: {v}" for k, v in fields.items())])


def epic(caps='["note storage"]', skill="false", rows=None, extra_fm="", extra_body="", brief=None):
    rows = rows if rows is not None else [f"| note storage | reuse | {GH} | maintained, MIT, does all we need |"]
    fm = "\n".join(l for l in ["type: epic", f"capabilities: {caps}" if caps else "", f"skill_work: {skill}" if skill else "", extra_fm] if l)
    section = "\n".join(["## Prior art", "Searches: [[Prior-art]]", "| Capability | Decision | Evidence | Why |", "|---|---|---|---|", *rows])
    b = brief_section() if brief is None else brief
    return f"---\n{fm}\n---\n# Epic: notes\n\n{b}\n\n## Problem\nx\n\n{section}\n\n## Out of scope\n{extra_body}\n"


def note(cap="note storage", lines=None):
    lines = lines if lines is not None else [f"- github | query: notes app | {GH}", f"- registry | query: notes | {NPM}", f"- saas | query: hosted notes | {SAAS}"]
    return "\n".join([f"## {cap}", *lines]) + "\n"


def refused(e, n=None):
    return priorart.check(e, note() if n is None else n)["refused"]


def has(rs, *words):
    return any(all(w in r for w in words) for r in rs)


class Complete(unittest.TestCase):
    def test_a_complete_decision_passes(self):
        self.assertEqual(refused(epic()), [])

    def test_no_results_with_recorded_queries_supports_build(self):
        n = note(lines=["- github | query: notes app | no results", "- registry | query: notes | no results", "- saas | query: notes | no results"])
        self.assertEqual(refused(epic(rows=["| note storage | build | no results | nothing exists |"]), n), [])

    def test_skill_work_also_needs_a_skills_search(self):
        self.assertTrue(has(refused(epic(skill="true")), "no skills search"))
        n = note(lines=[f"- github | query: q | {GH}", f"- registry | query: q | {NPM}", f"- saas | query: q | {SAAS}", "- skills | query: q | no results"])
        self.assertEqual(refused(epic(skill="true"), n), [])

    def test_capability_names_match_case_insensitively(self):
        self.assertEqual(refused(epic(caps='["Note Storage"]')), [])


class Refused(unittest.TestCase):
    def test_no_section(self):
        self.assertTrue(has(refused("---\ncapabilities: [a]\nskill_work: false\n---\n# Epic\n"), "no '## Prior art' section"))

    def test_no_declared_capabilities(self):
        self.assertTrue(has(refused(epic(caps="")), "needs capabilities"))
        self.assertTrue(has(refused(epic(caps="[]")), "needs capabilities"))

    def test_skill_work_must_be_stated(self):
        self.assertTrue(has(refused(epic(skill="")), "skill_work"))

    def test_a_declared_capability_without_a_row(self):
        self.assertTrue(has(refused(epic(caps='["note storage", "sync"]')), "'sync' has no prior-art row"))

    def test_a_row_for_an_undeclared_capability(self):
        rows = [f"| note storage | reuse | {GH} | ok |", f"| sync | build | {GH} | ok |"]
        self.assertTrue(has(refused(epic(rows=rows)), "'sync' is not a declared capability"))

    def test_a_bad_decision(self):
        self.assertTrue(has(refused(epic(rows=[f"| note storage | maybe | {GH} | ok |"])), "build, buy, adapt or reuse"))

    def test_no_reason(self):
        self.assertTrue(has(refused(epic(rows=[f"| note storage | reuse | {GH} |  |"])), "no reason"))

    def test_evidence_without_links(self):
        self.assertTrue(has(refused(epic(rows=["| note storage | reuse | the acme one | ok |"])), "links or 'no results'"))

    def test_a_link_not_in_the_recorded_searches(self):
        self.assertTrue(has(refused(epic(rows=["| note storage | reuse | https://invented.example/x | ok |"])), "not in the recorded searches"))

    def test_no_results_when_the_searches_found_links(self):
        self.assertTrue(has(refused(epic(rows=["| note storage | build | no results | ok |"])), "found links"))

    def test_no_results_cannot_back_reuse(self):
        n = note(lines=["- github | query: q | no results", "- registry | query: q | no results", "- saas | query: q | no results"])
        self.assertTrue(has(refused(epic(rows=["| note storage | reuse | no results | ok |"]), n), "can only be build"))

    def test_a_missing_source_category(self):
        self.assertTrue(has(refused(epic(), note(lines=[f"- github | query: q | {GH}", f"- registry | query: q | {NPM}"])), "no saas search"))

    def test_no_prior_art_note(self):
        self.assertTrue(has(priorart.check(epic(), None)["refused"], "no Prior-art note"))

    def test_an_unreadable_search_line(self):
        self.assertTrue(has(refused(epic(), note(lines=[f"- github | query: q | {GH}", "github: looked around"])), "cannot read search line"))

    def test_a_result_that_is_not_links_or_a_status(self):
        self.assertTrue(has(refused(epic(), note(lines=["- github | query: q | found a few"])), "must be links"))

    def test_no_link_to_the_note(self):
        e = epic().replace("Searches: [[Prior-art]]\n", "")
        self.assertTrue(has(refused(e), "must link [[Prior-art]]"))

    def test_section_over_ten_lines(self):
        rows = [f"| note storage | reuse | {GH} | ok |"] + [f"| c{i} | build | no results | x |" for i in range(7)]
        self.assertTrue(has(refused(epic(rows=rows)), "the cap is 10"))

    def test_epic_over_forty_lines(self):
        self.assertTrue(has(refused(epic(extra_body="x\n" * 40)), "the cap is 40"))

    def test_a_duplicate_row(self):
        rows = [f"| note storage | reuse | {GH} | ok |"] * 2
        self.assertTrue(has(refused(epic(rows=rows)), "more than one prior-art row"))

    def test_a_row_with_the_wrong_cell_count(self):
        self.assertTrue(has(refused(epic(rows=[f"| note storage | reuse | {GH} |"])), "needs 4 cells"))


class FailedSearches(unittest.TestCase):
    FAILED = note(lines=["- github | query: q | failed: offline", f"- registry | query: q | {NPM}", f"- saas | query: q | {SAAS}"])

    def test_a_source_whose_searches_all_failed_blocks(self):
        r = priorart.check(epic(rows=[f"| note storage | reuse | {NPM} | ok |"]), self.FAILED)
        self.assertTrue(has(r["refused"], "every github search failed", "waives it at G1"))

    def test_the_user_s_waiver_lets_it_pass_and_is_reported(self):
        row = [f"| note storage | reuse | {NPM} | ok |"]
        entry = waiver_entry(priorart.check(epic(rows=row), self.FAILED), "note storage", "github")
        r = priorart.check(epic(rows=row, extra_fm=waivers(entry)), self.FAILED)
        self.assertEqual(r["refused"], [])
        self.assertTrue(has(r["waived"], "every github search failed", "offline, go ahead"))

    def test_a_retry_that_ran_clears_it(self):
        n = self.FAILED.replace("failed: offline", "failed: offline\n- github | query: q | no results")
        self.assertEqual(refused(epic(rows=[f"| note storage | reuse | {NPM} | ok |"]), n), [])

    def test_a_waiver_does_not_cover_a_search_never_run(self):
        e = epic(extra_fm='prior_art_waiver: "user ok"')
        self.assertTrue(has(refused(e, note(lines=[f"- github | query: q | {GH}"])), "no registry search"))


def waiver_entry(result, cap, source):
    m = next((re.search(rf'"({re.escape(cap)} \| {source} \| [0-9a-f]{{12}}) \|', r) for r in result["refused"] if re.search(rf'"{re.escape(cap)} \| {source} \|', r)), None)
    return m.group(1) if m else None


def waivers(*entries):
    return "prior_art_waivers:\n" + "\n".join(f'  - "{e} | 2026-11-30 user: offline, go ahead"' for e in entries)


class WaiverScope(unittest.TestCase):
    ROW = [f"| note storage | reuse | {NPM} | ok |"]
    TWO_FAILED = note(lines=["- github | query: q | failed: offline", f"- registry | query: q | {NPM}", "- saas | query: q | failed: offline"])
    LATER = FailedSearches.FAILED + "- github | query: retry | failed: timeout\n"

    def test_a_waiver_given_for_github_does_not_waive_saas(self):
        e = epic(rows=self.ROW, extra_fm='prior_art_waiver: "2026-11-30 user: github was offline, go ahead"')
        self.assertTrue(has(priorart.check(e, self.TWO_FAILED)["refused"], "every saas search failed"))

    def test_a_failure_recorded_after_the_waiver_needs_a_new_one(self):
        e = epic(rows=self.ROW, extra_fm='prior_art_waiver: "2026-11-30 user: offline, go ahead"')
        self.assertTrue(has(priorart.check(e, self.LATER)["refused"], "every github search failed"))

    def test_the_refusal_names_the_entry_and_that_entry_waives_only_its_capability_and_source(self):
        entry = waiver_entry(priorart.check(epic(rows=self.ROW), self.TWO_FAILED), "note storage", "github")
        self.assertIsNotNone(entry)
        r = priorart.check(epic(rows=self.ROW, extra_fm=waivers(entry)), self.TWO_FAILED)
        self.assertTrue(has(r["waived"], "every github search failed", "offline, go ahead"))
        self.assertTrue(has(r["refused"], "every saas search failed"))
        saas = waiver_entry(r, "note storage", "saas")
        self.assertEqual(priorart.check(epic(rows=self.ROW, extra_fm=waivers(entry, saas)), self.TWO_FAILED)["refused"], [])

    def test_a_waiver_does_not_carry_over_to_another_capability(self):
        caps = '["note storage", "sync"]'
        rows = self.ROW + [f"| sync | reuse | {NPM} | ok |"]
        n = FailedSearches.FAILED + note("sync", ["- github | query: q | failed: offline", f"- registry | query: q | {NPM}", f"- saas | query: q | {SAAS}"])
        entry = waiver_entry(priorart.check(epic(caps=caps, rows=rows), n), "note storage", "github")
        r = priorart.check(epic(caps=caps, rows=rows, extra_fm=waivers(entry)), n)
        self.assertTrue(has(r["refused"], "'sync': every github search failed"))
        self.assertFalse(has(r["refused"], "'note storage': every github search failed"))

    def test_a_later_failure_for_the_same_source_voids_the_entry(self):
        entry = waiver_entry(priorart.check(epic(rows=self.ROW), FailedSearches.FAILED), "note storage", "github")
        e = epic(rows=self.ROW, extra_fm=waivers(entry))
        self.assertEqual(priorart.check(e, FailedSearches.FAILED)["refused"], [])
        r = priorart.check(e, self.LATER)
        self.assertTrue(has(r["refused"], "every github search failed", "new waiver"))
        self.assertEqual(r["waived"], [])

    def test_a_malformed_entry_is_refused(self):
        e = epic(rows=self.ROW, extra_fm=waivers("note storage | github"))
        self.assertTrue(has(priorart.check(e, FailedSearches.FAILED)["refused"], "cannot read waiver"))


class Hash(unittest.TestCase):
    def test_edits_to_the_decision_the_note_or_the_waiver_change_the_hash(self):
        base = priorart.check(epic(), note())["hash"]
        self.assertNotEqual(base, priorart.check(epic(rows=[f"| note storage | adapt | {GH} | fork it |"]), note())["hash"])
        self.assertNotEqual(base, priorart.check(epic(), note() + f"- github | query: more | {GH}\n")["hash"])
        self.assertNotEqual(base, priorart.check(epic(extra_fm=waivers("note storage | github | 0123456789ab")), note())["hash"])

    def test_an_edit_to_the_brief_changes_the_hash(self):
        base = priorart.check(epic(), note())["hash"]
        self.assertNotEqual(base, priorart.check(epic(brief=brief_section(dict(BRIEF, Exclusions="sync"))), note())["hash"])

    def test_the_approval_field_and_other_sections_do_not(self):
        base = priorart.check(epic(), note())["hash"]
        self.assertEqual(base, priorart.check(epic(extra_fm="prior_art_approved: abc", extra_body="more"), note())["hash"])


class Brief(unittest.TestCase):
    """C8: G1 approves a brief with fixed fields; the G1 check refuses one that is missing, partial or still the template."""

    def b(self, **change):
        fields = dict(BRIEF)
        for k, v in change.items():
            k = k.replace("_", " ").capitalize()
            if v is None:
                fields.pop(k)
            else:
                fields[k] = v
        return refused(epic(brief=brief_section(fields)))

    def test_a_complete_brief_passes(self):
        self.assertEqual(refused(epic()), [])

    def test_no_brief_section_is_refused(self):
        self.assertTrue(has(refused(epic(brief="")), "no '## Brief' section"))

    def test_every_field_is_required(self):
        for k in BRIEF:
            fields = {x: v for x, v in BRIEF.items() if x != k}
            self.assertTrue(has(refused(epic(brief=brief_section(fields))), f"no '{k.lower()}' line"), k)

    def test_the_template_placeholder_is_not_a_value(self):
        self.assertTrue(has(self.b(outcome="<one user-visible sentence>"), "'outcome' is not filled in"))
        self.assertTrue(has(self.b(outcome=""), "'outcome' is not filled in"))

    def test_the_outcome_is_one_sentence(self):
        self.assertTrue(has(self.b(outcome="I find notes fast. It also syncs."), "one sentence"))

    def test_constraints_name_all_five_and_none_is_allowed(self):
        self.assertTrue(has(self.b(constraints="hosting: none; cost: $0"), "'privacy' is not filled in"))
        self.assertTrue(has(self.b(constraints="cheap and local"), "write it as hosting"))
        self.assertTrue(has(self.b(constraints="hosting: none; cost: <..>; privacy: none; latency: none; irreversible: none"), "'cost' is not filled in"))
        self.assertEqual(self.b(constraints="hosting: none; cost: none; privacy: none; latency: none; irreversible: none"), [])

    def test_one_to_three_risks(self):
        self.assertEqual(self.b(risks="1. the index goes stale"), [])
        self.assertEqual(self.b(risks="1. the index goes stale; 2. big vaults are slow"), [])
        self.assertEqual(self.b(risks="1. the index goes stale; 2. big vaults are slow; 3. odd encodings"), [])
        self.assertTrue(has(self.b(risks="it might be slow"), "1 to 3"))
        self.assertTrue(has(self.b(risks="1. stale; 2. slow; 3. odd; 4. nasty"), "1 to 3"))
        self.assertTrue(has(self.b(risks="1. stale; 3. odd"), "1 to 3"))
        self.assertTrue(has(self.b(risks="1. <..>; 2. <..>"), "1 to 3"))

    def test_appetite_has_time_and_cost(self):
        self.assertTrue(has(self.b(appetite="2 days"), "write it as time"))
        self.assertTrue(has(self.b(appetite="time: 2 days"), "'cost' is not filled in"))

    def test_the_review_date_is_a_real_date(self):
        self.assertTrue(has(self.b(review_date="next month"), "YYYY-MM-DD"))
        self.assertTrue(has(self.b(review_date="2026-02-30"), "YYYY-MM-DD"))

    def test_unknown_and_repeated_lines_are_refused(self):
        self.assertTrue(has(refused(epic(brief=brief_section() + "\n- Mood: good")), "cannot read line"))
        self.assertTrue(has(refused(epic(brief=brief_section() + "\n- Exclusions: more")), "more than once"))
        self.assertTrue(has(refused(epic(brief=brief_section() + "\nsome prose")), "cannot read line"))

    def test_the_template_brief_fails_the_check(self):
        with open(os.path.join(HERE, "..", "templates", "epic.md")) as f:
            self.assertTrue(has(priorart.check(f.read(), note())["refused"], "brief", "not filled in"))

    def test_a_build_is_refused_when_the_brief_changed_after_g1(self):
        from forgelib import common
        tmp = tempfile.mkdtemp(prefix="brief-")
        proj = os.path.join(tmp, "Forge", "p")
        os.makedirs(proj)
        cfg = {"vault": {"path": tmp, "forge_dir": "Forge"}}
        self.assertEqual(common.vault_forge(cfg), os.path.join(tmp, "Forge"))
        with open(os.path.join(proj, "Prior-art.md"), "w") as f:
            f.write(note())
        h = priorart.check(epic(), note())["hash"]
        with open(os.path.join(proj, "Epic-notes.md"), "w") as f:
            f.write(epic(extra_fm=f"prior_art_approved: {h}"))
        self.assertIsNone(priorart.gate_epic(cfg, "p", "notes"))
        with open(os.path.join(proj, "Epic-notes.md"), "w") as f:
            f.write(epic(extra_fm=f"prior_art_approved: {h}", brief=brief_section(dict(BRIEF, Appetite="time: 2 weeks; cost: $50"))))
        self.assertIn("changed since G1", priorart.gate_epic(cfg, "p", "notes"))


class EpicRefusal(unittest.TestCase):
    """C7 hard blocker: gates.epic_refusal fails closed. A config or vault read error refuses the build, and so does a Task note that
    cannot be found in a project that has an Epic which went through Shape (not `shape: skipped`, not `status: done`). Feature and
    Bug entries skip Shape, so a project whose Epics all skipped Shape, are done, or do not exist is not refused for a missing note."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="epicrefusal-")
        self.vault = os.path.join(self.tmp, "vault")
        self.proj = os.path.join(self.vault, "Forge", "p")
        os.makedirs(self.proj)
        self.cfg_file = os.path.join(self.tmp, "config.toml")
        self.write_cfg(self.vault)
        patcher = mock.patch.object(common, "CFG", self.cfg_file)  # epic_refusal loads the config itself
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_cfg(self, vault):
        with open(self.cfg_file, "w") as f:
            f.write(f'[vault]\npath = "{vault}"\nforge_dir = "Forge"\n')

    def write(self, name, text):
        with open(os.path.join(self.proj, name), "w") as f:
            f.write(text)

    def task_note(self, task, front=""):
        os.makedirs(os.path.join(self.proj, "tasks"), exist_ok=True)
        with open(os.path.join(self.proj, "tasks", task + "-x.md"), "w") as f:
            f.write(f"---\ntype: task\nstatus: todo\n{front}---\n# {task}\n")

    def refusal(self, project="p", task="T-9"):
        return gates.epic_refusal(project, task)

    def test_a_config_that_cannot_be_read_refuses(self):
        with mock.patch.object(common, "CFG", os.path.join(self.tmp, "missing.toml")):
            self.assertIn("G1 prior art", self.refusal())

    def test_a_config_without_a_vault_refuses(self):
        with open(self.cfg_file, "w") as f:
            f.write("[roles]\n")
        self.assertIn("G1 prior art", self.refusal())

    def test_a_vault_folder_that_is_not_there_refuses(self):
        self.write_cfg(os.path.join(self.tmp, "gone"))
        self.assertIn("G1 prior art", self.refusal())

    def test_a_project_folder_that_cannot_be_read_refuses(self):
        self.write("Epic-notes.md", "---\ntype: epic\nstatus: todo\n---\n# Epic: notes\n")
        os.chmod(self.proj, 0)
        self.addCleanup(os.chmod, self.proj, 0o755)
        self.assertIn("G1 prior art", self.refusal())

    def test_a_task_note_that_cannot_be_found_refuses_next_to_a_shape_epic(self):
        self.write("Epic-notes.md", "---\ntype: epic\nstatus: todo\n---\n# Epic: notes\n")
        r = self.refusal()
        self.assertIn("no Task note matches", r)
        self.assertIn("went through Shape", r)

    def test_a_note_that_cannot_be_read_refuses_next_to_a_shape_epic(self):
        self.write("Epic-notes.md", "---\ntype: epic\nstatus: todo\n---\n# Epic: notes\n")
        self.task_note("T-9")
        os.chmod(os.path.join(self.proj, "tasks", "T-9-x.md"), 0)
        self.addCleanup(os.chmod, os.path.join(self.proj, "tasks", "T-9-x.md"), 0o644)
        self.assertIn("no Task note matches", self.refusal())

    def test_epics_that_skipped_shape_or_are_done_do_not_refuse_a_missing_note(self):
        self.write("Epic-a.md", "---\ntype: epic\nstatus: todo\nshape: skipped\n---\n# Epic: a\n")
        self.write("Epic-b.md", "---\ntype: epic\nstatus: done\n---\n# Epic: b\n")
        self.assertIsNone(self.refusal())
        self.write("Epic-c.md", "---\ntype: epic\nstatus: todo\n---\n# Epic: c\n")
        self.assertIn("no Task note matches", self.refusal())

    def test_a_project_with_no_epics_or_no_folder_does_not_refuse_a_missing_note(self):
        self.assertIsNone(self.refusal())
        self.assertIsNone(gates.epic_refusal("nope", "T-9"))  # no such project folder: a bug fix in an untracked repo

    def test_a_note_without_an_epic_link_is_not_gated(self):
        self.task_note("T-9", "story: none\n")
        self.assertIsNone(self.refusal())

    def test_a_bad_project_name_refuses(self):
        self.assertIn("bad project name", gates.epic_refusal("../elsewhere", "T-9"))

    def test_a_found_note_still_runs_the_epic_gate(self):
        self.write("Prior-art.md", note())
        self.write("Epic-notes.md", epic())
        self.task_note("T-9", 'epic: "[[Epic-notes]]"\n')
        self.assertIn("Epic-notes", self.refusal())
        self.write("Epic-notes.md", epic(extra_fm=f"prior_art_approved: {priorart.check(epic(), note())['hash']}"))
        self.assertIsNone(self.refusal())

    def test_work_class_still_fails_open_to_production_on_a_broken_config(self):
        with mock.patch.object(common, "CFG", os.path.join(self.tmp, "missing.toml")):
            self.assertEqual(gates.work_class("p", "T-9"), "production")


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="priorart-")
        self.proj = os.path.join(self.tmp, "vault", "Forge", "p")
        os.makedirs(self.proj)
        self.cfg = os.path.join(self.tmp, "config.toml")
        with open(self.cfg, "w") as f:
            f.write(f'[vault]\npath = "{os.path.join(self.tmp, "vault")}"\n')

    def write(self, name, text):
        with open(os.path.join(self.proj, name), "w") as f:
            f.write(text)

    def run_check(self, *extra):
        env = dict(os.environ, FORGE_CONFIG=self.cfg)
        return subprocess.run([sys.executable, os.path.join(BIN, "priorart"), "check", "--project", "p", "--epic", "notes", *extra],
                              capture_output=True, text=True, env=env)

    def test_complete_prior_art_exits_0_with_the_hash(self):
        self.write("Epic-notes.md", epic())
        self.write("Prior-art.md", note())
        r = self.run_check()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("hash: " + priorart.check(epic(), note())["hash"], r.stdout)

    def test_missing_epic_or_refusal_exits_1(self):
        self.assertEqual(self.run_check().returncode, 1)
        self.write("Epic-notes.md", epic())
        r = self.run_check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("G1 cannot pass", r.stdout)

    def test_approved_needs_the_matching_hash(self):
        self.write("Prior-art.md", note())
        self.write("Epic-notes.md", epic())
        self.assertIn("G1 has not approved", self.run_check("--approved").stdout)
        h = priorart.check(epic(), note())["hash"]
        self.write("Epic-notes.md", epic(extra_fm=f"prior_art_approved: {h}"))
        self.assertEqual(self.run_check("--approved").returncode, 0)
        self.write("Prior-art.md", note() + f"- saas | query: later | {SAAS}\n")
        r = self.run_check("--approved")
        self.assertEqual(r.returncode, 1)
        self.assertIn("changed since G1", r.stdout)

    def test_unreadable_config_fails_closed(self):
        env = dict(os.environ, FORGE_CONFIG=os.path.join(self.tmp, "missing.toml"))
        r = subprocess.run([sys.executable, os.path.join(BIN, "priorart"), "check", "--project", "p", "--epic", "notes"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("cannot run the check", r.stdout)


def git(cwd, *args):
    subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True)


class G1InCode(unittest.TestCase):
    """The scripts that run anyway refuse an Epic whose prior art is missing, unapproved or changed since G1."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="priorart-g1-")
        self.vault = os.path.join(self.tmp, "vault")
        self.proj = os.path.join(self.vault, "Forge", "p")
        os.makedirs(os.path.join(self.proj, "tasks"))
        self.cfg = {"vault": {"path": self.vault, "forge_dir": "Forge"}}
        self.cfg_file = os.path.join(self.tmp, "config.toml")
        with open(self.cfg_file, "w") as f:
            f.write(f'[vault]\npath = "{self.vault}"\nforge_dir = "Forge"\n')
        self.env = dict(os.environ, FORGE_CONFIG=self.cfg_file, FORGE_STATE_DIR=os.path.join(self.tmp, "state"))
        for k in ("FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE", "FORGE_RALPH"):
            self.env.pop(k, None)
        self.write("Prior-art.md", note())

    def write(self, name, text):
        with open(os.path.join(self.proj, name), "w") as f:
            f.write(text)

    def unapproved(self):
        self.write("Epic-notes.md", epic())

    def approved(self):
        self.write("Epic-notes.md", epic(extra_fm=f"prior_art_approved: {priorart.check(epic(), note())['hash']}"))

    def orch(self, *args):
        return subprocess.run([sys.executable, os.path.join(BIN, "orchestration"), *args], env=self.env, capture_output=True, text=True)

    def test_the_g2_hash_is_refused_until_g1_approved_the_prior_art(self):
        self.unapproved()
        r = self.orch("hash", "--project", "p")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("Epic-notes", r.stdout)
        self.assertNotRegex(r.stdout, r"(?m)^[0-9a-f]{64}$")
        self.approved()
        self.assertEqual(self.orch("hash", "--project", "p").returncode, 0)

    def test_the_g2_hash_is_refused_when_the_prior_art_changed_after_g1(self):
        self.approved()
        self.write("Prior-art.md", note() + f"- saas | query: later | {SAAS}\n")
        r = self.orch("hash", "--project", "p")
        self.assertEqual(r.returncode, 1)
        self.assertIn("changed since G1", r.stdout)

    def test_the_g2_hash_is_refused_with_no_prior_art_at_all(self):
        self.write("Epic-notes.md", "---\ntype: epic\nstatus: todo\n---\n# Epic: notes\n")
        self.assertEqual(self.orch("hash", "--project", "p").returncode, 1)

    def test_an_epic_that_skipped_shape_and_a_done_epic_pass(self):
        self.write("Epic-notes.md", "---\ntype: epic\nstatus: todo\nshape: skipped\n---\n# Epic: notes\n")
        self.write("Epic-old.md", "---\ntype: epic\nstatus: done\n---\n# Epic: old\n")
        r = self.orch("hash", "--project", "p")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_a_project_with_no_epic_is_refused(self):
        self.assertEqual(self.orch("hash", "--project", "p").returncode, 1)

    def test_applying_a_pending_change_does_not_reset_approved_hash_over_unapproved_prior_art(self):
        import copy
        from forgelib import orchestration as orch, orchsave, render, vault
        self.approved()
        glob = orch.load("p", cfg=self.cfg)["levels"]["global"]
        text = orch.render_note("p", glob)
        text = render.set_frontmatter(text, {"approved_at": "2026-11-20T10:02Z", "approved_hash": orch.hash_field(glob)})
        self.write("Orchestration.md", text)
        path = os.path.join(self.proj, "Orchestration.md")
        desired = copy.deepcopy(orch.load("p", cfg=self.cfg)["merged"])
        desired["lanes"] = 2
        code, out = orchsave.save(self.cfg, {"project": "p", "level": "project", "desired": desired, "sha": vault.sha256_file(path)})
        self.assertTrue(out.get("pending"), out)
        self.unapproved()
        code, out = orchsave.decide(self.cfg, {"project": "p", "level": "project", "decision": "apply", "confirmed": True, "sha": vault.sha256_file(path)})
        self.assertNotEqual(code, 200, out)
        self.assertIn("prior art", out["error"])
        self.assertEqual(orch.load("p", cfg=self.cfg)["approved"]["approved_hash"], orch.hash_field(glob))

    def repo(self, task):
        root = tempfile.mkdtemp(dir=self.tmp)
        remote, wt = os.path.join(root, "remote.git"), os.path.join(root, "wt")
        git(root, "init", "-q", "--bare", remote)
        git(root, "clone", "-q", remote, wt)
        git(wt, "checkout", "-q", "-b", "forge/" + task)
        os.makedirs(os.path.join(wt, "docs", "forge"))
        with open(os.path.join(wt, "docs", "forge", task + ".md"), "w") as f:
            f.write("# doc\n")
        git(wt, "add", "-A")
        git(wt, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
        git(wt, "push", "-q", "-u", "origin", "forge/" + task)
        return wt

    def build(self, task):
        self.write(os.path.join("tasks", task + "-x.md"), f'---\ntype: task\nstatus: todo\nepic: "[[Epic-notes]]"\n---\n# T\n')
        return subprocess.run([sys.executable, os.path.join(BIN, "build"), "--tier", "1", "--worktree", self.repo(task), "--prompt", "x",
                               "--dry", "--project", "p", "--task", task], capture_output=True, text=True, env=self.env, timeout=90)

    def test_the_build_runner_refuses_a_task_whose_epic_prior_art_is_unapproved(self):
        self.unapproved()
        r = self.build("T-1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("prior art", r.stderr)
        self.assertIn("Epic-notes", r.stderr)

    def test_the_build_runner_refuses_a_task_whose_epic_is_missing(self):
        r = self.build("T-2")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Epic-notes", r.stderr)

    def test_the_build_runner_lets_an_approved_epic_through(self):
        self.approved()
        self.assertNotIn("prior art", self.build("T-3").stderr)

    def test_the_build_runner_refuses_a_config_it_cannot_read(self):
        r = subprocess.run([sys.executable, os.path.join(BIN, "build"), "--tier", "1", "--worktree", self.repo("T-4"), "--prompt", "x",
                            "--dry", "--project", "p", "--task", "T-4"], capture_output=True, text=True,
                           env=dict(self.env, FORGE_CONFIG=os.path.join(self.tmp, "missing.toml")), timeout=90)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("G1 prior art", r.stderr)

    def test_the_build_runner_refuses_a_task_note_it_cannot_find_next_to_a_shape_epic(self):
        self.unapproved()
        r = subprocess.run([sys.executable, os.path.join(BIN, "build"), "--tier", "1", "--worktree", self.repo("T-5"), "--prompt", "x",
                            "--dry", "--project", "p", "--task", "T-5"], capture_output=True, text=True, env=self.env, timeout=90)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no Task note matches", r.stderr)


if __name__ == "__main__":
    unittest.main()
