"""`## Pending change` sections: build, find, strip, put. A proposed Roles.md carries `## ` lines of its own inside the fence."""
import os, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"))
from forgelib import pending  # noqa: E402

NOTE = "---\ntype: roles\n---\n# Roles\n\n## R1\n- **Owns:** a\n\n## Pending (notes were busy when this was written)\n- C-09: doing.\n"


class Section(unittest.TestCase):
    def test_a_section_round_trips_its_kind_base_payload_and_diff(self):
        sec = pending.build("orchestration", "sha256:abc", '{"v": 1}', "-a\n+b", "2026-11-16T10:00Z")
        got = pending.find(pending.put(NOTE, sec))
        self.assertEqual((got["kind"], got["base"], got["at"], got["payload"], got["diff"]), ("orchestration", "sha256:abc", "2026-11-16T10:00Z", '{"v": 1}', "-a\n+b"))

    def test_no_section_finds_nothing_and_strip_changes_nothing(self):
        self.assertIsNone(pending.find(NOTE))
        self.assertEqual(pending.strip(NOTE), NOTE)

    def test_the_older_pending_list_is_not_a_pending_change(self):
        self.assertIsNone(pending.find(NOTE))
        out = pending.strip(pending.put(NOTE, pending.build("roles", "b", "x", "", "t")))
        self.assertIn("## Pending (notes were busy when this was written)\n- C-09: doing.", out)

    def test_a_payload_with_headings_and_fences_of_its_own_stays_inside_its_section(self):
        payload = "---\ntype: roles\n---\n## R1\n- **Owns:** a\n\n```\ncode\n```\n\n## R2\n- **Owns:** b\n"
        sec = pending.build("roles", "sha256:1", payload, "+## R2", "t")
        text = pending.put(NOTE, sec) + "\n## Later heading\nafter\n"
        got = pending.find(text)
        self.assertEqual(got["payload"], payload)
        stripped = pending.strip(text)
        self.assertNotIn("forge-pending", stripped)
        self.assertIn("## Later heading\nafter", stripped)
        self.assertNotIn("## R2", stripped)

    def test_put_replaces_an_earlier_section_so_there_is_only_one(self):
        once = pending.put(NOTE, pending.build("orchestration", "b1", "one", "", "t1"))
        twice = pending.put(once, pending.build("orchestration", "b2", "two", "", "t2"))
        self.assertEqual(twice.count(pending.HEADING), 1)
        self.assertEqual(pending.find(twice)["payload"], "two")

    def test_strip_restores_the_note_it_was_put_on(self):
        self.assertEqual(pending.strip(pending.put(NOTE, pending.build("roles", "b", "x", "", "t"))), NOTE)

    def test_a_marker_less_section_is_not_trusted(self):
        self.assertIsNone(pending.find(NOTE + "\n## Pending change\nsomething a person typed\n"))

    def test_unified_diff_names_what_changed(self):
        d = pending.unified("a\nb\n", "a\nc\n")
        self.assertIn("-b", d)
        self.assertIn("+c", d)


if __name__ == "__main__":
    unittest.main()
