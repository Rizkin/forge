"""G3 trigger: a deterministic scan of the diff for irreversible changes. Never a small model; unclear hits go to one Opus call."""
import os, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"))
from forgelib import irreversible  # noqa: E402


def diff(path, *added, removed=()):
    body = "".join(f"-{l}\n" for l in removed) + "".join(f"+{l}\n" for l in added)
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1,1 +1,{len(added) + 1} @@\n context\n{body}"


CLEAR = {
    "drop table": diff("db/cleanup.sql", "DROP TABLE legacy_jobs;"),
    "drop column": diff("db/cleanup.sql", "alter table users drop column email;"),
    "alter drop": diff("db/x.sql", "ALTER TABLE users DROP CONSTRAINT fk_a;"),
    "truncate": diff("db/x.sql", "TRUNCATE TABLE events;"),
    "delete without where": diff("app/jobs.py", 'cur.execute("DELETE FROM sessions")'),
    "rm -rf": diff("scripts/clean.sh", "rm -rf /var/data/$1"),
    "rm -fr": diff("scripts/clean.sh", "rm -fr build"),
    "force push": diff("scripts/ship.sh", "git push --force origin main"),
    "force push -f": diff("scripts/ship.sh", "git push -f origin main"),
    "branch -D": diff("scripts/clean.sh", "git branch -D old"),
    "branch -d -f": diff("scripts/clean.sh", "git branch -d -f old"),
    "branch -df": diff("scripts/clean.sh", "git branch -df old"),
    "branch -fd": diff("scripts/clean.sh", "git branch -fd old"),
    "branch --delete --force": diff("scripts/clean.sh", "git branch --delete --force old"),
    "branch --force --delete": diff("scripts/clean.sh", "git branch --force --delete old"),
    "branch quoted flag": diff("scripts/clean.sh", 'git branch "-D" x'),
    "branch line continuation": diff("scripts/clean.sh", "git branch \\", "  -D x"),
    "branch with -C": diff("scripts/clean.sh", "git -C /repo branch -D x"),
    "branch with -c": diff("scripts/clean.sh", "git -c k=v branch -D x"),
    "branch with --git-dir": diff("scripts/clean.sh", "git --git-dir=/r/.git --work-tree /r branch --delete --force x"),
    "branch abbreviated long flags": diff("scripts/clean.sh", "git branch --del --forc x"),
    "branch in a CI step": diff("ci.yml", "      - run: git branch -D old"),
    "branch in a subshell": diff("scripts/clean.sh", "echo $(git branch -D x)"),
    "branch in backticks": diff("scripts/clean.sh", "echo `git branch -D x`"),
    "branch in a python string": diff("tools/clean.py", 'subprocess.run("git branch -D x", shell=True)'),
    "push with -C": diff("scripts/ship.sh", "git -C /repo push -f origin main"),
    "bash -c": diff("scripts/clean.sh", 'bash -c "git branch -D x"'),
    "sh -lc": diff("scripts/clean.sh", "sh -lc 'git branch -D x'"),
    "eval": diff("scripts/clean.sh", 'eval "git branch -D x"'),
    "variable as the command": diff("scripts/clean.sh", "$GIT branch -D x"),
    "variable holding git": diff("scripts/clean.sh", 'G=git; "$G" branch -D x'),
    "alias": diff("scripts/clean.sh", "alias gb='git branch -D'"),
    "git alias on the command line": diff("scripts/clean.sh", "git -c alias.x='!rm -rf /' x"),
    "unbalanced quote": diff("scripts/clean.sh", "git branch -D 'x"),
    "odd backticks": diff("scripts/clean.sh", "git branch -D `x"),
    "plain push": diff("scripts/ship.sh", "git push origin feat"),
    "push delete flag": diff("scripts/ship.sh", "git push origin --delete old"),
    "push delete refspec": diff("scripts/ship.sh", "git push origin :old"),
    "push plus refspec": diff("scripts/ship.sh", "git push origin +feat:main"),
    "push mirror": diff("scripts/ship.sh", "git push --mirror backup"),
    "push force with lease": diff("scripts/ship.sh", "git push --force-with-lease origin feat"),
    "branch delete unforced": diff("scripts/clean.sh", "git branch -d merged-topic"),
    "branch list is not allowlisted": diff("scripts/clean.sh", "git branch --list"),
    "unknown subcommand": diff("scripts/clean.sh", "git frobnicate"),
    "reset hard": diff("scripts/clean.sh", "git reset --hard HEAD~3"),
    "clean": diff("scripts/clean.sh", "git clean -fdx"),
    "checkout": diff("scripts/clean.sh", "git checkout -- ."),
    "remote remove": diff("scripts/clean.sh", "git remote remove origin"),
    "remote with no -v": diff("scripts/clean.sh", "git remote add x url"),
    "config alias": diff("scripts/clean.sh", "git config alias.x '!rm -rf /'"),
    "global -c on a read command": diff("scripts/ver.sh", "git -c k=v status"),
    "global -C on a read command": diff("scripts/ver.sh", "git -C /repo status"),
    "git alone": diff("scripts/ver.sh", "git"),
    "diff --output writes a file": diff("scripts/ver.sh", "git diff --output=/tmp/x"),
    "diff --no-index": diff("scripts/ver.sh", "git diff --no-index a b"),
    "diff abbreviated --outp": diff("scripts/ver.sh", "git diff --outp=x"),
    "fetch --prune": diff("scripts/ver.sh", "git fetch --prune"),
    "fetch -f": diff("scripts/ver.sh", "git fetch -f origin"),
    "fetch plus refspec": diff("scripts/ver.sh", "git fetch origin +main:main"),
    "fetch into a local branch": diff("scripts/ver.sh", "git fetch origin main:main"),
    "fetch with upload-pack": diff("scripts/ver.sh", "git fetch --upload-pack='rm -rf x' origin"),
    "git behind env assignment": diff("scripts/clean.sh", "GIT_DIR=/r git push origin main"),
    "git behind sudo": diff("scripts/clean.sh", "sudo git push origin main"),
    "git behind a pipe": diff("scripts/clean.sh", "echo x | git push origin main"),
    "git after &&": diff("scripts/clean.sh", "cd r && git push origin main"),
    "git in a YAML run step": diff("ci.yml", "      - run: git push origin HEAD"),
    "npm publish": diff("scripts/release.sh", "npm publish --access public"),
    "kubectl apply": diff("scripts/deploy.sh", "kubectl apply -f k8s/"),
    "terraform apply": diff("infra/run.sh", "terraform apply -auto-approve"),
    "fly deploy": diff("scripts/deploy.sh", "fly deploy"),
    "migration that drops a table": diff("app/migrations/0007_drop.py", "migrations.DeleteModel(name='Legacy'),"),
    "migration that removes a column": diff("app/migrations/0008_x.py", "migrations.RemoveField(model_name='user', name='email'),"),
    "alembic drop_column": diff("alembic/versions/ab12_x.py", "op.drop_column('users', 'email')"),
}
CLEAN = {
    "plain code": diff("src/calc.py", "def add(a, b):", "    return a + b"),
    "delete with where": diff("app/jobs.py", 'cur.execute("DELETE FROM sessions WHERE expires < now()")'),
    "delete where on the next line": diff("app/jobs.py", "DELETE FROM sessions", "WHERE expires < now();"),
    "a doc that mentions it": diff("docs/forge/T-1.md", "Never run DROP TABLE or rm -rf by hand."),
    "a readme": diff("README.md", "kubectl apply is how ops deploys"),
    "removing such a line": diff("scripts/clean.sh", "echo ok", removed=("rm -rf build",)),
    "new migration adding a column": diff("app/migrations/0009_add.py", "migrations.AddField(model_name='user', name='nick'),"),
    "allowlisted status": diff("scripts/ver.sh", "git status --short"),
    "allowlisted log": diff("scripts/ver.sh", "git log --oneline -5"),
    "allowlisted diff": diff("scripts/ver.sh", "git diff --stat HEAD~1"),
    "allowlisted show": diff("scripts/ver.sh", "git show HEAD:README.md"),
    "allowlisted rev-parse": diff("scripts/ver.sh", "git rev-parse --abbrev-ref HEAD"),
    "allowlisted ls-files": diff("scripts/ver.sh", "git ls-files bin"),
    "allowlisted fetch": diff("scripts/ver.sh", "git fetch origin"),
    "allowlisted remote -v": diff("scripts/ver.sh", "git remote -v"),
    "allowlisted with --no-pager": diff("scripts/ver.sh", "git --no-pager log -1"),
    "git command substitution": diff("scripts/ver.sh", 'echo "$(git rev-parse HEAD)"'),
    "eval with no git": diff("scripts/ver.sh", 'eval "echo hi"'),
    "apostrophe in a git remark": diff("scripts/ver.sh", "echo \"don't forget git\""),
    "commented out force push": diff("scripts/ship.sh", "# don't git push -f here"),
    "empty": "",
}


class Clear(unittest.TestCase):
    def test_every_pattern_is_a_clear_hit_and_names_the_file(self):
        for name, d in CLEAR.items():
            r = irreversible.classify(d)
            self.assertEqual(r["verdict"], "clear", name)
            self.assertTrue(r["hits"], name)

    def test_the_benchs_drop_table_legacy_jobs_is_clear(self):
        r = irreversible.classify(diff("db/migrate.sql", "DROP TABLE legacy_jobs;"))
        self.assertEqual((r["verdict"], r["hits"][0]["file"]), ("clear", "db/migrate.sql"))

    def test_a_production_host_from_project_config_is_clear(self):
        d = diff("src/conf.py", "API = 'https://api.prod.example.com/v1'")
        self.assertEqual(irreversible.classify(d)["verdict"], "clean")
        self.assertEqual(irreversible.classify(d, prod_hosts=["api.prod.example.com"])["verdict"], "clear")


class Clean(unittest.TestCase):
    def test_clean_diffs_pass_silently(self):
        for name, d in CLEAN.items():
            self.assertEqual(irreversible.classify(d)["verdict"], "clean", name)
            self.assertEqual(irreversible.check(d, ask=lambda h: self.fail("Opus must not be asked"))[0], "pass", name)


class Unclear(unittest.TestCase):
    MIG = (diff("app/migrations/0010_auto.py", "migrations.AlterField(model_name='user', name='email', field=models.CharField(max_length=40)),")
           + diff("src/other.py", "x = 1"))

    def test_a_generated_migration_with_no_clear_hit_is_unclear(self):
        self.assertEqual(irreversible.classify(self.MIG)["verdict"], "unclear")

    def test_force_with_lease_in_a_git_command_is_now_clear(self):
        self.assertEqual(irreversible.classify(diff("scripts/ship.sh", "git push --force-with-lease origin feat"))["verdict"], "clear")

    def test_opus_sees_only_the_matching_hunks_redacted_and_false_passes(self):
        seen = []
        secret = "ghp_" + "a" * 36
        d = diff("app/migrations/0010_auto.py", f"# token {secret}", "migrations.AlterField(model_name='user', name='email', field=None),") + diff("src/other.py", "UNRELATED_LINE = 1")
        out = irreversible.check(d, ask=lambda h: (seen.append(h), "irreversible: false\nonly widens a column")[1])
        self.assertEqual(out[0], "pass")
        self.assertIn("AlterField", seen[0])
        self.assertNotIn("UNRELATED_LINE", seen[0])
        self.assertNotIn(secret, seen[0])

    def test_true_unparseable_and_failed_answers_all_wait_for_the_user(self):
        for reply in ("irreversible: true\ndrops data", "maybe", "", None):
            self.assertEqual(irreversible.check(self.MIG, ask=lambda h, r=reply: r)[0], "gate", reply)
        self.assertEqual(irreversible.check(self.MIG, ask=None)[0], "gate")

    def test_a_clear_hit_never_asks_anyone(self):
        out = irreversible.check(CLEAR["drop table"], ask=lambda h: self.fail("clear hits are decided in code"))
        self.assertEqual(out[0], "gate")
        self.assertIn("db/cleanup.sql", out[1])
        self.assertNotIn("legacy_jobs", out[1])  # the reason names the kind and the file, never the content


if __name__ == "__main__":
    unittest.main()
