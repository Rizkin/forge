import json, os, subprocess, sys, tempfile, unittest

GATE = os.path.join(os.path.dirname(__file__), "..", "bin", "ci-gate")
SHA = "a" * 40
RUNS = f"repos/o/r/actions/runs?head_sha={SHA}&per_page=100"
STATUS = f"repos/o/r/commits/{SHA}/status"


def run(fixture):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(fixture, f)
    r = subprocess.run([sys.executable, GATE, "o/r", SHA], capture_output=True, text=True,
                       env={**os.environ, "FORGE_CI_GATE_FIXTURE": f.name})
    os.unlink(f.name)
    return r.returncode, r.stdout


def good_run(**kw):
    return {"id": 1, "head_sha": SHA, "status": "completed", "conclusion": "success", **kw}


class CiGate(unittest.TestCase):
    def test_green_passes(self):
        code, _ = run({RUNS: {"workflow_runs": [good_run()]}, STATUS: {"total_count": 0, "state": "pending"}})
        self.assertEqual(code, 0)

    def test_api_error_refuses(self):
        code, out = run({RUNS: "ERROR Resource not accessible by personal access token"})
        self.assertEqual(code, 1)
        self.assertIn("CI read failed", out)

    def test_status_read_error_refuses(self):
        code, _ = run({RUNS: {"workflow_runs": [good_run()]}, STATUS: "ERROR 403"})
        self.assertEqual(code, 1)

    def test_missing_run_refuses(self):
        self.assertEqual(run({RUNS: {"workflow_runs": []}, STATUS: {}})[0], 1)

    def test_run_for_other_sha_ignored(self):
        self.assertEqual(run({RUNS: {"workflow_runs": [good_run(head_sha="b" * 40)]}, STATUS: {}})[0], 1)

    def test_failure_pending_and_one_bad_among_good_refuse(self):
        for bad in ({"conclusion": "failure"}, {"status": "in_progress", "conclusion": None}, {"conclusion": "cancelled"}):
            self.assertEqual(run({RUNS: {"workflow_runs": [good_run(), good_run(id=2, **bad)]}, STATUS: {}})[0], 1)

    def test_failing_commit_status_refuses(self):
        self.assertEqual(run({RUNS: {"workflow_runs": [good_run()]}, STATUS: {"total_count": 1, "state": "failure"}})[0], 1)


if __name__ == "__main__":
    unittest.main()
