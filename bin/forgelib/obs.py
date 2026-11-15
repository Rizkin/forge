"""Read the event spool: ship it as OTLP/HTTP JSON, and report what is running now. Standard library only; fails open.

The receiver is config `[obs].otlp_url`. It has no default: with the key unset, nothing is sent and no offset moves.
With `[obs].ship_running = true` (default false), a span still open when the shipper runs goes out as `<name> (running)` under a
distinct span id; with it false, open spans are tracked for `summary` only and nothing is sent until they finish. When it finishes, the
finished span goes out under the real id with `forge.supersedes` naming the last running copy, so a receiver that replaces spans
by id and one that does not both show one finished span and a superseded running trail.
"""
import fcntl, hashlib, json, os, subprocess, sys, time, urllib.request
from . import common, events

BIN_DIR = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
RUNNING_EVERY_S = 30
SCOPE = {"name": "forge.obs", "version": "1"}


def otlp_url():
    try:
        return common.load_cfg().get("obs", {}).get("otlp_url") or None
    except Exception:
        return None


def ship_running_cfg():
    """`[obs].ship_running`: send `(running)` copies of open spans. Off unless the config says true."""
    try:
        return common.load_cfg().get("obs", {}).get("ship_running") is True
    except Exception:
        return False


ERROR_POINTS = frozenset({"call.failed", "quota.limit_hit"})
ERROR_OUTCOMES = frozenset({"fail", "error", "infra", "timeout", "killed"})


def status_code(name, attrs):
    """OTLP status: 2 (ERROR) for a failure point, a span with error_class, or a failing outcome; 1 (OK) otherwise."""
    if name in ERROR_POINTS or attrs.get("error_class") or attrs.get("outcome") in ERROR_OUTCOMES:
        return 2
    return 1


def events_dir():
    return os.path.join(events._state_root(), "events")


def _files(root):
    out = []
    for dp, _, fs in os.walk(root):
        for f in sorted(fs):
            if f.endswith(".jsonl"):
                out.append(os.path.join(dp, f))
    return sorted(out)


def _read_from(path, offset):
    """(records, new offset): complete lines only; a garbled line is skipped, a partial last line waits."""
    try:
        size = os.path.getsize(path)
        if offset > size:
            offset = 0
        with open(path, "rb") as f:
            f.seek(offset)
            data = f.read()
    except OSError:
        return [], offset
    end = data.rfind(b"\n") + 1
    recs = []
    for line in data[:end].splitlines():
        try:
            r = json.loads(line)
            if isinstance(r, dict) and r.get("span_id"):
                recs.append(r)
        except ValueError:
            continue
    return recs, offset + end


def _load_state(root):
    st = common.read_json(os.path.join(root, ".shipped.json"), {})
    return {"files": dict(st.get("files") or {}), "open": dict(st.get("open") or {})}


def _nano(t):
    return str(int(round(float(t) * 1e9)))


def _attr(k, v):
    if isinstance(v, bool):
        val = {"boolValue": v}
    elif isinstance(v, int):
        val = {"intValue": str(v)}
    elif isinstance(v, float):
        val = {"doubleValue": v}
    else:
        val = {"stringValue": str(v)}
    return {"key": k, "value": val}


def payload(spans):
    """OTLP/HTTP JSON body: one resource per Forge project, so a receiver can keep one project each."""
    by = {}
    for s in spans:
        by.setdefault(s["project"], []).append(s)
    out = []
    for project, ss in by.items():
        out.append({"resource": {"attributes": [_attr("service.name", "forge"), _attr("openinference.project.name", project)]},
                    "scopeSpans": [{"scope": SCOPE, "spans": [{
                        "traceId": s["trace_id"], "spanId": s["span_id"], **({"parentSpanId": s["parent_id"]} if s.get("parent_id") else {}),
                        "name": s["name"], "kind": 1, "startTimeUnixNano": _nano(s["start"]), "endTimeUnixNano": _nano(s["end"]),
                        "attributes": [_attr(k, v) for k, v in s["attrs"].items()],
                        "status": {"code": status_code(s["name"], s["attrs"])}} for s in ss]}]})
    return {"resourceSpans": out}


def _running_id(sid, n):
    return hashlib.sha256(f"{sid}:run:{n}".encode()).hexdigest()[:16]


def _post(url, body, timeout):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"content-type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if not 200 <= r.status < 300:
            raise OSError(f"receiver answered {r.status}")


def ship(url, root=None, now=None, timeout=5, ship_running=None):
    """Send everything not yet sent. Never raises. {"sent": n} on success; {"sent": 0, "error": ...} keeps every offset.
    `ship_running` None reads `[obs].ship_running` (default off): open spans are then tracked but no `(running)` copy is sent."""
    root = root or events_dir()
    now = time.time() if now is None else now
    ship_running = ship_running_cfg() if ship_running is None else bool(ship_running)
    if not url:
        return {"sent": 0, "skipped": "no receiver configured"}
    try:
        os.makedirs(root, exist_ok=True)
        lock = open(os.path.join(root, ".ship.lock"), "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"sent": 0, "skipped": "another ship is running"}
        state = _load_state(root)
        opened, spans = state["open"], []
        for path in _files(root):
            rel = os.path.relpath(path, root)
            recs, state["files"][rel] = _read_from(path, int(state["files"].get(rel, 0)))
            for r in recs:
                sid, typ, ts = r["span_id"], r.get("type"), float(r.get("ts") or 0)
                if typ == "start":
                    opened[sid] = {"start": r, "hb": ts, "n": opened.get(sid, {}).get("n", 0), "last": opened.get(sid, {}).get("last"),
                                   "run_ts": opened.get(sid, {}).get("run_ts")}
                elif typ == "heartbeat" and sid in opened:
                    opened[sid]["hb"] = max(opened[sid]["hb"], ts)
                elif typ == "end" and sid in opened:
                    o = opened.pop(sid)
                    a = dict(o["start"].get("attrs") or {}, **(r.get("attrs") or {}))
                    if o.get("last"):
                        a["forge.supersedes"] = o["last"]
                    spans.append({**{k: o["start"].get(k) for k in ("project", "trace_id", "parent_id", "name")}, "span_id": sid,
                                  "start": o["start"]["ts"], "end": ts, "attrs": a})
                elif typ == "point":
                    spans.append({**{k: r.get(k) for k in ("project", "trace_id", "parent_id", "name")}, "span_id": sid,
                                  "start": ts, "end": ts, "attrs": r.get("attrs") or {}})
        for sid, o in opened.items():
            if not ship_running:
                break
            if o.get("run_ts") is not None and now - o["run_ts"] < RUNNING_EVERY_S:
                continue
            st = o["start"]
            attrs = dict(st.get("attrs") or {})
            hb = bool(attrs.get("forge.hb"))
            attrs["forge.running"] = True
            if hb and now - o["hb"] > events.STALE_S:
                attrs["forge.stale"] = True
            if o.get("last"):
                attrs["forge.supersedes"] = o["last"]
            o["n"] = int(o.get("n", 0)) + 1
            o["last"] = _running_id(sid, o["n"])
            o["run_ts"] = now
            spans.append({**{k: st.get(k) for k in ("project", "trace_id", "parent_id")}, "name": f"{st['name']} (running)",
                          "span_id": o["last"], "start": st["ts"], "end": o["hb"] if hb else now, "attrs": attrs})
        if spans:
            _post(url, payload(spans), timeout)
        common.write_atomic(os.path.join(root, ".shipped.json"), json.dumps(state))
        return {"sent": len(spans)}
    except Exception as ex:
        common.log_error("obs.ship", ex)
        return {"sent": 0, "error": type(ex).__name__}


def _alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except (PermissionError, ValueError, TypeError, OverflowError):
        return True


def summary(root=None, now=None, url=None):
    """What is running, how big the spool is, how much is unshipped. Reads the spool only; no network."""
    root = root or events_dir()
    now = time.time() if now is None else now
    state = _load_state(root)
    files = _files(root)
    opened, nbytes, unshipped = {}, 0, 0
    for path in files:
        rel = os.path.relpath(path, root)
        nbytes += os.path.getsize(path)
        recs, _ = _read_from(path, 0)
        unshipped += len(_read_from(path, int(state["files"].get(rel, 0)))[0])
        for r in recs:
            sid, typ, ts = r["span_id"], r.get("type"), float(r.get("ts") or 0)
            if typ == "start":
                opened[sid] = {"start": r, "hb": ts}
            elif typ == "heartbeat" and sid in opened:
                opened[sid]["hb"] = max(opened[sid]["hb"], ts)
            elif typ == "end":
                opened.pop(sid, None)
    running = []
    for sid, o in opened.items():
        st = o["start"]
        hb = bool((st.get("attrs") or {}).get("forge.hb"))
        running.append({"project": st.get("project"), "task": st.get("task"), "name": st.get("name"), "span_id": sid,
                        "trace_id": st.get("trace_id"), "elapsed_min": int((now - float(st["ts"])) // 60),
                        "stale": hb and now - o["hb"] > events.STALE_S,
                        "owner_dead": bool(st.get("pid")) and not _alive(st["pid"])})
    running.sort(key=lambda r: (r["project"] or "", r["task"] or "", r["elapsed_min"]), reverse=False)
    out = {"receiver": url, "files": len(files), "bytes": nbytes, "unshipped": unshipped, "running": running, "orphans": []}
    try:
        from . import reap
        out["orphans"] = [{k: p[k] for k in ("pid", "cmd", "elapsed_s", "cwd")} for p in reap.find(orphans_only=True)]
    except Exception:
        pass
    return out


def render_md(s):
    lines = ["## Running now"]
    if not s["running"] and not s["orphans"]:
        return "\n".join(lines + ["- nothing running"]) + "\n"
    for r in s["running"]:
        flag = (" STALE" if r["stale"] else "") + (" (owner process gone)" if r["owner_dead"] else "")
        lines.append(f"- {r['name']} · {r['project']}/{r['task']} · {r['elapsed_min']} min{flag}")
    for p in s["orphans"]:
        lines.append(f"- orphan process {p['pid']} ({p['cmd']}) · {int(p['elapsed_s'] // 60)} min")
    return "\n".join(lines) + "\n"


def ship_detached():
    """Start `bin/obs ship` in the background, fail-open. Only when a receiver is configured. The run marker is dropped from its
    env so the reaper of the run that started it never counts it as that run's process."""
    try:
        if not otlp_url():
            return
        env = {k: v for k, v in os.environ.items() if k not in ("FORGE_RUN_ID", "FORGE_OWNER_PID", "FORGE_RUN_PARENTS")}
        log = open(os.path.join(common.state_dir(), "background.log"), "a")
        subprocess.Popen([sys.executable, os.path.join(BIN_DIR, "obs"), "ship"], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                         env=env, start_new_session=True)
    except Exception as ex:
        common.log_error("obs.ship_detached", ex)
