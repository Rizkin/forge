import json, os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
TMP = tempfile.mkdtemp(prefix="forge-review-test-")
os.environ["FORGE_STATE_DIR"] = os.path.join(TMP, "state")
for k in ("FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE", "FORGE_RALPH"):
    os.environ.pop(k, None)
sys.path.insert(0, BIN)
from forgelib import findings, ledger  # noqa: E402


def f(sev, file="a.py", line=1, claim="c", evidence=""):
    return {"severity": sev, "file": file, "line": line, "claim": claim, "evidence": evidence}


class Parse(unittest.TestCase):
    def test_json_inside_prose_and_a_code_fence(self):
        text = 'Here you go:\n```json\n{"findings": [{"severity": "blocker", "file": "a.py", "line": 3, "claim": "x", "evidence": "t"}]}\n```\nDone.'
        got = findings.parse(text)
        self.assertEqual(got, [f("blocker", "a.py", 3, "x", "t")])

    def test_unknown_severity_becomes_minor(self):
        got = findings.parse('{"findings": [{"severity": "critical", "file": "a.py", "line": 1, "claim": "x"}, {"severity": "MAJOR", "claim": "y"}]}')
        self.assertEqual([x["severity"] for x in got], ["minor", "major"])
        self.assertEqual(got[0]["evidence"], "")

    def test_empty_findings_is_a_valid_reply(self):
        self.assertEqual(findings.parse('{"findings": []}'), [])

    def test_unparseable_gives_none(self):
        for text in ("NO FINDINGS", "", "{not json", '{"other": 1}', '{"findings": "none"}'):
            self.assertIsNone(findings.parse(text), text)

    def test_a_stray_brace_before_the_json_does_not_hide_it(self):
        self.assertEqual(len(findings.parse('see {x} then {"findings": [{"severity": "minor", "claim": "z"}]}')), 1)


class Gate(unittest.TestCase):
    def test_blocker_requires_a_fix(self):
        self.assertTrue(findings.fix_required([f("blocker")]))

    def test_major_needs_evidence(self):
        self.assertTrue(findings.fix_required([f("major", evidence="test_x fails")]))
        self.assertFalse(findings.fix_required([f("major")]))
        self.assertFalse(findings.fix_required([f("major", evidence="   ")]))

    def test_minors_and_nothing_do_not(self):
        self.assertFalse(findings.fix_required([f("minor"), f("minor", evidence="proof")]))
        self.assertFalse(findings.fix_required([]))

    def test_the_severity_gate_moves_the_line(self):
        major_proven, major, minor, blocker = f("major", evidence="e"), f("major"), f("minor"), f("blocker")
        for gate, blocks in (("blocker", [blocker]), ("major", [blocker, major_proven]), ("minor", [blocker, major_proven, major, minor])):
            for x in (blocker, major_proven, major, minor):
                self.assertEqual(findings.needs_fix(x, gate), x in blocks, (gate, x["severity"], x["evidence"]))
        self.assertFalse(findings.fix_required([], "minor"))
        self.assertEqual(findings.needs_fix(major_proven), findings.needs_fix(major_proven, "major"))

    def test_counts(self):
        c = findings.counts([f("blocker"), f("major", evidence="e"), f("major"), f("major"), f("minor")])
        self.assertEqual(c, {"blockers": 1, "majors_proven": 1, "majors_unproven": 2, "minors": 1})

    def test_scope_to_splits_on_the_fix_files(self):
        keep, deferred = findings.scope_to([f("blocker", "a.py"), f("blocker", "./b.py"), f("minor", "c.py")], ["a.py", "b.py"])
        self.assertEqual([x["file"] for x in keep], ["a.py", "./b.py"])
        self.assertEqual([x["file"] for x in deferred], ["c.py"])


FAKE_CODEX = r'''#!/usr/bin/env python3
import json, os, sys
sys.stdin.read()
reply = open(os.path.join(os.environ["FAKE_DIR"], "reply.txt")).read()
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": reply}}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 20, "cached_input_tokens": 0}}))
'''
CONFIG = '[session]\ndetected_family = "anthropic"\n[forge]\nfan_out = 1\n[reviewers.openai]\navailable = true\nmodel = "gpt-test"\n'


def git(cwd, *args):
    return subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, name, text, msg):
    with open(os.path.join(repo, name), "w") as fh:
        fh.write(text)
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", msg)


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(dir=TMP)
        self.repo = os.path.join(self.root, "repo")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        commit(self.repo, "README.md", "hi\n", "init")
        git(self.repo, "checkout", "-q", "-b", "feat")
        commit(self.repo, "bug.py", "def f(x):\n    return x / 0\n", "add bug")
        self.fake = os.path.join(self.root, "fake")
        os.makedirs(self.fake)
        p = os.path.join(self.fake, "codex")
        with open(p, "w") as fh:
            fh.write(FAKE_CODEX)
        os.chmod(p, 0o755)
        self.config = os.path.join(self.root, "config.toml")
        with open(self.config, "w") as fh:
            fh.write(CONFIG)
        self.env = dict(os.environ, FORGE_CONFIG=self.config, FAKE_DIR=self.fake, PATH=self.fake + os.pathsep + os.environ["PATH"])
        self.out = os.path.join(self.root, "out")

    def reply(self, obj):
        with open(os.path.join(self.fake, "reply.txt"), "w") as fh:
            fh.write(obj if isinstance(obj, str) else json.dumps(obj))

    def review(self, *extra, task="T-rv"):
        return subprocess.run([sys.executable, os.path.join(BIN, "review"), "--n", "1", "--out", self.out, "--project", "rp", "--task", task, *extra],
                              capture_output=True, text=True, env=self.env, cwd=self.repo, timeout=90)

    def result(self):
        with open(os.path.join(self.out, "findings.json")) as fh:
            return json.load(fh)

    def test_full_review_writes_findings_and_the_gate_line(self):
        self.reply({"findings": [f("blocker", "bug.py", 2, "ZeroDivisionError on every call", "f(1) raises"), f("minor", "bug.py", 1, "name")]})
        r = self.review()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(r.stdout.strip().splitlines()[-1], "fix_required: true (blockers 1, majors proven 0, majors unproven 0, minors 1, deferred 0)")
        data = self.result()
        self.assertTrue(data["fix_required"])
        self.assertEqual([x["reviewer"] for x in data["findings"]], ["openai", "openai"])
        self.assertEqual(data["counts"]["blockers"], 1)
        self.assertTrue(os.path.exists(os.path.join(self.out, "openai.md")))
        events = [l for l in ledger.read("rp", "T-rv") if l.get("kind") == "event" and l.get("role") == "findings"]
        self.assertEqual([e["outcome"] for e in events], ["fail"])

    def test_clean_review_says_false(self):
        self.reply({"findings": []})
        r = self.review(task="T-rv2")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertTrue(r.stdout.strip().splitlines()[-1].startswith("fix_required: false (blockers 0"))
        self.assertFalse(self.result()["fix_required"])

    def test_unproven_major_alone_does_not_require_a_fix(self):
        self.reply({"findings": [f("major", "bug.py", 2, "maybe")]})
        r = self.review(task="T-rv3")
        self.assertTrue(r.stdout.strip().splitlines()[-1].startswith("fix_required: false (blockers 0, majors proven 0, majors unproven 1"))

    def test_unparseable_reply_is_a_failed_reviewer_not_a_clean_one(self):
        self.reply("NO FINDINGS")
        r = self.review(task="T-rv4")
        self.assertEqual(r.returncode, 1, r.stderr + r.stdout)
        self.assertIn("[error]", r.stdout)
        self.assertNotIn("fix_required:", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.out, "findings.json")))

    def test_delta_review_defers_findings_outside_the_fix_diff(self):
        sha = git(self.repo, "rev-parse", "HEAD")
        commit(self.repo, "fix.py", "x = 1\n", "fix")
        prior = os.path.join(self.root, "prior.json")
        with open(prior, "w") as fh:
            json.dump({"findings": [dict(f("blocker", "bug.py", 2, "div by zero", "f(1) raises"), reviewer="openai")]}, fh)
        self.reply({"prior": [{"id": 1, "status": "fixed"}], "findings": [f("blocker", "elsewhere.py", 9, "unrelated")]})
        r = self.review("--since", sha, "--prior", prior, task="T-rv5")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(r.stdout.strip().splitlines()[-1], "fix_required: false (blockers 0, majors proven 0, majors unproven 0, minors 0, deferred 1)")
        data = self.result()
        self.assertEqual([x["file"] for x in data["deferred"]], ["elsewhere.py"])
        self.assertEqual(data["findings"], [])
        self.assertEqual(data["prior"][0]["status"], "fixed")

    def test_delta_review_requires_a_fix_when_a_prior_blocker_is_not_fixed(self):
        sha = git(self.repo, "rev-parse", "HEAD")
        commit(self.repo, "fix.py", "x = 1\n", "fix")
        prior = os.path.join(self.root, "prior.json")
        with open(prior, "w") as fh:
            json.dump({"findings": [dict(f("blocker", "bug.py", 2, "div by zero"), reviewer="openai"), dict(f("minor", "bug.py", 1), reviewer="openai")]}, fh)
        self.reply({"prior": [{"id": 1, "status": "not_fixed"}, {"id": 2, "status": "not_fixed"}], "findings": []})
        r = self.review("--since", sha, "--prior", prior, task="T-rv6")
        self.assertTrue(r.stdout.strip().splitlines()[-1].startswith("fix_required: true"))
        self.assertTrue(self.result()["fix_required"])

    def test_delta_review_that_skips_a_prior_blocker_counts_it_as_not_fixed(self):
        sha = git(self.repo, "rev-parse", "HEAD")
        commit(self.repo, "fix.py", "x = 1\n", "fix")
        prior = os.path.join(self.root, "prior.json")
        with open(prior, "w") as fh:
            json.dump({"findings": [dict(f("blocker", "bug.py", 2, "div by zero"), reviewer="openai")]}, fh)
        self.reply({"findings": []})
        r = self.review("--since", sha, "--prior", prior, task="T-rv7")
        self.assertTrue(r.stdout.strip().splitlines()[-1].startswith("fix_required: true"))

    def test_since_without_prior_is_refused(self):
        r = self.review("--since", "HEAD", task="T-rv8")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--prior", r.stderr)

    def last(self, r):
        return r.stdout.strip().splitlines()[-1]

    def test_the_blocker_gate_lets_a_proven_major_through_and_stops_a_blocker(self):
        self.reply({"findings": [f("major", "bug.py", 2, "boom", "test_x fails")]})
        r = self.review("--severity-gate", "blocker", task="T-rv9")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertTrue(self.last(r).startswith("fix_required: false (blockers 0, majors proven 1"))
        self.assertEqual(self.result()["severity_gate"], "blocker")
        self.reply({"findings": [f("blocker", "bug.py", 2, "boom")]})
        self.assertTrue(self.last(self.review("--severity-gate", "blocker", task="T-rv10")).startswith("fix_required: true"))

    def test_the_minor_gate_stops_at_any_finding_and_a_clean_review_still_passes(self):
        self.reply({"findings": [f("minor", "bug.py", 1, "name")]})
        self.assertTrue(self.last(self.review("--severity-gate", "minor", task="T-rv11")).startswith("fix_required: true"))
        self.reply({"findings": []})
        self.assertTrue(self.last(self.review("--severity-gate", "minor", task="T-rv12")).startswith("fix_required: false"))

    def test_the_default_gate_is_major_as_before(self):
        self.reply({"findings": [f("major", "bug.py", 2, "maybe", "")]})
        self.assertTrue(self.last(self.review(task="T-rv13")).startswith("fix_required: false"))
        self.assertEqual(self.result()["severity_gate"], "major")

    def test_a_delta_review_carries_a_prior_finding_only_if_it_blocks_at_the_gate(self):
        sha = git(self.repo, "rev-parse", "HEAD")
        commit(self.repo, "fix.py", "x = 1\n", "fix")
        prior = os.path.join(self.root, "prior.json")
        with open(prior, "w") as fh:
            json.dump({"findings": [dict(f("minor", "bug.py", 1, "name"), reviewer="openai")]}, fh)
        self.reply({"prior": [{"id": 1, "status": "not_fixed"}], "findings": []})
        self.assertTrue(self.last(self.review("--since", sha, "--prior", prior, task="T-rv14")).startswith("fix_required: false"))
        self.assertTrue(self.last(self.review("--since", sha, "--prior", prior, "--severity-gate", "minor", task="T-rv15")).startswith("fix_required: true"))

    def test_families_picks_the_pool_and_a_codex_alias_means_openai(self):
        self.reply({"findings": []})
        r = self.review("--families", "kimi,codex", task="T-rv16")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("chosen=['openai']", r.stderr)

    def test_families_that_are_not_available_leave_no_reviewer(self):
        self.reply({"findings": []})
        r = self.review("--families", "kimi", task="T-rv17")
        self.assertEqual(r.returncode, 2, r.stderr + r.stdout)
        self.assertIn("chosen=[]", r.stderr)

    def test_an_unknown_family_is_refused_by_name(self):
        r = self.review("--families", "openai,bogus", task="T-rv18")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("bogus", r.stderr)

    def test_the_builder_family_is_still_left_out_of_the_named_ones(self):
        self.reply({"findings": []})
        r = self.review("--families", "openai", "--builder", "openai", task="T-rv19")
        self.assertEqual(r.returncode, 2, r.stderr + r.stdout)


class Families(unittest.TestCase):
    def setUp(self):
        import importlib.machinery, importlib.util
        loader = importlib.machinery.SourceFileLoader("forge_review_script", os.path.join(BIN, "review"))
        spec = importlib.util.spec_from_loader("forge_review_script", loader)
        self.mod = importlib.util.module_from_spec(spec)
        loader.exec_module(self.mod)

    def test_a_list_keeps_its_order_resolves_aliases_and_drops_repeats(self):
        self.assertEqual(self.mod.pick_families("codex, kimi,openai ,claude"), ["openai", "kimi", "anthropic"])
        self.assertEqual(self.mod.pick_families(""), [])

    def test_an_unknown_name_exits(self):
        with self.assertRaises(SystemExit):
            self.mod.pick_families("openai,gemini")

    def test_the_global_default_lists_the_families_in_the_order_review_tries_them(self):
        default = json.load(open(os.path.join(BIN, "..", "reference", "orchestration.json")))
        review = next(n for n in default["nodes"] if n["kind"] == "Review")
        self.assertEqual(review["reviewers"], list(self.mod.RUNNERS))


if __name__ == "__main__":
    unittest.main()
