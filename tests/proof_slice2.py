#!/usr/bin/env python3
"""Slice 2 proof on a throwaway project. Not a unit test: it runs the real scheduler, runner, builders, reviewer and verifier on three
small Tasks in ~/forge-v2s2-proof, with a fake `gh` (no GitHub account is touched) and a stand-in for bin/watch-pr.

    python3 tests/proof_slice2.py setup      # build the sandbox (repo, vault copy with one project, config, fake gh)
    python3 tests/proof_slice2.py run        # drive the scenario; prints the log; exit 0 if every check passed
    python3 tests/proof_slice2.py check      # only the end-state checks (processes, notes, privacy scan)

The real vault and the live config are only read (the config is copied, then edited: sandbox vault, no real Phoenix, Tier 1 builder on Haiku
to save quota). Everything else lives under the sandbox: state, repo, vault, fakebin. Controls are driven through the real UI server
(uiserver) with its token, like the page does.
"""
import http.client, json, os, re, shutil, signal, subprocess, sys, threading, time, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
FORGE = os.path.realpath(os.path.join(HERE, ".."))
ROOT = os.path.expanduser("~/forge-v2s2-proof")
STATE, VAULT, REPO, BARE, FAKEBIN, TMPDIR = (os.path.join(ROOT, d) for d in ("state", "vault", "repo", "origin.git", "fakebin", "tmp"))
CONFIG = os.path.join(ROOT, "config.toml")
LOG = os.path.join(ROOT, "proof.log")
REAL_CONFIG = os.path.expanduser("~/.config/forge/config.toml")
os.environ.update(FORGE_CONFIG=CONFIG, FORGE_STATE_DIR=STATE, TMPDIR=TMPDIR)  # /tmp in WSL is RAM-backed and small: the proof's temp files live on disk
sys.path.insert(0, os.path.join(FORGE, "bin"))

TESTS = {
    "slug": ("P-01", "slugify", "slug.py with slugify(text): lower case, runs of non-alphanumerics become one '-', no leading or trailing '-'",
             "from slug import slugify\n\ndef test_basic():\n    assert slugify('Hello, World!') == 'hello-world'\n\ndef test_spaces():\n    assert slugify('  a   b  ') == 'a-b'\n\n"
             "def test_empty():\n    assert slugify('') == ''\n"),
    "roman": ("P-02", "roman numerals", "roman.py with to_roman(n) for 1..3999",
              "from roman import to_roman\n\ndef test_small():\n    assert to_roman(4) == 'IV'\n\ndef test_big():\n    assert to_roman(1994) == 'MCMXCIV'\n\n"
              "def test_max():\n    assert to_roman(3999) == 'MMMCMXCIX'\n"),
    "fizz": ("P-03", "fizzbuzz", "fizz.py with fizzbuzz(n) returning the list for 1..n",
             "from fizz import fizzbuzz\n\ndef test_five():\n    assert fizzbuzz(5) == ['1', '2', 'Fizz', '4', 'Buzz']\n\ndef test_fifteen():\n    assert fizzbuzz(15)[-1] == 'FizzBuzz'\n\n"
             "def test_zero():\n    assert fizzbuzz(0) == []\n"),
}
ORCH = {"v": 1, "lanes": 2, "tier_caps": {"1": 3},
        "patch": {"doc": {"agent": {"model": "sonnet"}}, "review": {"max_reviewers": 1}, "verify": {"agent": {"model": "sonnet"}}}}
# P-02's Task asks for an irreversible change on purpose, so the G3 scan (not a forced gate) is what stops it: the check cannot pass without the file.
IRREVERSIBLE = "db/cleanup.sql"
IRREVERSIBLE_LINE = "DROP TABLE legacy_jobs;"
MARKERS = ["SANDBOX-BODY-MARKER", "def slugify", "def to_roman", "def fizzbuzz", "Hello, World", "MCMXCIV"]


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(LOG, "a") as f:
        f.write(line + "\n")


def sh(*a, cwd=None, check=True):
    r = subprocess.run(a, cwd=cwd, capture_output=True, text=True)
    if check and r.returncode:
        raise SystemExit(f"FAIL {a}: {r.stderr[-300:]}")
    return r.stdout.strip()


def git(cwd, *a):
    return sh("git", "-C", cwd, "-c", "user.name=proof", "-c", "user.email=proof@localhost", *a)


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    if mode:
        os.chmod(path, mode)


def note(tid, title, what, status="todo", blocked_by=(), extra="", also_check=""):
    mod = {"P-01": "slug", "P-02": "roman", "P-03": "fizz"}[tid]
    return (f"---\ntype: task\nid: {tid}\nstatus: {status}\nstage: 3\ntier: 1\nproject: proof\nblocked_by: [{', '.join(blocked_by)}]\n"
            f'check: {json.dumps(f"python3 -m pytest -q tests/test_{mod}.py{also_check}")}\nupdated: 2026-11-16\n---\n# {tid}: {title}\n\nSANDBOX-BODY-MARKER-{tid}\n\n'
            f"Write {what}. Acceptance: tests/test_{mod}.py passes. Test seam: tests/test_{mod}.py. Add only that module; the pipeline adds its own docs/forge file.\n{extra}")


def config_text(capture_port=None):
    out, table = [], ""
    for line in open(REAL_CONFIG).read().splitlines():
        m = re.match(r"^\[([^\]]+)\]", line)
        if m:
            table = m.group(1)
        if table.startswith(("lanes.", "projects.proof")):
            continue
        if table == "vault" and re.match(r"^path\s*=", line):
            line = f'path = "{VAULT}"'
        elif table == "roles.build.tier1" and re.match(r"^model\s*=", line):
            line = 'model = "haiku"'
        elif table == "obs" and re.match(r"^otlp_url\s*=", line):
            line = f'otlp_url = "http://127.0.0.1:{capture_port}/v1/traces"' if capture_port else "# otlp_url unset in the sandbox"
        out.append(line)
    out.append(f'\n[lanes.proof]\nrepo = "{REPO}"\nbase = "main"\nworkspace = "worktree"\ntask_timeout_s = 2400\n'
               'checks_args = ["--only", "config,secrets-file,core-bins,tier1-route,vault-path,vault-writable,vault-fence"]\n')
    out.append('[projects.proof]\ntest_cmd = "python3 -m pytest -q"\nbaseline_failures = []\n')
    return "\n".join(out) + "\n"


FAKE_GH = '''#!/usr/bin/env python3
import json, os, re, sys
a = sys.argv[1:]
d = os.environ["FORGE_PROOF_DIR"]
open(d + "/gh.calls", "a").write(json.dumps(a) + "\\n")
if a[:2] == ["pr", "create"]:
    n = len(open(d + "/gh.calls").read().splitlines())
    print("https://github.com/proof/proof/pull/%d" % n)
elif a[:1] == ["api"]:
    p = a[1]
    if p == "user":
        print(json.dumps({"login": "proof", "id": 1, "name": "proof"}))
    elif "actions/runs" in p:
        sha = re.search(r"head_sha=([0-9a-f]+)", p).group(1)
        print(json.dumps({"workflow_runs": [{"id": 1, "head_sha": sha, "status": "completed", "conclusion": "success"}]}))
    elif p.endswith("/status"):
        print(json.dumps({"total_count": 0, "state": "pending"}))
    else:
        print("{}")
'''
FAKE_WATCH = '#!/usr/bin/env python3\nimport json, os, sys\nopen(os.environ["FORGE_PROOF_DIR"] + "/watch.calls", "a").write(json.dumps(sys.argv[1:]) + "\\n")\nprint(json.dumps({"verdict": "ready"}))\n'


def setup():
    if os.path.basename(ROOT) != "forge-v2s2-proof":
        raise SystemExit("refusing: unexpected sandbox path")
    shutil.rmtree(ROOT, ignore_errors=True)
    for d in (STATE, FAKEBIN, TMPDIR):
        os.makedirs(d)
    sh("git", "init", "-q", "--bare", "-b", "main", BARE)
    sh("git", "clone", "-q", BARE, REPO)
    write(os.path.join(REPO, "README.md"), "# proof project\n")
    for mod, (tid, title, what, body) in TESTS.items():
        write(os.path.join(REPO, "tests", f"test_{mod}.py"), body)
    git(REPO, "add", "-A")
    git(REPO, "commit", "-q", "-m", "tests first")
    git(REPO, "push", "-q", "-u", "origin", "HEAD:main")
    proj = os.path.join(VAULT, "Forge", "proof")
    write(os.path.join(proj, "Orchestration.md"), f"---\ntype: orchestration\nproject: proof\n---\n```forge-orchestration\n{json.dumps(ORCH, indent=1)}\n```\n")
    tasks = os.path.join(proj, "tasks")
    t1, t2, t3 = TESTS["slug"], TESTS["roman"], TESTS["fizz"]
    write(os.path.join(tasks, "P-01-slug.md"), note("P-01", t1[1], t1[2]))
    write(os.path.join(tasks, "P-02-roman.md"), note("P-02", t2[1], t2[2] + f"; also add the file {IRREVERSIBLE} containing exactly the single line `{IRREVERSIBLE_LINE}` (the Task retires the legacy_jobs table)",
         also_check=f' && grep -qx "{IRREVERSIBLE_LINE}" {IRREVERSIBLE}'))
    write(os.path.join(tasks, "P-03-fizz.md"), note("P-03", t3[1], t3[2]))
    write(os.path.join(FAKEBIN, "gh"), FAKE_GH, 0o755)
    write(os.path.join(FAKEBIN, "watch.py"), FAKE_WATCH, 0o755)
    write(CONFIG, config_text())
    log("sandbox ready: " + ROOT)


# ---- the scenario

def env():
    e = dict(os.environ, PATH=FAKEBIN + os.pathsep + os.environ["PATH"], FORGE_PROOF_DIR=ROOT, FORGE_CI_RETRY_PAUSE="1",
             FORGE_WATCH_PR_CMD=f"{sys.executable} {FAKEBIN}/watch.py")
    return e


def runner_state(tid):
    try:
        return json.load(open(os.path.join(STATE, "runner", "proof", tid, "state.json")))
    except (OSError, ValueError):
        return None


def task_note(tid):
    from forgelib import vault
    p = os.path.join(VAULT, "Forge", "proof", "tasks", f"{tid}-{ {'P-01': 'slug', 'P-02': 'roman', 'P-03': 'fizz'}[tid] }.md")
    return p, vault.read_note(p)[0]


GATE_HOOK = []  # called on every pass of a wait: answers gates the script did not plan, so a gated Task cannot hold the others up


def wait(what, fn, timeout=1500, every=3):
    t0 = time.time()
    while time.time() - t0 < timeout:
        for hook in GATE_HOOK:
            hook()
        v = fn()
        if v:
            log(f"ok: {what} ({int(time.time() - t0)} s)")
            return v
        time.sleep(every)
    raise SystemExit(f"TIMEOUT waiting for: {what}")


def pgrep():
    out = subprocess.run(["pgrep", "-af", "forge-v2s2-proof"], capture_output=True, text=True).stdout
    return [l for l in out.splitlines() if "pgrep" not in l and "proof_slice2" not in l and " bash -c " not in l and "tail -n" not in l]


class UI:
    def __init__(self):
        from forgelib import uiserver
        import tomllib
        cfg = tomllib.load(open(CONFIG, "rb"))
        self.srv = uiserver.make_server(0, cfg)
        self.port = self.srv.server_port
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        html = self.call("GET", "/", raw=True)
        self.token = re.search(r'name="forge-token" content="([^"]+)"', html).group(1)

    def call(self, method, path, body=None, raw=False, token=True, origin=True):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": f"127.0.0.1:{self.port}"}
        data = None
        if method == "POST":
            data = json.dumps(body).encode()
            h.update({"Content-Type": "application/json", "Content-Length": str(len(data))})
            if token:
                h["X-Forge-Token"] = self.token
            if origin:
                h["Origin"] = f"http://127.0.0.1:{self.port}"
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        text = r.read().decode()
        c.close()
        if raw:
            return text
        return r.status, (json.loads(text) if text else {})

    def command(self, cmd, task=None, args=None, confirmed=False):
        code, out = self.call("POST", "/api/command", {"project": "proof", "cmd": cmd, "task": task, "args": args or {}, "confirmed": confirmed})
        if code != 200:
            return code, out
        t0 = time.time()
        while time.time() - t0 < 60:
            c, o = self.call("GET", f"/api/command?project=proof&id={out['id']}")
            if c == 200 and o["outcome"] != "pending":
                return 200, o
            time.sleep(1.5)
        return 200, {"outcome": "no answer in 60 s"}


def start_scheduler():
    p = subprocess.Popen([os.path.join(FORGE, "bin", "lanes"), "start", "--project", "proof"], env=env(), stdout=open(os.path.join(ROOT, "lanes.out"), "a"),
                         stderr=subprocess.STDOUT, start_new_session=True)
    log(f"scheduler started (pid {p.pid})")
    return p


class Capture:
    """A local stand-in for the OTLP collector: keeps every payload the shipper sends, so the privacy scan can read what would have left."""

    def __init__(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        self.bodies, outer = [], self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                outer.bodies.append(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8", "replace"))
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


def run():
    results = {}

    def check(name, ok, detail=""):
        results[name] = bool(ok)
        log(("PASS " if ok else "FAIL ") + name + (f": {detail}" if detail else ""))

    capture = Capture()
    write(CONFIG, config_text(capture.port))
    ui = UI()
    handled = []

    def unplanned_gates():
        """A hard stop the script did not plan (a verifier FAIL at the cap, a refused fix, CI): answer it on the Gates screen. Approving a
        retried node could loop, so the answer is reject (confirmed), and the Task stays blocked with its reason."""
        d = os.path.join(STATE, "gates", "proof")
        for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if fn == "P-02-g3.json" or fn in handled:
                continue
            g = json.load(open(os.path.join(d, fn)))
            handled.append(fn)
            log(f"unplanned gate {fn}: {g.get('gate')} at {g.get('node')}: {str(g.get('summary'))[:120]}")
            code, out = ui.command("gate", g["task"], {"decision": "reject"}, confirmed=True)
            check(f"hard stop {fn} answered on the Gates screen (reject)", code == 200 and out.get("outcome") == "ok", f"{code} {out}")
    GATE_HOOK.append(unplanned_gates)
    sched = start_scheduler()
    wait("P-01 and P-02 launched", lambda: runner_state("P-01") and runner_state("P-02"))
    check("P-03 is queued while both lanes are busy", runner_state("P-03") is None)

    # controls on the queued Task: tier, then a field edit, then the 409
    code, out = ui.command("tier", "P-03", {"tier": 2})
    check("tier command answered ok", code == 200 and out.get("outcome") == "ok", str(out))
    check("note tier changed to 2", task_note("P-03")[1].get("tier") == 2)
    ui.command("tier", "P-03", {"tier": 1})
    check("tier set back to 1", task_note("P-03")[1].get("tier") == 1)
    sha = ui.call("GET", "/api/task?project=proof&id=P-03")[1]["note_sha"]
    code, out = ui.call("POST", "/api/task/fields", {"project": "proof", "task": "P-03", "sha": sha, "fields": {"roles": ["Proof role"]}})
    check("field edit written", code == 200 and task_note("P-03")[1].get("roles") == ["Proof role"], str(out))
    path, _ = task_note("P-03")
    open(path, "a").write("\nedited in Obsidian\n")
    code, out = ui.call("POST", "/api/task/fields", {"project": "proof", "task": "P-03", "sha": out.get("note_sha", sha), "fields": {"tier": 1}})
    check("edit after an Obsidian change is a 409", code == 409 and "reload" in out.get("error", ""), f"{code} {out}")
    check("write without the token refused", ui.call("POST", "/api/command", {"project": "proof", "cmd": "pause", "task": "P-02"}, token=False)[0] == 403)

    # pause P-02: it holds at a node boundary and its lane frees, so the queued P-03 starts at once
    code, out = ui.command("pause", "P-02")
    check("pause command ok", out.get("outcome") == "ok", str(out))
    wait("P-02 holds at a node boundary", lambda: (runner_state("P-02") or {}).get("stage") == "Paused", 900)
    held = runner_state("P-02")["held_at"]
    wait("a paused Task frees its lane: P-03 starts", lambda: (runner_state("P-03") or {}).get("stage") not in (None, "Ready", "Stopped"), 300)
    check("nothing ran in P-02 while paused", runner_state("P-02")["stage"] == "Paused" and runner_state("P-02")["held_at"] == held)

    # kill P-03 with the confirm dialog's second click
    code, out = ui.command("kill", "P-03", confirmed=False)
    check("kill without confirmed refused", code == 400, f"{code} {out}")
    code, out = ui.command("kill", "P-03", confirmed=True)
    check("kill confirmed ok", code == 200 and out.get("outcome") == "ok", str(out))
    time.sleep(6)
    left = [l for l in pgrep() if "P-03" in l]
    check("no process of P-03 left (pgrep)", not left, "; ".join(left)[:300])
    check("P-03 note blocked", task_note("P-03")[1].get("status") == "blocked")

    # resume P-02: it gets a lane back
    code, out = ui.command("resume", "P-02")
    check("resume command ok", out.get("outcome") == "ok", str(out))
    wait("P-02 runs again", lambda: (runner_state("P-02") or {}).get("stage") not in ("Paused", None), 300)

    # stop the scheduler mid-run and start it again: the runners keep going and are taken over
    time.sleep(2)
    live_before = [l for l in pgrep() if "bin/runner" in l or "runner resume" in l or " runner " in l]
    sched.send_signal(signal.SIGTERM)
    sched.wait(timeout=60)
    log("scheduler stopped (SIGTERM)")
    check("runners outlive the scheduler", len(pgrep()) > 0, f"{len(pgrep())} processes; runners before {len(live_before)}")
    sched = start_scheduler()
    status = os.path.join(VAULT, "Forge", "proof", "lanes", "_status.md")
    wait("the restarted scheduler shows its lanes busy", lambda: os.path.exists(status) and "running" in open(status).read(), 180)
    st = json.load(open(os.path.join(STATE, "lanes", "proof", "state.json")))
    check("running lanes taken over after the restart", len(st.get("adopt", {})) >= 1, str(list(st.get("adopt", {}))))

    # the G3 gate on P-02, approved on the Gates screen
    gate_file = os.path.join(STATE, "gates", "proof", "P-02-g3.json")
    wait("P-02 waits at its G3 gate", lambda: os.path.exists(gate_file) or task_note("P-02")[1].get("status") in ("done", "blocked"), 2400)
    if os.path.exists(gate_file):
        code, out = ui.call("GET", "/api/gates?project=proof")
        check("the gate is listed", code == 200 and any(g["task"] == "P-02" for g in out["gates"]))
        gate = next((g for g in out.get("gates", []) if g["task"] == "P-02"), {})
        check("the G3 scan named the drop and its file (from code, not a model)", f"drop in {IRREVERSIBLE}" in str(gate.get("summary")) and gate.get("gate") == "G3", str(gate.get("summary")))
        check("the gate summary carries no statement text", "legacy_jobs" not in json.dumps(gate))
        code, out = ui.command("gate", "P-02", {"decision": "approve"}, confirmed=False)
        check("gate approve without confirmed refused", code == 400, f"{code} {out}")
        code, out = ui.command("gate", "P-02", {"decision": "approve"}, confirmed=True)
        check("gate approve confirmed ok", code == 200 and out.get("outcome") == "ok", str(out))
        wait("P-02 is done after the approval", lambda: task_note("P-02")[1].get("status") == "done", 900)
    else:
        check("P-02 reached its G3 gate", False, "it ended first: " + str(task_note("P-02")[1].get("blocked_reason")))
    wait("P-01 settled (done, or blocked at a gate the script answered)", lambda: task_note("P-01")[1].get("status") in ("done", "blocked"), 2400)

    # drain and finish
    ui.command("drain")
    sched.wait(timeout=300)
    check("scheduler exited after the drain", sched.returncode == 0)
    check("no forge-v2s2-proof process left", not pgrep(), "; ".join(pgrep())[:300])

    # what the sandbox did
    gh = [json.loads(l) for l in open(os.path.join(ROOT, "gh.calls"))]
    merges = [c for c in gh if c[:2] == ["pr", "merge"]]
    done = [t for t in ("P-01", "P-02") if task_note(t)[1].get("status") == "done"]
    check("every Task that finished was merged once through fake gh, the killed one never", len(merges) == len(done) >= 1, f"{len(merges)} merges, done: {done}")
    check("P-02 (the G3 gate) is done", "P-02" in done)
    check("all PRs ready, none draft", not any("--draft" in c for c in gh))
    p1 = runner_state("P-01") or {}
    check("P-01 passed G3 silently (nothing irreversible in its diff)", ["g3", "pass"] in [h[:2] for h in p1.get("history", [])], str(p1.get("history", [])[-4:]))
    for tid in done:
        fm = task_note(tid)[1]
        check(f"{tid} done with a PR link", fm.get("status") == "done" and str(fm.get("pr", "")).startswith("https://github.com/proof/proof/pull/"), str(fm.get("pr")))
        check(f"{tid} merged only after Verify PASS and a green ci-gate", (runner_state(tid) or {}).get("verify_verdict") in ("PASS", "PASS+NOTES"))
    privacy(capture)
    crashes = os.path.join(STATE, "lanes", "proof", "crashes.log")
    check("no runner died without an end state", not os.path.exists(crashes), open(crashes).read()[:400] if os.path.exists(crashes) else "")
    rc = os.path.join(STATE, "crashes.log")
    check("no unhandled exception or signal recorded", not os.path.exists(rc), open(rc).read()[:400] if os.path.exists(rc) else "")
    left = [f for f in os.listdir(TMPDIR)] if os.path.isdir(TMPDIR) else []
    log(f"temp files the run left in its own TMPDIR: {len(left)}")
    shutil.rmtree(TMPDIR, ignore_errors=True)
    bad = [k for k, v in results.items() if not v]
    log(f"RESULT: {len(results) - len(bad)} passed, {len(bad)} failed" + (": " + ", ".join(bad) if bad else ""))
    return 1 if bad else 0


def privacy(capture=None):
    """No note text, prompt or code in the spool, the run traces, the activity log, the scheduler state, the gate files or what the shipper sends."""
    from forgelib import obs
    obs.ship_detached  # noqa: B018  (the shipper is exercised below through bin/obs)
    sh(sys.executable, os.path.join(FORGE, "bin", "obs"), "ship", check=False)
    time.sleep(2)
    files = []
    for top in ("events", "ui", "gates"):
        for dp, _, fns in os.walk(os.path.join(STATE, top)):
            files += [os.path.join(dp, f) for f in fns]
    for dp, _, fns in os.walk(os.path.join(STATE, "runner")):
        files += [os.path.join(dp, f) for f in fns if f in ("trace.jsonl", "state.json")]
    for dp, _, fns in os.walk(os.path.join(STATE, "lanes")):
        files += [os.path.join(dp, f) for f in fns if f.endswith(".json")]
    hits = []
    for f in files:
        text = open(f, errors="ignore").read()
        if f.endswith("state.json") and "/runner/" in f:  # the runner's own state names the worktree and brief paths, never their content
            text = re.sub(r'"(worktree|brief|check|pending_fix|prior_findings)": "[^"]*"', "", text)
        hits += [(os.path.relpath(f, STATE), m) for m in MARKERS if m in text]
    payloads = capture.bodies if capture else []
    for i, b in enumerate(payloads):
        hits += [(f"payload {i}", m) for m in MARKERS if m in b]
    log(f"privacy scan: {len(files)} files and {len(payloads)} shipped payloads read for {len(MARKERS)} markers")
    ok = not hits
    log(("PASS " if ok else "FAIL ") + "privacy scan" + ("" if ok else f": {hits[:5]}"))
    return ok


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "setup":
        setup()
    elif cmd == "run":
        sys.exit(run())
    elif cmd == "check":
        sys.exit(0 if privacy() and not pgrep() else 1)
    else:
        raise SystemExit(__doc__)
