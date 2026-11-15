"""Find and kill processes a Forge run left behind. Standard library only.

bin/build, bin/review, bin/ralph and bin/runner put FORGE_RUN_ID, FORGE_OWNER_PID and FORGE_RUN_PARENTS in the env of every child
they start. The environment is inherited through setsid and double forks, so the marker follows grandchildren that a process-group
kill never reaches (Claude Code's Bash tool starts each command as a session leader). `find` reads /proc/<pid>/environ of this
user's processes; it never returns a process that has no FORGE_RUN_ID.
"""
import collections, os, signal, time, uuid
from . import common, events

GRACE_S = 5.0


def new_run_id():
    return uuid.uuid4().hex[:12]


def mark(env, run_id):
    """env plus this run's marker. The caller's own run id (if any) moves into the parent chain, so reaping an outer run
    also reaches the processes of the runs it started."""
    parents = [x for x in (env.get("FORGE_RUN_PARENTS", "").split(":") + [env.get("FORGE_RUN_ID", "")]) if x]
    return dict(env, FORGE_RUN_ID=run_id, FORGE_OWNER_PID=str(os.getpid()), FORGE_RUN_PARENTS=":".join(parents))


def _stat(pid):
    with open(f"/proc/{pid}/stat") as f:
        s = f.read()
    return s[s.rindex(")") + 2:].split()


def _alive(pid):
    try:
        return _stat(pid)[0] != "Z"
    except (OSError, IndexError, ValueError):
        return False


def _ancestors():
    out, pid = set(), os.getpid()
    while pid > 1:
        out.add(pid)
        try:
            pid = int(_stat(pid)[1])
        except (OSError, IndexError, ValueError):
            break
    return out


def _environ(pid):
    with open(f"/proc/{pid}/environ", "rb") as f:
        raw = f.read()
    out = {}
    for item in raw.split(b"\0"):
        k, sep, v = item.partition(b"=")
        if sep and k in (b"FORGE_RUN_ID", b"FORGE_OWNER_PID", b"FORGE_RUN_PARENTS"):
            out[k.decode()] = v.decode(errors="replace")
    return out


def _elapsed(pid):
    try:
        with open("/proc/uptime") as f:
            up = float(f.read().split()[0])
        return max(0.0, up - int(_stat(pid)[19]) / os.sysconf("SC_CLK_TCK"))
    except (OSError, IndexError, ValueError):
        return 0.0


def _in_task(cwd, task):
    parts = os.path.realpath(cwd).split(os.sep) if cwd else []
    return any(p == task or p.endswith("-" + task) for p in parts)


def find(run_id=None, task=None, orphans_only=False):
    """Marked processes of this user. run_id: only that run and the runs it started. orphans_only: owner process is gone.
    task: only processes whose cwd has a path component equal to the Task id or ending in -<id> (a lane worktree)."""
    me, uid, out = _ancestors(), os.getuid(), []
    for d in os.listdir("/proc"):
        if not d.isdigit() or int(d) in me:
            continue
        pid = int(d)
        try:
            if os.stat(f"/proc/{pid}").st_uid != uid:
                continue
            env = _environ(pid)
            rid = env.get("FORGE_RUN_ID")
            if not rid:
                continue
            chain = [x for x in env.get("FORGE_RUN_PARENTS", "").split(":") if x]
            if run_id and run_id != rid and run_id not in chain:
                continue
            owner = int(env["FORGE_OWNER_PID"]) if env.get("FORGE_OWNER_PID", "").isdigit() else 0
            owner_alive = bool(owner) and _alive(owner)
            if orphans_only and owner_alive:
                continue
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                argv = f.read().split(b"\0")
            if not argv[0] or not _alive(pid):
                continue
            try:
                cwd = os.readlink(f"/proc/{pid}/cwd")
            except OSError:
                cwd = ""
            if task and not _in_task(cwd, task):
                continue
            out.append({"pid": pid, "run_id": rid, "owner_pid": owner, "owner_alive": owner_alive, "cwd": cwd,
                        "elapsed_s": round(_elapsed(pid), 1), "cmd": os.path.basename(argv[0].decode(errors="replace")) or "other"})
        except (OSError, ValueError, KeyError):
            continue
    return sorted(out, key=lambda m: m["pid"])


def kill(pids, grace=GRACE_S):
    """SIGTERM, wait up to `grace` seconds, SIGKILL what is left. Returns the pids that were alive when called."""
    live = [p for p in pids if _alive(p)]
    for p in live:
        try:
            os.kill(p, signal.SIGTERM)
        except OSError:
            pass
    end = time.time() + grace
    while time.time() < end and any(_alive(p) for p in live):
        time.sleep(0.05)
    for p in live:
        if _alive(p):
            try:
                os.kill(p, signal.SIGKILL)
            except OSError:
                pass
    t = time.time() + 2
    while time.time() < t and any(_alive(p) for p in live):
        time.sleep(0.05)
    return live


def reap_run(run_id, reason, project=None, task=None, grace=GRACE_S, orphans_only=False, task_filter=None, found=None):
    """Kill every process of a run and record one proc.reaped point per program, with counts only. Never raises; returns the count."""
    try:
        found = found if found is not None else find(run_id=run_id, orphans_only=orphans_only, task=task_filter)
        if not found:
            return 0
        killed = set(kill([m["pid"] for m in found], grace))
        by = collections.Counter(m["cmd"] for m in found if m["pid"] in killed)
        for cmd, n in by.items():
            events.point("proc.reaped", project, task, {"forge.reason": reason, "forge.count": n, "forge.cmd": events.first_word(cmd)})
        return sum(by.values())
    except Exception as ex:
        common.log_error("reap.reap_run", ex)
        return 0
