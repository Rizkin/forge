"""C12 live-path fixes: forge runs from any checkout. The skill commands and the prerequisites registry resolve the
forge repo instead of naming the live install, and transcript ROOT reads FORGE_TRANSCRIPTS (default unchanged)."""
import os, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, "..")
BIN = os.path.join(REPO, "bin")
sys.path.insert(0, BIN)
from forgelib import transcript  # noqa: E402

LIVE_PATH_DOCS = ("commands/forge-setup/SKILL.md", "commands/forge-review/SKILL.md", "commands/forge-sync/SKILL.md",
                  "reference/prerequisites.toml")


class TranscriptRoot(unittest.TestCase):
    def child_root(self, env):
        code = (f"import os, sys\nsys.path.insert(0, {BIN!r})\n"
                "from forgelib import transcript\n"
                "print(transcript.ROOT)")
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_forge_transcripts_env_overrides_root(self):
        self.assertEqual(self.child_root(dict(os.environ, FORGE_TRANSCRIPTS="/scratch/transcripts")),
                         "/scratch/transcripts")

    def test_default_root_is_unchanged(self):
        env = {k: v for k, v in os.environ.items() if k != "FORGE_TRANSCRIPTS"}
        self.assertEqual(self.child_root(env), os.path.expanduser("~/.claude/projects"))

    def test_files_read_the_root(self):
        d = tempfile.mkdtemp(prefix="forge-transcripts-")
        os.makedirs(os.path.join(d, "proj"))
        with open(os.path.join(d, "proj", "sess-1.jsonl"), "w") as f:
            f.write("{}\n")
        with mock.patch.object(transcript, "ROOT", d):
            main, subs = transcript.files("sess-1")
        self.assertEqual([os.path.basename(p) for p in main], ["sess-1.jsonl"])
        self.assertEqual(subs, [])


class NoHardcodedLivePaths(unittest.TestCase):
    def test_skill_commands_and_the_registry_never_name_the_live_install(self):
        for rel in LIVE_PATH_DOCS:
            with open(os.path.join(REPO, rel)) as f:
                self.assertNotIn("~/.claude/skills/forge", f.read(), rel)


if __name__ == "__main__":
    unittest.main()
