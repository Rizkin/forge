"""The UI's JavaScript (slice 3a): every file parses, the editor's pure logic behaves (under node), and the page loads its scripts in an order
that works. There is no build step and no browser in the suite; the screens themselves are checked by hand and reported at the STOP."""
import glob, os, re, shutil, subprocess, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
UI = os.path.join(HERE, "..", "ui")
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node is not installed")
class Scripts(unittest.TestCase):
    def test_every_script_parses(self):
        for path in sorted(glob.glob(os.path.join(UI, "*.js"))):
            r = subprocess.run([NODE, "--check", path], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, os.path.basename(path) + "\n" + r.stderr)

    def test_the_editors_pure_logic(self):
        r = subprocess.run([NODE, os.path.join(HERE, "orchlogic.test.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok"), r.stderr)


class Page(unittest.TestCase):
    def setUp(self):
        self.html = open(os.path.join(UI, "index.html")).read()

    def test_scripts_load_in_dependency_order_and_all_exist(self):
        srcs = re.findall(r'<script src="([^"]+)"', self.html)
        for s in srcs:
            self.assertTrue(os.path.isfile(os.path.join(UI, s)), s)
        order = {s: i for i, s in enumerate(srcs)}
        self.assertLess(order["app.js"], order["actions.js"])
        self.assertLess(order["actions.js"], order["orchlogic.js"])
        self.assertLess(order["orchlogic.js"], order["editor.js"])
        self.assertLess(order["editor.js"], order["rolesedit.js"])

    def test_the_dialogs_the_editors_use_are_in_the_page(self):
        for ident in ("confirm", "confirmTitle", "confirmText", "confirmYes", "confirmNo", "diffdlg", "diffTitle", "diffWarn", "diffBody", "diffLater", "diffDiscard", "diffApply", "notice"):
            self.assertIn(f'id="{ident}"', self.html, ident)

    def test_no_script_or_style_comes_from_another_host_and_nothing_is_inline(self):
        self.assertNotRegex(self.html, r'(?i)(src|href)="(https?:)?//')
        self.assertNotRegex(self.html, r"(?i)<script(?![^>]*\bsrc=)")

    def test_the_editor_scripts_only_reach_this_servers_endpoints(self):
        for name in ("editor.js", "rolesedit.js", "orchlogic.js"):
            text = open(os.path.join(UI, name)).read()
            self.assertNotRegex(text, r"https?://", name)
            self.assertNotIn("localStorage", text, name)  # browser storage holds only the palette, sound and DAG positions (G10)
            self.assertNotIn("innerHTML", text, name)  # note text never becomes markup
            self.assertNotIn("eval(", text, name)

    def test_every_endpoint_the_editors_call_exists_on_the_server(self):
        from forgelib import uiserver
        called = set()
        for name in ("editor.js", "rolesedit.js"):
            called |= set(re.findall(r"""['"](/api/[a-z/]+)""", open(os.path.join(UI, name)).read()))
        known = set(uiserver.POSTS) | {"/api/prompt", "/api/skills/search", "/api/skills/role", "/api/task/fields", "/api/roles", "/api/roles/decide"}
        self.assertTrue(called)
        self.assertEqual(called - known, set())


if __name__ == "__main__":
    unittest.main()
