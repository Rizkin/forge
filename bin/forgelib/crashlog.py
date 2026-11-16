"""Evidence for a silent death. Standard library only.

    install(rundir, task)   an unhandled exception, or a SIGTERM / SIGHUP / SIGINT, writes one entry to <rundir>/crashes.log
                            and to $FORGE_STATE_DIR/crashes.log before the process exits (SIGKILL cannot be caught: the scheduler's
                            crashes.log says "exit -9" for that)
    record(...)             the same entry, by hand
Each entry: time, task, what happened, a redacted traceback (type and a short redacted message, the file and line of each frame, never a
source line or a prompt), free disk on the state dir and /tmp, free memory and this process's size. Never raises.
"""
import os, shutil, signal, sys, time, traceback

from . import common

SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)


def snapshot():
    out = []
    for label, path in (("state", os.environ.get("FORGE_STATE_DIR") or os.path.expanduser("~/.local/state/forge")), ("tmp", os.environ.get("TMPDIR") or "/tmp")):
        try:
            u = shutil.disk_usage(path if os.path.exists(path) else "/")
            out.append(f"disk {label} free {u.free // 2**20} MB of {u.total // 2**20} MB")
        except OSError:
            out.append(f"disk {label} unknown")
    try:
        mem = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, _, v = line.partition(":")
                mem[k] = int(v.split()[0]) // 1024
        out.append(f"memory available {mem.get('MemAvailable', '?')} MB of {mem.get('MemTotal', '?')} MB, swap free {mem.get('SwapFree', '?')} MB")
    except (OSError, ValueError):
        out.append("memory unknown")
    try:
        with open("/proc/self/status") as f:
            rss = next((l.split()[1] for l in f if l.startswith("VmRSS:")), "?")
        out.append(f"this process {rss} kB resident")
    except (OSError, StopIteration):
        pass
    return "; ".join(out)


def frames(tb):
    """file:line function for each frame, no source text."""
    return [f"{os.path.basename(fs.filename)}:{fs.lineno} {fs.name}" for fs in traceback.extract_tb(tb)][-12:]


def record(rundir, task, what, exc=None):
    try:
        lines = [f"{common.iso()} {task} {what}", "  " + snapshot()]
        if exc is not None:
            lines.append(f"  {type(exc).__name__}: {common.redact(exc, 200)}")
            lines.append("  at " + " <- ".join(reversed(frames(exc.__traceback__))))
        text = "\n".join(lines) + "\n"
        for path in (os.path.join(rundir, "crashes.log"), os.path.join(common.state_dir(), "crashes.log")):
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "a") as f:
                    f.write(text)
            except OSError:
                pass  # a full disk is one of the things this is here to catch: try the other file
    except Exception:  # noqa: BLE001  nothing here may raise
        pass


def install(rundir, task):
    hook = sys.excepthook

    def on_exception(typ, exc, tb):
        record(rundir, task, "unhandled exception", exc)
        print("Forge runner stopped after an unhandled exception; see crashes.log.", file=sys.stderr)

    def on_signal(num, _frame):
        record(rundir, task, f"stopped by signal {signal.Signals(num).name}")
        sys.exit(128 + num)

    sys.excepthook = on_exception
    for s in SIGNALS:
        try:
            signal.signal(s, on_signal)
        except (ValueError, OSError):
            pass
