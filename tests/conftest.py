"""Run the suite's temp files on the real disk, not in /tmp. In WSL /tmp is tmpfs: RAM-backed and 3.4 GB in all, and the suite plus the
other sessions' leftovers filled it, which failed git and file writes in unrelated tests. One folder per run, removed at exit; folders left
by an earlier run that was killed are removed after a day."""
import atexit, os, shutil, tempfile, time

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
