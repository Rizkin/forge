import datetime, json, os, re, shutil, subprocess, sys, tempfile, unittest
BIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin")
sys.path.insert(0, BIN)
from forgelib import outcome, vault, views

DAY = datetime.date(2026, 11, 30)
NODE = shutil.which("node")
BOARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "templates", "board.md")


def epic(review="2026-11-01", fm=()):
    """A done Epic note; review None leaves the brief out (a bug-fix Epic that skipped Shape)."""
    brief = ["", "## Brief", "- Outcome: I see a CSV summary.", f"- Review date: {review}"] if review is not None else []
    fm = [f"{k}: {v}" for k, v in fm]
    return "\n".join(["---", "type: epic", "status: done", *fm, "---", "# Epic: CSV summary", *brief]) + "\n"


def recorded(verdict="achieved", on="2026-11-28", findings="[]"):
    return epic(fm=(("outcome", verdict), ("reviewed_on", on), ("outcome_findings", findings)))


class DueDate(unittest.TestCase):
    def test_a_past_or_current_review_date_is_due(self):
        self.assertEqual(outcome.due_date(epic(), DAY), datetime.date(2026, 11, 1))
        self.assertEqual(outcome.due_date(epic(review="2026-11-30"), DAY), DAY)

    def test_a_future_date_a_template_date_or_no_brief_is_not_due(self):
        self.assertIsNone(outcome.due_date(epic(review="2026-12-15"), DAY))
        self.assertIsNone(outcome.due_date(epic(review="<YYYY-MM-DD, when to check the outcome>"), DAY))
        self.assertIsNone(outcome.due_date(epic(review=None), DAY))

    def test_a_recorded_verdict_or_an_opt_out_clears_the_due(self):
        self.assertIsNone(outcome.due_date(recorded(), DAY))
        self.assertIsNone(outcome.due_date(epic(fm=(("outcome_review", "false"),)), DAY))


class Check(unittest.TestCase):
    def test_a_full_achieved_record_passes_with_an_empty_findings_list(self):
        r = outcome.check(recorded(), DAY)
        self.assertEqual(r["refused"], [])
        self.assertEqual((r["verdict"], r["findings"]), ("achieved", []))

    def test_adjust_passes_with_a_classified_finding(self):
        r = outcome.check(recorded("adjust", findings='["design gap: the summary is per-file, callers total whole folders"]'), DAY)
        self.assertEqual(r["refused"], [], r["refused"])
        self.assertEqual(r["findings"], ["design gap: the summary is per-file, callers total whole folders"])

    def test_adjust_and_stop_need_at_least_one_finding(self):
        for v in ("adjust", "stop"):
            r = outcome.check(recorded(v), DAY)
            self.assertTrue([x for x in r["refused"] if "needs at least one finding" in x], v)

    def test_nothing_recorded_is_refused_on_every_field(self):
        r = outcome.check(epic(), DAY)
        self.assertEqual(len(r["refused"]), 3, r["refused"])

    def test_placeholders_and_unknown_classes_are_refused(self):
        r = outcome.check(recorded("achieved", findings='["bug: crashes on empty CSV", "defect: <what broke>"]'), DAY)
        self.assertEqual(len(r["refused"]), 2, r["refused"])
        self.assertEqual(r["findings"], [])

    def test_a_future_review_date_is_refused_and_a_block_list_reads(self):
        r = outcome.check(recorded(on="2026-12-01"), DAY)
        self.assertIn("in the future", r["refused"][0])
        note = "---\ntype: epic\nstatus: done\noutcome: stop\nreviewed_on: 2026-11-28\noutcome_findings:\n  - \"wrong assumption: nobody prints CSVs by hand\"\n---\n# Epic\n"
        r = outcome.check(note, DAY)
        self.assertEqual(r["refused"], [], r["refused"])
        self.assertEqual((r["verdict"], r["findings"]), ("stop", ["wrong assumption: nobody prints CSVs by hand"]))


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="outcome-")
        self.proj = os.path.join(self.tmp, "vault", "Forge", "p")
        os.makedirs(self.proj)
        self.cfg_file = os.path.join(self.tmp, "config.toml")
        with open(self.cfg_file, "w") as f:
            f.write(f'[vault]\npath = "{os.path.join(self.tmp, "vault")}"\n')
        self.cfg = {"vault": {"path": os.path.join(self.tmp, "vault")}}

    def write(self, name, text):
        with open(os.path.join(self.proj, name), "w") as f:
            f.write(text)

    def run_cli(self, *args, cfg=None):
        env = dict(os.environ, FORGE_CONFIG=cfg or self.cfg_file)
        return subprocess.run([sys.executable, os.path.join(BIN, "outcome"), *args], capture_output=True, text=True, env=env)

    def test_an_epic_past_its_review_date_is_due_and_only_that_one(self):
        self.write("Epic-csv.md", epic())
        self.write("Epic-new.md", epic(review="2026-12-15"))
        self.write("Epic-done.md", recorded())
        self.write("Epic-out.md", epic(fm=(("outcome_review", "false"),)))
        self.write("Epic-bug.md", epic(review=None))
        r = self.run_cli("due", "--project", "p")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("outcome review due: Epic-csv (review date 2026-11-01)", r.stdout)
        for slug in ("new", "done", "out", "bug"):
            self.assertNotIn(f"Epic-{slug}", r.stdout, slug)

    def test_nothing_due_exits_zero(self):
        r = self.run_cli("due", "--project", "p")
        self.assertEqual((r.returncode, "no outcome review due" in r.stdout), (0, True), r.stdout)

    def test_due_scopes_to_one_epic(self):
        self.write("Epic-csv.md", epic())
        self.write("Epic-new.md", epic(review="2026-12-15"))
        r = self.run_cli("due", "--project", "p", "--epic", "csv")
        self.assertEqual(r.returncode, 1)
        self.assertIn("outcome review due: Epic-csv", r.stdout)
        r = self.run_cli("due", "--project", "p", "--epic", "new")
        self.assertEqual((r.returncode, "no outcome review due for Epic-new" in r.stdout), (0, True), r.stdout)
        r = self.run_cli("due", "--project", "p", "--epic", "nope")
        self.assertEqual((r.returncode, "no Epic-nope.md" in r.stdout), (1, True), r.stdout)

    def test_a_project_can_turn_reviews_off(self):
        with open(self.cfg_file, "a") as f:
            f.write("\n[projects.p]\noutcome_review = false\n")
        self.write("Epic-csv.md", epic())
        r = self.run_cli("due", "--project", "p")
        self.assertEqual((r.returncode, "off for this project" in r.stdout), (0, True), r.stdout)
        self.assertNotIn("outcome review due", r.stdout)

    def test_a_setting_it_cannot_parse_a_vault_it_cannot_read_or_a_bad_name_fail_closed(self):
        with open(self.cfg_file, "a") as f:
            f.write('\n[projects.p]\noutcome_review = "off"\n')
        self.write("Epic-csv.md", epic())
        r = self.run_cli("due", "--project", "p")
        self.assertEqual(r.returncode, 1)
        self.assertIn("outcome_review must be on (true) or off (false)", r.stdout)
        self.assertNotIn("outcome review due", r.stdout)
        r = self.run_cli("due", "--project", "gone")
        self.assertEqual((r.returncode, "cannot read Forge/gone" in r.stdout), (1, True), r.stdout)
        r = self.run_cli("due", "--project", "..")
        self.assertEqual((r.returncode, "bad project name" in r.stdout), (1, True), r.stdout)
        r = self.run_cli("due", "--project", "p", cfg=os.path.join(self.tmp, "missing.toml"))
        self.assertEqual((r.returncode, "cannot run the check" in r.stdout), (1, True), r.stdout)

    def test_check_passes_a_recorded_review_and_refuses_a_missing_or_bad_one(self):
        self.write("Epic-csv.md", recorded("adjust", findings='["scope gap: no way to schedule the export"]'))
        r = self.run_cli("check", "--project", "p", "--epic", "csv")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("verdict: adjust (reviewed_on 2026-11-28)", r.stdout)
        self.assertIn("finding: scope gap: no way to schedule the export", r.stdout)
        self.write("Epic-none.md", epic())
        r = self.run_cli("check", "--project", "p", "--epic", "none")
        self.assertEqual((r.returncode, "the outcome review is not recorded" in r.stdout), (1, True), r.stdout)
        r = self.run_cli("check", "--project", "p", "--epic", "missing")
        self.assertEqual((r.returncode, "no Epic-missing.md" in r.stdout), (1, True), r.stdout)
        r = self.run_cli("check", "--project", "p", "--epic", "a/b")
        self.assertEqual((r.returncode, "cannot run the check" in r.stdout), (1, True), r.stdout)


class Board(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="outcome-views-")
        self.proj = os.path.join(self.tmp, "Forge", "p")
        os.makedirs(self.proj)
        self.cfg = {"vault": {"path": self.tmp}}

    def test_views_upgrades_an_existing_board_so_it_can_show_the_due_line(self):
        with open(os.path.join(self.proj, "_board.md"), "w") as f:
            f.write("---\ntype: board\nproject: p\ntemplate_version: 2\n---\n# p board\n")
        done = views.refresh(self.cfg, "p")
        self.assertIn("p/_board.md", done, done)
        board = open(os.path.join(self.proj, "_board.md")).read()
        self.assertIn("outcome review due", board)
        self.assertIn("template_version: 4", board)
        self.assertIn('const P = "p"', board)

    def test_the_template_promises_the_due_line_under_the_version_it_upgrades_to(self):
        text = open(BOARD).read()
        self.assertIn("template_version: 4", text)
        self.assertIn("outcome review due", text)


@unittest.skipUnless(NODE, "node is not installed")
class BoardQuery(unittest.TestCase):
    """The acceptance example, executed: the template's own query text, run by node over a stub of the vault it queries, shows
    'outcome review due' for the past-dated Epic and for no other. The stub parses frontmatter the way real Dataview does: an
    unquoted YYYY-MM-DD value reaches the query as a date object whose String() carries the time, toISODate() the plain date."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="outcome-js-")
        self.proj = os.path.join(self.tmp, "Forge", "p")
        os.makedirs(self.proj)
        self.notes = {"due": epic(), "future": epic(review="2026-12-15"), "done": recorded(), "out": epic(fm=(("outcome_review", "false"),))}
        for slug, text in self.notes.items():
            with open(os.path.join(self.proj, f"Epic-{slug}.md"), "w") as f:
                f.write(text)

    def run_query(self):
        block = re.search(r"## Outcome reviews\n.*?```dataviewjs\n(.*?)\n```", open(BOARD).read(), re.S).group(1).replace("PROJECT", "p")
        pages = []
        for slug in self.notes:
            path = os.path.join(self.proj, f"Epic-{slug}.md")
            fm, _ = vault.split_note(open(path).read())
            p = dict(fm)
            p["type"] = "epic"
            p["file"] = {"path": path, "link": f"[[Epic-{slug}]]", "folder": "Forge/p", "name": f"Epic-{slug}"}
            pages.append(p)
        stub = ("const fs = require('fs');\n"
                "const notes = " + json.dumps(pages) + ";\n"
                "const asDateTime = (v) => typeof v === 'string' && /^\\d{4}-\\d{2}-\\d{2}$/.test(v)\n"
                "  ? { toISODate: () => v, toString: () => v + 'T00:00:00.000+00:00' } : v;\n"
                "for (const n of notes) for (const k in n) n[k] = asDateTime(n[k]);\n"
                "const dv = {\n"
                "  pages: () => ({ where: (fn) => ({ values: notes.filter(fn) }) }),\n"
                "  date: (s) => new Date(s === 'today' ? Date.now() : s + 'T00:00:00'),\n"
                "  io: { load: (p) => Promise.resolve(fs.readFileSync(p, 'utf8')) },\n"
                "  list: (xs) => { for (const x of xs) console.log(x); },\n"
                "  paragraph: (s) => console.log(s),\n"
                "};\n"
                "async function main() {\n" + block + "\n}\nmain();\n")
        path = os.path.join(self.tmp, "query.js")
        with open(path, "w") as f:
            f.write(stub)
        return subprocess.run([NODE, path], capture_output=True, text=True, timeout=60)

    def test_the_query_lists_only_the_past_dated_epic(self):
        r = self.run_query()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("**outcome review due**: [[Epic-due]] (review date 2026-11-01)", r.stdout)
        for slug in ("future", "done", "out"):
            self.assertNotIn(f"Epic-{slug}", r.stdout, slug)

    def test_the_query_says_so_when_nothing_is_due(self):
        for slug in self.notes:
            self.notes[slug] = recorded()
            with open(os.path.join(self.proj, f"Epic-{slug}.md"), "w") as f:
                f.write(self.notes[slug])
        r = self.run_query()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("No outcome review due.", r.stdout)


if __name__ == "__main__":
    unittest.main()
