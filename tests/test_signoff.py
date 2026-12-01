import datetime, os, subprocess, sys, tempfile, unittest
BIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin")
sys.path.insert(0, BIN)
from forgelib import signoff

DAY = datetime.date(2026, 11, 30)
RECEIPT = "## Sign-off\n- Signed off the CSV summary Epic: 6 of 7 examples pass on the real CLI; E7 waived (huge files, next Epic).\n"


def note(kind="epic", by="the product owner", on="2026-11-28", waived="[E7]", receipt=RECEIPT, extra=""):
    fm = [f"type: {kind}", "status: done"]
    if by is not None:
        fm.append(f"accepted_by: {by}")
    if on is not None:
        fm.append(f"accepted_on: {on}")
    if waived is not None:
        fm.append(f"waived: {waived}")
    if extra:
        fm.append(extra)
    return "---\n" + "\n".join(fm) + "\n---\n# Epic: CSV summary\n\nOutcome.\n\n" + (receipt or "")


class Check(unittest.TestCase):
    def test_a_full_sign_off_passes_with_its_receipt_and_waivers(self):
        r = signoff.check(note(), DAY)
        self.assertEqual(r["refused"], [])
        self.assertEqual(r["waived"], ["E7"])
        self.assertEqual(len(r["receipt"]), 1)

    def test_no_sign_off_at_all_is_refused_on_every_field(self):
        r = signoff.check(note(by=None, on=None, waived=None, receipt=None), DAY)
        self.assertEqual(len(r["refused"]), 4)

    def test_placeholders_do_not_count(self):
        r = signoff.check(note(by="<who>", on="<YYYY-MM-DD>", receipt="## Sign-off\n- <receipt>\n"), DAY)
        self.assertEqual(len(r["refused"]), 3, r["refused"])

    def test_a_future_date_is_refused(self):
        self.assertIn("in the future", signoff.check(note(on="2026-12-01"), DAY)["refused"][0])

    def test_an_empty_waiver_list_is_fine_but_junk_is_not(self):
        self.assertEqual(signoff.check(note(waived="[]"), DAY)["refused"], [])
        self.assertTrue(signoff.check(note(waived='["all of them, whatever"]'), DAY)["refused"])
        self.assertTrue(signoff.check(note(waived="E7"), DAY)["refused"])

    def test_the_receipt_is_at_most_three_lines(self):
        long = "## Sign-off\n" + "".join(f"- line {i}\n" for i in range(4))
        self.assertIn("cap is 3", signoff.check(note(receipt=long), DAY)["refused"][0])


class Gate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="signoff-")
        self.proj = os.path.join(self.tmp, "vault", "Forge", "p")
        os.makedirs(self.proj)
        self.cfg_file = os.path.join(self.tmp, "config.toml")
        with open(self.cfg_file, "w") as f:
            f.write(f'[vault]\npath = "{os.path.join(self.tmp, "vault")}"\n')
        self.cfg = {"vault": {"path": os.path.join(self.tmp, "vault")}}

    def write(self, name, text):
        with open(os.path.join(self.proj, name), "w") as f:
            f.write(text)

    def run_check(self, *extra, cfg=None):
        env = dict(os.environ, FORGE_CONFIG=cfg or self.cfg_file)
        return subprocess.run([sys.executable, os.path.join(BIN, "signoff"), "check", "--project", "p", "--epic", "csv", *extra],
                              capture_output=True, text=True, env=env)

    def test_a_finished_epic_without_sign_off_blocks_release(self):
        self.write("Epic-csv.md", note(by=None, on=None, waived=None, receipt=None))
        r = self.run_check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("G4 has not passed", r.stdout)

    def test_a_signed_epic_passes_and_prints_the_receipt(self):
        self.write("Epic-csv.md", note())
        r = self.run_check()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("receipt: - Signed off the CSV summary Epic", r.stdout)
        self.assertIn("waived: E7", r.stdout)

    def test_missing_epic_and_unreadable_config_fail_closed(self):
        self.assertEqual(self.run_check().returncode, 1)
        r = self.run_check(cfg=os.path.join(self.tmp, "missing.toml"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("cannot run the check", r.stdout)

    def test_per_story_sign_off_checks_that_story(self):
        self.write("Epic-csv.md", note(by=None, on=None, waived=None, receipt=None, extra="signoff: story"))
        self.assertIn("pass --story", signoff.gate(self.cfg, "p", "csv")[1]["refused"][0])
        self.write("Story-parse.md", note(kind="story", extra='epic: "[[Epic-csv]]"'))
        self.assertEqual(signoff.gate(self.cfg, "p", "csv", "parse")[1]["refused"], [])
        self.write("Story-other.md", note(kind="story", extra='epic: "[[Epic-other]]"'))
        self.assertIn("does not belong", signoff.gate(self.cfg, "p", "csv", "other")[1]["refused"][0])
        self.assertIn("no Story-nope.md", signoff.gate(self.cfg, "p", "csv", "nope")[1]["refused"][0])

    def test_story_flag_on_a_whole_epic_sign_off_is_refused(self):
        self.write("Epic-csv.md", note())
        self.assertIn("run without --story", signoff.gate(self.cfg, "p", "csv", "parse")[1]["refused"][0])

    def test_an_unknown_scope_is_refused(self):
        self.write("Epic-csv.md", note(extra="signoff: release"))
        self.assertIn("not epic or story", signoff.gate(self.cfg, "p", "csv")[1]["refused"][0])


if __name__ == "__main__":
    unittest.main()
