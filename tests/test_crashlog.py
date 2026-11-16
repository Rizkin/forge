"""A silent death leaves evidence: an unhandled exception or a termination signal writes crashes.log (redacted, no source lines) with the free disk and memory."""
import os, signal, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
SECRET = "ghp_" + "e" * 36


def run(code, rundir, state, wait_signal=None):
    env = dict(os.environ, FORGE_STATE_DIR=state)
    script = f"import sys, os; sys.path.insert(0, {BIN!r}); from forgelib import crashlog; crashlog.install({rundir!r}, 'T-9')\n{code}"
    p = subprocess.Popen([sys.executable, "-c", script], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if wait_signal:
        p.stdout.readline()
        p.send_signal(wait_signal)
    out, err = p.communicate(timeout=30)
    return p.returncode, out, err


class Crash(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.rd, self.state = os.path.join(self.d, "run"), os.path.join(self.d, "state")
        os.makedirs(self.rd)
        os.makedirs(self.state)
        self.addCleanup(lambda: __import__("shutil").rmtree(self.d, ignore_errors=True))

    def logs(self):
        return [open(p).read() for p in (os.path.join(self.rd, "crashes.log"), os.path.join(self.state, "crashes.log")) if os.path.exists(p)]

    def test_an_unhandled_exception_is_logged_with_frames_not_source_and_with_disk_and_memory(self):
        code, _, err = run(f"def boom():\n    raise ValueError('bad thing {SECRET} and more')\nboom()\n", self.rd, self.state)
        self.assertEqual(code, 1)
        self.assertNotIn("ValueError", err)  # G-07 F15: stderr is content-free; the detail stays in the redacted crash log
        self.assertNotIn(SECRET, err)
        self.assertIn("crashes.log", err)
        both = self.logs()
        self.assertEqual(len(both), 2)
        text = both[0]
        self.assertEqual(both[0], both[1])
        self.assertIn("T-9 unhandled exception", text)
        self.assertIn("ValueError: bad thing <redacted> and more", text)
        self.assertIn("boom", text)
        self.assertNotIn("raise ValueError", text)  # no source line
        self.assertNotIn(SECRET, text)
        self.assertRegex(text, r"disk state free \d+ MB of \d+ MB")
        self.assertRegex(text, r"memory available \d+ MB of \d+ MB")
        self.assertRegex(text, r"this process \d+ kB resident")

    def test_sigterm_is_logged_and_exits_143(self):
        code, _, _ = run("import time\nprint('up', flush=True)\ntime.sleep(60)\n", self.rd, self.state, signal.SIGTERM)
        self.assertEqual(code, 143)
        self.assertIn("stopped by signal SIGTERM", self.logs()[0])

    def test_sighup_and_sigint_too(self):
        for sig, name, want in ((signal.SIGHUP, "SIGHUP", 129), (signal.SIGINT, "SIGINT", 130)):
            code, _, _ = run("import time\nprint('up', flush=True)\ntime.sleep(60)\n", self.rd, self.state, sig)
            self.assertEqual(code, want)
            self.assertIn(f"stopped by signal {name}", "".join(self.logs()))

    def test_a_normal_exit_and_a_deliberate_sys_exit_write_nothing(self):
        self.assertEqual(run("sys.exit(5)\n", self.rd, self.state)[0], 5)
        self.assertEqual(run("print('fine')\n", self.rd, self.state)[0], 0)
        self.assertEqual(self.logs(), [])

    def test_a_missing_run_dir_or_a_full_disk_never_raises(self):
        code, _, err = run("raise RuntimeError('x')\n", os.path.join(self.d, "nope", "deeper"), self.state)
        self.assertEqual(code, 1)
        self.assertNotIn("OSError", err.split("RuntimeError")[-1])
        self.assertTrue(os.path.exists(os.path.join(self.state, "crashes.log")))

    def test_bin_runner_installs_it_for_run_and_resume(self):
        src = open(os.path.join(BIN, "runner")).read()
        self.assertEqual(src.count("crashlog.install("), 2)


if __name__ == "__main__":
    unittest.main()
