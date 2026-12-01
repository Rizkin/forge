"""The local observability stack: Phoenix (trace drill-down), an OpenTelemetry Collector (JSON in, protobuf out) and `bin/ui`.

Standard library only. Each service is a detached process with its own session, a pid file and a log under
$FORGE_STATE_DIR/stack/. Everything binds to 127.0.0.1. Phoenix and the Collector are separate installs (see reference/stack.md);
this module only starts, checks and stops them.

Config (defaults live here, so a missing section works):
    [stack]   phoenix_bin = "phoenix"   otelcol_bin = "~/.local/share/forge/otelcol/otelcol"
              otelcol_config = "~/.local/share/forge/otelcol/config.yaml"   phoenix_dir = "~/.local/share/forge/phoenix"
              otlp_port = 4318   wait_s = <seconds to wait for a service to turn healthy; default 120 / 20 / 20>
    [phoenix] port = 6006   grpc_port = 4317
    [ui]      port = 7070
"""
import json, os, shutil, signal, socket, subprocess, sys, time, urllib.error, urllib.request
from . import common

BIN_DIR = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
ORDER = ("phoenix", "otelcol", "ui")
FRESH_S = 2.0
_children = {}


def settings(cfg=None):
    cfg = cfg if cfg is not None else _cfg()
    st, ph, ui = cfg.get("stack", {}), cfg.get("phoenix", {}), cfg.get("ui", {})
    ex = lambda v: os.path.expanduser(str(v))  # noqa: E731
    return {"phoenix_bin": ex(st.get("phoenix_bin", "phoenix")),
            "otelcol_bin": ex(st.get("otelcol_bin", "~/.local/share/forge/otelcol/otelcol")),
            "otelcol_config": ex(st.get("otelcol_config", "~/.local/share/forge/otelcol/config.yaml")),
            "phoenix_dir": ex(st.get("phoenix_dir", "~/.local/share/forge/phoenix")),
            "otlp_port": int(st.get("otlp_port", 4318)), "wait_s": st.get("wait_s"),
            "phoenix_port": int(ph.get("port", 6006)), "phoenix_grpc_port": int(ph.get("grpc_port", 4317)),
            "ui_port": int(ui.get("port", 7070))}


def _cfg():
    try:
        return common.load_cfg()
    except Exception:
        return {}


def otelcol_yaml(s):
    """The Collector config: OTLP/HTTP JSON in on loopback, protobuf to Phoenix. `otlp_http` (not the deprecated `otlphttp`)."""
    return f"""receivers:
  otlp:
    protocols:
      http:
        endpoint: 127.0.0.1:{s['otlp_port']}
exporters:
  otlp_http/phoenix:
    endpoint: http://127.0.0.1:{s['phoenix_port']}
    encoding: proto
    compression: gzip
processors:
  batch: {{}}
service:
  telemetry:
    metrics:
      level: none
  pipelines:
    traces:
      receivers: [otlp]
      processors: [batch]
      exporters: [otlp_http/phoenix]
"""


def _resolve(exe):
    """An absolute path for a configured executable: a path as given, or a name looked up on PATH (then ~/.local/bin)."""
    if os.sep in exe:
        return exe if os.access(exe, os.X_OK) else None
    return shutil.which(exe) or (lambda p: p if os.access(p, os.X_OK) else None)(os.path.expanduser(os.path.join("~/.local/bin", exe)))


def _base_env(extra):
    keep = ("PATH", "HOME", "LANG", "LC_ALL", "USER", "TMPDIR", "FORGE_STATE_DIR", "FORGE_CONFIG", "PYTHONDONTWRITEBYTECODE")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update(extra)
    return env


def services(s=None, bin_dir=None):
    """The services in start order: dicts with name, argv (None when not installed), env, port, health check, wait."""
    s = s or settings()
    bin_dir = bin_dir or BIN_DIR
    wait = lambda d: float(s["wait_s"]) if s.get("wait_s") is not None else d  # noqa: E731
    phoenix, otelcol = _resolve(s["phoenix_bin"]), _resolve(s["otelcol_bin"])
    out = [{"name": "phoenix", "argv": [phoenix, "serve"] if phoenix else None, "port": s["phoenix_port"], "wait": wait(120),
            "env": _base_env({"PHOENIX_HOST": "127.0.0.1", "PHOENIX_PORT": str(s["phoenix_port"]), "PHOENIX_GRPC_PORT": str(s["phoenix_grpc_port"]),
                              "PHOENIX_TELEMETRY_ENABLED": "false", "PHOENIX_ALLOW_EXTERNAL_RESOURCES": "false",
                              "PHOENIX_DISABLE_MODEL_COST_AUTO_UPDATE": "true", "PHOENIX_WORKING_DIR": s["phoenix_dir"]}),
            "health": (f"http://127.0.0.1:{s['phoenix_port']}/healthz", None), "missing": "install it: uv tool install arize-phoenix==21.0.0"},
           {"name": "otelcol", "argv": [otelcol, "--config", s["otelcol_config"]] if otelcol else None, "port": s["otlp_port"], "wait": wait(20),
            "env": _base_env({}), "health": (f"http://127.0.0.1:{s['otlp_port']}/v1/traces", b"{}"),
            "missing": "install it per reference/stack.md (otelcol 0.165.0, sha256 checked)"}]
    ui = os.path.join(bin_dir, "ui")
    out.append({"name": "ui", "argv": [sys.executable, ui, "--port", str(s["ui_port"])] if os.path.exists(ui) else None, "port": s["ui_port"],
                "wait": wait(20), "env": _base_env({}), "health": (f"http://127.0.0.1:{s['ui_port']}/api/projects", None),
                "missing": "bin/ui is not in this checkout yet", "optional": True})
    return out


def _dir():
    return common.state_dir("stack")


def _pidfile(name):
    return os.path.join(_dir(), name + ".pid")


def _logfile(name):
    return os.path.join(_dir(), name + ".log")


def _read_pid(name):
    rec = common.read_json(_pidfile(name), None)
    if not (isinstance(rec, dict) and type(rec.get("pid")) is int and rec["pid"] > 1 and isinstance(rec.get("match"), str) and rec["match"]):
        return None
    if "start_ticks" not in rec:
        return _migrate_legacy(name, rec)  # written by master, before start ticks existed
    return rec if type(rec["start_ticks"]) is int and rec["start_ticks"] > 0 else None


LEGACY_SKEW_S = (-2.0, 30.0)  # record's `started` minus the process's real start time: written just after Popen, so small and not negative


def _proc_started_at(pid):
    """When a pid's process began, in epoch seconds (boot time + start ticks), or None."""
    ticks = _proc_start(pid)
    try:
        with open("/proc/stat") as f:
            btime = next(int(x.split()[1]) for x in f if x.startswith("btime "))
        return btime + ticks / os.sysconf("SC_CLK_TCK") if ticks is not None else None
    except (OSError, StopIteration, ValueError):
        return None


def _migrate_legacy(name, rec):
    """Master's pid files have no start_ticks. Adopt one only when the process is provably the one we started, then stamp it with its
    start ticks so every later read takes the normal path. A pid that cannot be proved ours (gone, another command line, a start time
    far from the record's `started`, no `started`) is unreadable, as before: it is never signalled."""
    pid, started = rec["pid"], rec.get("started")
    if type(started) not in (int, float):
        return None
    st = _proc_state(pid)
    if st is None or st == "Z" or rec["match"] not in _cmdline(pid):
        return None
    at, ticks = _proc_started_at(pid), _proc_start(pid)
    if at is None or ticks is None or ticks <= 0 or not LEGACY_SKEW_S[0] <= started - at <= LEGACY_SKEW_S[1]:
        return None
    rec = dict(rec, start_ticks=ticks)
    try:
        common.write_atomic(_pidfile(name), json.dumps(rec))
    except OSError as ex:
        common.log_error("stack.migrate_pid", ex)  # identity is proved; the next read just migrates again
    return rec


def _proc_state(pid):
    """The /proc state letter of a pid, or None when there is no such process."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return None


def _cmdline(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return f.read().replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        return ""


def _proc_start(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return int(f.read().rsplit(")", 1)[1].split()[19])
    except (OSError, IndexError, ValueError):
        return None


def alive(rec):
    """Is the process in a pid-file record still the one we started? (a reused pid fails the command-line match)"""
    if not rec or type(rec.get("pid")) is not int or rec["pid"] <= 1:
        return False
    child = _children.get(rec["pid"])
    if child is not None:  # we spawned it in this process: the exit status is the truth, no command-line guessing
        return child.poll() is None
    st = _proc_state(rec["pid"])
    if st is None or st == "Z":
        return False
    # Just after an exec the kernel can briefly show the parent's command line, so a process started moments ago is accepted as ours.
    match = rec.get("match")
    if not (isinstance(match, str) and match and type(rec.get("start_ticks")) is int and rec["start_ticks"] == _proc_start(rec["pid"])):
        return False  # a reused pid has other start ticks (G-07 S03)
    age = time.time() - float(rec.get("started") or 0)
    return 0 <= age < FRESH_S or match in _cmdline(rec["pid"])


def group_members(pgid):
    """Every live process in a process group (the service and anything it spawned)."""
    out = []
    try:
        names = [n for n in os.listdir("/proc") if n.isdigit()]
    except OSError:
        return out
    for n in names:
        try:
            with open(f"/proc/{n}/stat") as f:
                parts = f.read().rsplit(")", 1)[1].split()
            if int(parts[2]) == pgid and parts[0] != "Z":
                out.append(int(n))
        except (OSError, IndexError, ValueError):
            continue
    return out


def rss_mb(pgid):
    total = 0
    for pid in group_members(pgid):
        try:
            with open(f"/proc/{pid}/status") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        total += int(line.split()[1])
        except (OSError, ValueError):
            continue
    return round(total / 1024)


def healthy(svc, timeout=2):
    url, data = svc["health"]
    req = urllib.request.Request(url, data, {"content-type": "application/json"} if data is not None else {}, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return 200 <= r.status < 300
    except Exception:
        return False


def port_in_use(port):
    with socket.socket() as sk:
        sk.settimeout(0.5)
        return sk.connect_ex(("127.0.0.1", port)) == 0


def _tail(name, n=3):
    try:
        with open(_logfile(name), errors="replace") as f:
            return " | ".join(common.redact(x.strip(), 160) for x in f.read().splitlines()[-n:] if x.strip())
    except OSError:
        return ""


def _start(svc):
    argv = svc["argv"]
    os.makedirs(_dir(), exist_ok=True)
    log = open(_logfile(svc["name"]), "ab")
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=svc["env"], start_new_session=True, close_fds=True)
    log.close()
    _children[proc.pid] = proc
    ticks = _proc_start(proc.pid)
    if ticks is None:
        proc.terminate()
        raise RuntimeError("cannot establish service process identity")
    rec = {"start_ticks": ticks, "pid": proc.pid, "match": argv[0] if svc["name"] != "ui" else argv[1], "started": round(time.time(), 3), "port": svc["port"]}
    common.write_atomic(_pidfile(svc["name"]), json.dumps(rec))
    return rec


def _wait_healthy(svc, rec):
    end = time.monotonic() + svc["wait"]
    while time.monotonic() < end:
        if not alive(rec):
            return False, f"exited before it was healthy ({_tail(svc['name'])})"
        if healthy(svc):
            return True, "healthy"
        time.sleep(0.2)
    return False, f"not healthy after {svc['wait']:g}s (still running; log: {_logfile(svc['name'])})"


def up(s=None, bin_dir=None):
    """Start what is not running. Idempotent. Returns [{name, ok, detail}]."""
    s = s or settings()
    os.makedirs(os.path.dirname(s["otelcol_config"]), exist_ok=True)
    try:
        if not os.path.exists(s["otelcol_config"]) or open(s["otelcol_config"]).read() != otelcol_yaml(s):
            common.write_atomic(s["otelcol_config"], otelcol_yaml(s))
    except OSError as ex:
        common.log_error("stack.otelcol_config", ex)
    os.makedirs(s["phoenix_dir"], exist_ok=True)
    results, phoenix_ok = [], True
    for svc in services(s, bin_dir):
        name = svc["name"]
        if svc["argv"] is None:
            results.append({"name": name, "ok": bool(svc.get("optional")), "detail": "not started: " + svc["missing"]})
            phoenix_ok = phoenix_ok and name != "phoenix"
            continue
        if name == "otelcol" and not phoenix_ok:
            results.append({"name": name, "ok": False, "detail": "not started: phoenix is down, spans would be dropped"})
            continue
        rec = _read_pid(name)
        if rec and alive(rec):
            ok, detail = _wait_healthy(svc, rec)
            results.append({"name": name, "ok": ok, "detail": ("already up, " if ok else "already running but ") + detail, "pid": rec["pid"]})
            phoenix_ok = phoenix_ok and (ok or name != "phoenix")
            continue
        if rec:
            os.unlink(_pidfile(name))
        if port_in_use(svc["port"]):
            results.append({"name": name, "ok": False, "detail": f"port {svc['port']} is already in use by something else"})
            phoenix_ok = phoenix_ok and name != "phoenix"
            continue
        rec = _start(svc)
        ok, detail = _wait_healthy(svc, rec)
        if not ok and not alive(rec) and os.path.exists(_pidfile(name)):
            os.unlink(_pidfile(name))
        results.append({"name": name, "ok": ok, "detail": ("started, " if ok else "") + detail, "pid": rec["pid"]})
        phoenix_ok = phoenix_ok and (ok or name != "phoenix")
    return results


def _stop(name, grace=10.0):
    rec = _read_pid(name)
    if rec is None:
        return {"name": name, "stopped": False, "left": 0, "detail": "not running"}
    pid = rec["pid"]
    if alive(rec):
        try:
            same_group = os.getpgid(pid) == pid
        except OSError:
            same_group = False
        sig_to = (lambda sg: os.killpg(pid, sg)) if same_group else (lambda sg: os.kill(pid, sg))
        for sg, wait in ((signal.SIGTERM, grace), (signal.SIGKILL, 5.0)):
            try:
                sig_to(sg)
            except ProcessLookupError:
                break
            end = time.monotonic() + wait
            while time.monotonic() < end and group_members(pid) + ([pid] if _proc_state(pid) not in (None, "Z") else []):
                child = _children.get(pid)
                if child is not None:
                    child.poll()
                time.sleep(0.1)
            if not group_members(pid):
                break
    left = len(group_members(pid)) if rec else 0
    if not left and os.path.exists(_pidfile(name)):
        os.unlink(_pidfile(name))
    return {"name": name, "stopped": left == 0, "left": left, "detail": "stopped" if left == 0 else f"{left} process(es) still alive"}


def down(grace=10.0):
    """Stop every service we started and report how many processes are left (the handoff's proof: zero)."""
    return [_stop(n, grace) for n in reversed(ORDER)]


def status(s=None, bin_dir=None):
    out = []
    for svc in services(s, bin_dir):
        rec = _read_pid(svc["name"])
        if rec and alive(rec):
            state = "up" if healthy(svc) else "unhealthy"
            out.append({"name": svc["name"], "state": state, "pid": rec["pid"], "port": svc["port"], "rss_mb": rss_mb(rec["pid"]),
                        "uptime_s": int(time.time() - rec.get("started", time.time()))})
        else:
            out.append({"name": svc["name"], "state": "stale pid file" if rec else ("not installed" if svc["argv"] is None else "down"),
                        "pid": rec["pid"] if rec else None, "port": svc["port"], "rss_mb": 0, "uptime_s": 0})
    return out
