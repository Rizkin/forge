"""G-07 minor L04: the lessons check refuses long or code-like bullets."""
import os, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
from forgelib import local_llm as ll  # noqa: E402


class Lessons(unittest.TestCase):
    def test_a_short_bullet_passes(self):
        self.assertIs(ll.check_lessons("- run the check before the review"), True)

    def test_long_bullets_are_refused(self):
        self.assertNotEqual(ll.check_lessons("- " + "word " * 120), True)
        self.assertNotEqual(ll.check_lessons("\n".join("* " + "x" * 200 for _ in range(10))), True)

    def test_code_and_patch_text_are_refused(self):
        self.assertNotEqual(ll.check_lessons("- ```rm -rf /```"), True)
        self.assertNotEqual(ll.check_lessons("- diff --git a/x b/x"), True)
        self.assertNotEqual(ll.check_lessons("* @@ -1,2 +1,2 @@"), True)


if __name__ == "__main__":
    unittest.main()
