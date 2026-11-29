"""Run the suite's temp files on the real disk, not in /tmp. In WSL /tmp is tmpfs: RAM-backed and 3.4 GB in all, and the suite plus the
other sessions' leftovers filled it, which failed git and file writes in unrelated tests. One folder per run, removed at exit; folders left
by an earlier run that was killed are removed after a day."""
import atexit, hashlib, os, shutil, tempfile, time

ROOT = os.path.expanduser("~/.cache/forge-tests")
os.makedirs(ROOT, exist_ok=True)
for name in os.listdir(ROOT):
    path = os.path.join(ROOT, name)
    try:
        if time.time() - os.path.getmtime(path) > 86400:
            shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass
RUN = tempfile.mkdtemp(prefix="run-", dir=ROOT)
os.environ["TMPDIR"] = RUN
tempfile.tempdir = RUN
atexit.register(shutil.rmtree, RUN, ignore_errors=True)

# Tests never use the live config or state: both point into this run's folder before any test module imports forgelib.
# A fresh `refreshed_at` keeps `telemetry start` from trying a price refresh. Tests that set their own FORGE_CONFIG still override this.
LIVE_CFG = os.path.expanduser("~/.config/forge/config.toml")
os.makedirs(os.path.join(RUN, "config"), exist_ok=True)
TEST_CFG = os.path.join(RUN, "config", "config.toml")
with open(TEST_CFG, "w") as f:
    f.write(f'[prices]\nrefreshed_at = "{time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}"\n\n'
            '[prices.alias]\nsonnet = "claude-sonnet-5-5"\n\n[roles.build]\n\n'
            f'[roles.build.tier2]\nconfig_dir = "{os.path.join(RUN, "zai-config")}"\nbase_url = "http://127.0.0.1:9"\n')
os.environ["FORGE_CONFIG"] = TEST_CFG
os.environ["FORGE_STATE_DIR"] = os.path.join(RUN, "state")


def _live_fingerprint():
    """(size, mtime_ns, sha256) of the live config, or None if absent. The content is hashed, never printed."""
    try:
        st = os.stat(LIVE_CFG)
        with open(LIVE_CFG, "rb") as fh:
            return st.st_size, st.st_mtime_ns, hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


_LIVE_BEFORE = _live_fingerprint()


def pytest_sessionfinish(session, exitstatus):
    if _live_fingerprint() != _LIVE_BEFORE:
        print("\nFAIL: ~/.config/forge/config.toml changed during the test run (a test wrote to the live config)")
        session.exitstatus = 1
