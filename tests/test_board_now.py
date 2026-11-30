"""C3: the board's Now section. The template's own query text is run by node over a stub of the vault it queries (the pattern
tests/test_outcome.py uses for the outcome-review query)."""
import json, os, re, shutil, subprocess, tempfile, unittest, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
from forgelib import views

NODE = shutil.which("node")
BOARD = os.path.join(HERE, "..", "templates", "board.md")


def task(tid, status, **fm):
    p = {"type": "task", "id": tid, "status": status}
    p.update(fm)
    p["file"] = {"path": f"/v/{tid}.md", "link": f"[[{tid}]]", "folder": "Forge/p", "name": tid}
    return p


class Template(unittest.TestCase):
    def test_now_is_the_first_section_under_version_4(self):
        text = open(BOARD).read()
        self.assertIn("template_version: 4", text)
        heads = re.findall(r"^## (.+)$", text, re.M)
        self.assertEqual(heads[0], "Now", heads)
        self.assertIn("Summary", heads)

    def test_an_older_board_is_upgraded_to_carry_the_now_section(self):
        tmp = tempfile.mkdtemp(prefix="board-now-")
        proj = os.path.join(tmp, "Forge", "p")
        os.makedirs(proj)
        with open(os.path.join(proj, "_board.md"), "w") as f:
            f.write("---\ntype: board\nproject: p\ntemplate_version: 3\n---\n# p board\n")
        done = views.refresh({"vault": {"path": tmp}}, "p")
        self.assertIn("p/_board.md", done)
        board = open(os.path.join(proj, "_board.md")).read()
        self.assertIn("## Now", board)
        self.assertIn("template_version: 4", board)

    def test_a_current_board_is_left_alone(self):
        tmp = tempfile.mkdtemp(prefix="board-now-")
        proj = os.path.join(tmp, "Forge", "p")
        os.makedirs(proj)
        with open(os.path.join(proj, "_board.md"), "w") as f:
            f.write("---\ntype: board\nproject: p\ntemplate_version: 4\n---\n# p board (hand-edited)\n")
        self.assertNotIn("p/_board.md", views.refresh({"vault": {"path": tmp}}, "p"))
        self.assertIn("hand-edited", open(os.path.join(proj, "_board.md")).read())


@unittest.skipUnless(NODE, "node is not installed")
class NowQuery(unittest.TestCase):
    def run_query(self, pages):
        block = re.search(r"## Now\n.*?```dataviewjs\n(.*?)\n```", open(BOARD).read(), re.S).group(1).replace("PROJECT", "p")
        stub = ("const notes = " + json.dumps(pages) + ";\n"
                "const wrap = (xs) => ({ values: xs, length: xs.length, where: (fn) => wrap(xs.filter(fn)),\n"
                "  sort: (fn) => wrap([...xs].sort((a, b) => String(fn(a)).localeCompare(String(fn(b))))), map: (fn) => wrap(xs.map(fn)) });\n"
                "const dv = { pages: () => wrap(notes), list: (xs) => { for (const x of xs) console.log(x); }, paragraph: (s) => console.log(s) };\n"
                "async function main() {\n" + block + "\n}\nmain();\n")
        d = tempfile.mkdtemp(prefix="now-js-")
        path = os.path.join(d, "q.js")
        with open(path, "w") as f:
            f.write(stub)
        return subprocess.run([NODE, path], capture_output=True, text=True, timeout=60)

    def test_an_active_task_at_half_a_budget_shows_its_line(self):
        r = self.run_query([task("T-1", "doing", stage=4, budget_used="2/3 attempts, 31/60 min, $2.10/$6.00", elapsed_min=31,
                                 last_event="build attempt 2 failed: test_x · AssertionError: boom"),
                            task("T-2", "todo"), task("T-3", "done", budget_used="1/3 attempts")])
        self.assertEqual(r.returncode, 0, r.stderr)
        line = next(l for l in r.stdout.splitlines() if "T-1" in l)
        for want in ("stage 4", "2/3 attempts, 31/60 min, $2.10/$6.00", "31 min", "build attempt 2 failed: test_x"):
            self.assertIn(want, line)
        self.assertNotIn("BLOCKED", line)
        self.assertNotIn("T-2", r.stdout)
        self.assertNotIn("T-3", r.stdout)

    def test_a_task_waiting_for_the_po_says_blocked_needs_your_decision(self):
        r = self.run_query([task("T-4", "blocked", needs_user=True, stage=4, budget_used="3/3 attempts, 40/60 min, $4.00/$6.00", elapsed_min=40,
                                 last_event="budget: BUDGET STOP (the same error 2 times)", blocked_reason="HARD: BUDGET STOP")])
        self.assertEqual(r.returncode, 0, r.stderr)
        line = next(l for l in r.stdout.splitlines() if "T-4" in l)
        self.assertIn("BLOCKED: needs your decision", line)

    def test_a_blocked_task_that_only_waits_on_another_task_is_not_called_a_po_decision(self):
        r = self.run_query([task("T-5", "blocked", blocked_by=["T-1"])])
        self.assertEqual(r.returncode, 0, r.stderr)
        line = next(l for l in r.stdout.splitlines() if "T-5" in l)
        self.assertNotIn("needs your decision", line)

    def test_a_task_with_none_of_the_new_fields_shows_blanks_not_an_error(self):
        r = self.run_query([task("T-6", "doing")])
        self.assertEqual(r.returncode, 0, r.stderr)
        line = next(l for l in r.stdout.splitlines() if "T-6" in l)
        self.assertNotIn("undefined", line)
        self.assertNotIn("null", line)
        self.assertNotIn("NaN", line)

    def test_nothing_active_says_so(self):
        r = self.run_query([task("T-7", "done"), task("T-8", "todo")])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Nothing is running", r.stdout)


if __name__ == "__main__":
    unittest.main()
