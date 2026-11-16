"""A script edited from a Windows tool loses its executable bit (reference/pitfalls: forge-roles-skills-handoff.md section 7, item 1). The scheduler
then fails every launch with PermissionError. Every file in bin/ that starts with a shebang must be executable, and git must record it as 100755."""
import os, subprocess, unittest

BIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin")


class ExecBits(unittest.TestCase):
    def scripts(self):
        for name in sorted(os.listdir(BIN)):
            path = os.path.join(BIN, name)
            if os.path.isfile(path):
                with open(path, "rb") as f:
                    if f.read(2) == b"#!":
                        yield name, path

    def test_every_shebang_script_in_bin_is_executable(self):
        bad = [n for n, p in self.scripts() if not os.access(p, os.X_OK)]
        self.assertEqual(bad, [], "chmod +x these")

    def test_git_records_them_as_executable(self):
        out = subprocess.run(["git", "-C", BIN, "ls-files", "-s", "."], capture_output=True, text=True).stdout
        if not out:
            self.skipTest("not a git checkout")
        modes = {line.split("\t")[1].split("/")[-1]: line.split()[0] for line in out.splitlines()}
        bad = [n for n, _ in self.scripts() if n in modes and modes[n] != "100755"]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
