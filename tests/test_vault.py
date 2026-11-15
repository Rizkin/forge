import hashlib, os, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
TEMPLATES = os.path.join(HERE, "..", "templates")
sys.path.insert(0, BIN)
from forgelib import common, vault  # noqa: E402

TMP = tempfile.mkdtemp(prefix="forge-vault-test-")


def put(path, text, binary=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if binary else "w") as f:
        f.write(text)
    return path


class Reader(unittest.TestCase):
    def test_task_template(self):
        fm, body = vault.read_note(os.path.join(TEMPLATES, "task.md"))
        self.assertEqual((fm["type"], fm["status"], fm["stage"], fm["tier"], fm["work_class"]), ("task", "todo", 4, 2, "production"))
        self.assertEqual((fm["story"], fm["epic"], fm["project"]), ("[[Story-SLUG]]", "[[Epic-SLUG]]", "PROJECT"))
        self.assertEqual((fm["pr"], fm["blocked_by"], fm["roles"], fm["skills"], fm["verify_skills"]), ("", [], [], [], []))
        self.assertTrue(body.lstrip().startswith("# T-NNN: TITLE"))

    def test_epic_story_and_roles_templates_parse(self):
        for name, typ in (("epic.md", "epic"), ("story.md", "story"), ("roles.md", "roles")):
            fm, body = vault.read_note(os.path.join(TEMPLATES, name))
            self.assertEqual(fm.get("type"), typ, name)
            self.assertTrue(body.strip(), name)

    def test_value_shapes(self):
        p = put(os.path.join(TMP, "a.md"), "\n".join([
            "---", "type: task", 'blocked_by: [C-05, C-06]', 'roles: ["Web crawler engineer", "DevOps, SRE"]',
            'skills: ["a/b:skills/x", "c/d:skills/y"]', 'blocked_reason: "HARD: Opus decided park"', "cost_usd: 8.69", "tokens_total: 7763427",
            "spend_warning: true", "needs_user: false", "work_class: production   # spike = a decision", 'note: "a # kept"', "pr:",
            "data_gate: ~/learning/compendium-data/gates/C-12.json", "updated: 2026-11-14", 'epic: "[[Epic-E1-ingestion]]"', "---", "# T", "body"]))
        fm, body = vault.read_note(p)
        self.assertEqual(fm["blocked_by"], ["C-05", "C-06"])
        self.assertEqual(fm["roles"], ["Web crawler engineer", "DevOps, SRE"])
        self.assertEqual(fm["skills"], ["a/b:skills/x", "c/d:skills/y"])
        self.assertEqual(fm["blocked_reason"], "HARD: Opus decided park")
        self.assertEqual((fm["cost_usd"], fm["tokens_total"], fm["spend_warning"], fm["needs_user"]), (8.69, 7763427, True, False))
        self.assertEqual(fm["work_class"], "production")
        self.assertEqual(fm["note"], "a # kept")
        self.assertEqual(fm["pr"], "")
        self.assertEqual(fm["data_gate"], "~/learning/compendium-data/gates/C-12.json")
        self.assertEqual(fm["updated"], "2026-11-14")
        self.assertEqual(vault.link_target(fm["epic"]), "Epic-E1-ingestion")
        self.assertEqual(body, "# T\nbody")

    def test_crlf_gives_the_same_result(self):
        text = "---\ntype: task\nblocked_by: [A-1]\n---\n# T-1: Title\nbody\n"
        a = put(os.path.join(TMP, "lf.md"), text)
        b = put(os.path.join(TMP, "crlf.md"), text.replace("\n", "\r\n").encode(), binary=True)
        self.assertEqual(vault.read_note(a), vault.read_note(b))

    def test_no_frontmatter(self):
        p = put(os.path.join(TMP, "n.md"), "# just a note\n")
        self.assertEqual(vault.read_note(p), ({}, "# just a note\n"))

    def test_unterminated_frontmatter_is_not_frontmatter(self):
        p = put(os.path.join(TMP, "u.md"), "---\ntype: task\nno end\n")
        self.assertEqual(vault.read_note(p)[0], {})

    def test_block_list(self):
        p = put(os.path.join(TMP, "bl.md"), "---\nblocked_by:\n  - C-1\n  - C-2\nstatus: todo\n---\nx\n")
        self.assertEqual(vault.read_note(p)[0], {"blocked_by": ["C-1", "C-2"], "status": "todo"})

    def test_title_is_the_first_heading(self):
        self.assertEqual(vault.title_of("\n**x**\n# C-12: Deep crawler\n## sub\n"), "C-12: Deep crawler")
        self.assertEqual(vault.title_of("no heading"), "")


class Listing(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(dir=TMP)
        self.cfg = {"vault": {"path": self.root, "forge_dir": "Forge"}}
        d = os.path.join(self.root, "Forge", "proj")
        put(os.path.join(d, "Epic-E1.md"), "---\ntype: epic\nstatus: todo\n---\n# Epic E1\n")
        put(os.path.join(d, "tasks", "C-01-a.md"), "---\ntype: task\nstatus: doing\ntier: 2\n---\n# C-01: A\nSECRET BODY TEXT\n")
        put(os.path.join(d, "T-002-b.md"), "---\ntype: task\nstatus: todo\n---\n# T-002: B\n")
        put(os.path.join(d, "readme.txt"), "x")
        put(os.path.join(self.root, "Forge", "other", "T-9.md"), "---\ntype: task\n---\n# other\n")
        self.d = d

    def test_lists_notes_of_one_project_including_tasks_folder(self):
        notes = vault.list_notes(self.cfg, "proj")
        self.assertEqual(sorted(n["rel"] for n in notes), ["Epic-E1.md", "T-002-b.md", "tasks/C-01-a.md"])
        by = {n["rel"]: n for n in notes}
        self.assertEqual(by["tasks/C-01-a.md"]["fm"]["status"], "doing")
        self.assertEqual(by["tasks/C-01-a.md"]["title"], "C-01: A")

    def test_listing_never_carries_note_bodies(self):
        notes = vault.list_notes(self.cfg, "proj")
        self.assertNotIn("SECRET BODY TEXT", repr(notes))

    def test_a_project_name_cannot_escape_the_forge_folder(self):
        self.assertEqual(vault.list_notes(self.cfg, "../other"), [])
        self.assertEqual(vault.list_notes(self.cfg, "missing"), [])

    def test_projects(self):
        self.assertEqual(vault.projects(self.cfg), ["other", "proj"])

    def test_cache_rereads_only_changed_files(self):
        vault.list_notes(self.cfg, "proj")
        before = vault.STATS["reads"]
        vault.list_notes(self.cfg, "proj")
        self.assertEqual(vault.STATS["reads"], before)
        p = os.path.join(self.d, "T-002-b.md")
        put(p, "---\ntype: task\nstatus: done\n---\n# T-002: B\n")
        os.utime(p, ns=(time.time_ns() + 5_000_000_000, time.time_ns() + 5_000_000_000))
        notes = {n["rel"]: n for n in vault.list_notes(self.cfg, "proj")}
        self.assertEqual(notes["T-002-b.md"]["fm"]["status"], "done")
        self.assertEqual(vault.STATS["reads"], before + 1)


class Guarded(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(dir=TMP)
        self.cfg = {"vault": {"path": self.root, "forge_dir": "Forge"}}
        self.path = put(os.path.join(self.root, "Forge", "p", "n.md"), "old\n")
        self.sha = hashlib.sha256(b"old\n").hexdigest()

    def test_writes_when_the_hash_matches(self):
        vault.vault_write_guarded(self.cfg, "p/n.md", "new\n", self.sha)
        self.assertEqual(open(self.path).read(), "new\n")

    def test_refuses_when_the_file_changed_since_it_was_read(self):
        put(self.path, "edited in Obsidian\n")
        with self.assertRaises(vault.GuardConflict):
            vault.vault_write_guarded(self.cfg, "p/n.md", "new\n", self.sha)
        self.assertEqual(open(self.path).read(), "edited in Obsidian\n")

    def test_new_file_needs_expect_none_and_refuses_an_existing_one(self):
        vault.vault_write_guarded(self.cfg, "p/new.md", "x\n", None)
        self.assertEqual(open(os.path.join(self.root, "Forge", "p", "new.md")).read(), "x\n")
        with self.assertRaises(vault.GuardConflict):
            vault.vault_write_guarded(self.cfg, "p/n.md", "x\n", None)

    def test_a_missing_file_with_an_expected_hash_is_a_conflict(self):
        with self.assertRaises(vault.GuardConflict):
            vault.vault_write_guarded(self.cfg, "p/gone.md", "x\n", self.sha)

    def test_keeps_crlf_line_endings_of_the_existing_file(self):
        put(self.path, b"a\r\nb\r\n", binary=True)
        sha = hashlib.sha256(b"a\r\nb\r\n").hexdigest()
        vault.vault_write_guarded(self.cfg, "p/n.md", "a\nc\n", sha)
        self.assertEqual(open(self.path, "rb").read(), b"a\r\nc\r\n")

    def test_the_vault_fence_still_applies(self):
        with self.assertRaises(PermissionError):
            vault.vault_write_guarded(self.cfg, "../outside.md", "x", None)

    def test_sha_helpers(self):
        self.assertEqual(vault.sha256_file(self.path), self.sha)
        self.assertEqual(vault.sha256_file(os.path.join(self.root, "nope")), None)


if __name__ == "__main__":
    unittest.main()
