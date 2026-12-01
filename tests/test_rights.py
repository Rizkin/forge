import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"))
from forgelib import rights


class Request(unittest.TestCase):
    def test_the_rule_itself_is_not_a_request(self):
        self.assertIsNone(rights.request(rights.RULE))
        self.assertIsNone(rights.request(rights.with_rule("build the thing")))

    def test_a_marked_line_is_a_request(self):
        self.assertEqual(rights.request("done.\n**CHANGE REQUEST:** add a median column"), "add a median column")
        self.assertEqual(rights.request("> CHANGE REQUEST: split the Task"), "split the Task")

    def test_the_last_request_wins_and_is_capped(self):
        text = "CHANGE REQUEST: first\nCHANGE REQUEST: " + "x" * 400
        self.assertEqual(rights.request(text), "x" * 300)

    def test_mid_line_and_empty_marks_are_not_requests(self):
        self.assertIsNone(rights.request("No CHANGE REQUEST: needed."))
        self.assertIsNone(rights.request("CHANGE REQUEST:   "))
        self.assertIsNone(rights.request(""))
        self.assertIsNone(rights.request(None))

    def test_a_filled_in_none_slot_is_not_a_request(self):
        for v in ("None", "none.", "**N/A**", "n/a", "- no change needed", "Nothing", "No changes needed.", "not applicable", "-"):
            self.assertIsNone(rights.request("all green\nCHANGE REQUEST: " + v), v)

    def test_a_real_request_before_a_null_one_still_counts(self):
        self.assertEqual(rights.request("CHANGE REQUEST: add a column\nCHANGE REQUEST: none"), "add a column")

    def test_a_request_that_starts_with_no_is_still_a_request(self):
        self.assertEqual(rights.request("CHANGE REQUEST: no --sep flag; E3 needs one"), "no --sep flag; E3 needs one")

    def test_with_rule_is_idempotent(self):
        once = rights.with_rule("p")
        self.assertEqual(rights.with_rule(once), once)

    def test_from_stderr_reads_the_hard_line(self):
        self.assertEqual(rights.from_stderr("noise\n" + rights.STDERR + "add a column\n"), "add a column")
        self.assertIsNone(rights.from_stderr("nothing here"))


if __name__ == "__main__":
    unittest.main()
