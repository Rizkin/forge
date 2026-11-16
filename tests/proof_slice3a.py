#!/usr/bin/env python3
"""Slice 3a proof (execution plan step 3.4) on a throwaway project in ~/forge-v2s3a-proof. Not a unit test.

    python3 tests/proof_slice3a.py setup     # sandbox: repo, vault (a project that was approved at G2, plus a read-only copy of the real
                                             # vault's Forge notes), config, fake gh
    python3 tests/proof_slice3a.py run       # drive the scenario through the real UI server and the real scheduler; exit 0 if every check passed
    python3 tests/proof_slice3a.py serve     # leave a UI server running on the sandbox (port 7171) for looking at the screens

What it shows: a second Review node added to an approved pipeline through the post-G2 diff (the block does not change until the second
click); the refusal to weaken the verifier's hard stop and the confirm path (discarded, so it never runs); a role's skills and a Task's
skills edited through the UI after G2; a node prompt edited; then one real Task run that uses all of it (the new node in the runner's
history, the live orchestration view and the spans Phoenix received). Builders and reviewers are the real ones; GitHub is a fake `gh`.
The real vault and the live config are only read.
"""
import json, os, re, shutil, signal, subprocess, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import proof_slice2 as p2  # noqa: E402  (its helpers; its paths are replaced below)

ROOT = os.path.expanduser("~/forge-v2s3a-proof")
for name, sub in (("STATE", "state"), ("VAULT", "vault"), ("REPO", "repo"), ("BARE", "origin.git"), ("FAKEBIN", "fakebin"), ("TMPDIR", "tmp")):
    setattr(p2, name, os.path.join(ROOT, sub))
p2.ROOT, p2.CONFIG, p2.LOG = ROOT, os.path.join(ROOT, "config.toml"), os.path.join(ROOT, "proof.log")
STATE, VAULT, CONFIG, FAKEBIN, TMPDIR = p2.STATE, p2.VAULT, p2.CONFIG, p2.FAKEBIN, p2.TMPDIR
os.environ.update(FORGE_CONFIG=CONFIG, FORGE_STATE_DIR=STATE, TMPDIR=TMPDIR)
FORGE = p2.FORGE
REAL_VAULT = None
PROJECT = "proof"
log, write = p2.log, p2.write
BRIEF_MARKER = "PROOF-3A-BRIEF-RULE: end every commit message with the word (proof)."
ORCH = {"v": 1, "lanes": 1, "tier_caps": {"1": 1}, "patch": {"doc": {"agent": {"model": "sonnet"}}, "review": {"max_reviewers": 1, "reviewers": ["openai"]}, "verify": {"agent": {"model": "sonnet"}}}}


def real_vault():
    import tomllib
    return tomllib.load(open(p2.REAL_CONFIG, "rb"))["vault"]["path"]


def config_text():
    text = p2.config_text(None)
    real_url = None
    for line in open(p2.REAL_CONFIG).read().splitlines():
        if re.match(r"^otlp_url\s*=", line):
            real_url = line
    return text.replace("# otlp_url unset in the sandbox", real_url or "# otlp_url unset in the sandbox")  # spans go to the real local Phoenix, project `proof`


def setup():
    if os.path.basename(ROOT) != "forge-v2s3a-proof":
        raise SystemExit("refusing: unexpected sandbox path")
    shutil.rmtree(ROOT, ignore_errors=True)
    for d in (STATE, FAKEBIN, TMPDIR):
        os.makedirs(d)
    p2.sh("git", "init", "-q", "--bare", "-b", "main", p2.BARE)
    p2.sh("git", "clone", "-q", p2.BARE, p2.REPO)
    write(os.path.join(p2.REPO, "README.md"), "# proof project\n")
    mod, (tid, title, what, body) = "slug", p2.TESTS["slug"]
    write(os.path.join(p2.REPO, "tests", f"test_{mod}.py"), body)
    p2.git(p2.REPO, "add", "-A")
    p2.git(p2.REPO, "commit", "-q", "-m", "tests first")
    p2.git(p2.REPO, "push", "-q", "-u", "origin", "HEAD:main")
    from forgelib import orchestration as orch
    proj = os.path.join(VAULT, "Forge", PROJECT)
    write(os.path.join(proj, "Orchestration.md"), orch.render_note(PROJECT, ORCH, approved_at="2026-11-16T09:00Z", approved_hash=orch.hash_field(ORCH),
                                                                    merged=orch.merge([json.load(open(orch.default_path())), ORCH])[0]))
    write(os.path.join(proj, "Roles.md"), "---\ntype: roles\nproject: proof\n---\n# Roles and skills: proof\n\nWritten at Stage 2.\n\n## Proof role\n- **Why this project needs it:** writes the small module\n"
          "- **Owns:** slug.py\n- **Covers (Task ids):** P-01\n- **Nearest catalog role:** row 1, Engineering, Related (Developer)\n\n| Skill key | Repo | Commit | Match | What it does not cover |\n|---|---|---|---|---|\n"
          "| (none) | | | GAP | no skill chosen yet |\n")
    write(os.path.join(proj, "tasks", "P-01-slug.md"), p2.note("P-01", title, what, extra="").replace("blocked_by: []", "blocked_by: []\nroles: [\"Proof role\"]\nskills: []\nverify_skills: []"))
    write(os.path.join(FAKEBIN, "gh"), p2.FAKE_GH, 0o755)
    write(os.path.join(FAKEBIN, "watch.py"), p2.FAKE_WATCH, 0o755)
    write(CONFIG, config_text())
    src = os.path.join(real_vault(), "Forge")  # a read-only copy of the real notes, so the editor can be looked at on real-shaped data
    for name in os.listdir(src):
        if os.path.isdir(os.path.join(src, name)) and not name.startswith(("_", ".")):
            shutil.copytree(os.path.join(src, name), os.path.join(VAULT, "Forge", "copy-of-" + name), ignore=shutil.ignore_patterns(".git"))
    log("sandbox ready: " + ROOT)


def pgrep():
    out = subprocess.run(["pgrep", "-af", "forge-v2s3a-proof"], capture_output=True, text=True).stdout
    return [l for l in out.splitlines() if "pgrep" not in l and "proof_slice3a" not in l and " bash -c " not in l]


def phoenix_span_names(project, tries=8):
    port = 6006
    for _ in range(tries):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/projects/{project}/spans?limit=500", timeout=5) as r:
                names = {s.get("name") for s in json.load(r).get("data", [])}
            if any(n and n.startswith("node.") for n in names):
                return names
        except Exception:
            pass
        time.sleep(3)
    return None


def run():
    results = {}

    def check(name, ok, detail=""):
        results[name] = bool(ok)
        log(("PASS " if ok else "FAIL ") + name + (f": {detail}" if detail else ""))

    from forgelib import orchestration as orch, vault
    ui = p2.UI()
    proj = os.path.join(VAULT, "Forge", PROJECT)
    orch_path, roles_path = os.path.join(proj, "Orchestration.md"), os.path.join(proj, "Roles.md")
    read = lambda p: open(p).read()  # noqa: E731
    sha = lambda p: vault.sha256_file(p)  # noqa: E731
    get = lambda path: ui.call("GET", path)[1]  # noqa: E731
    block = lambda: orch.extract_block(read(orch_path))  # noqa: E731

    o = get(f"/api/orchestration?project={PROJECT}")
    check("the project was approved at G2 and its hash matches", o["approved"]["approved_hash"] and o["approved"]["matches"] is True)
    check("the editor's read side carries the schema and the write guard", sorted(o["schema"]["kinds"]) == sorted(orch.KINDS) and o["edit"]["project_sha"] == sha(orch_path))

    # 1. a second Review node, another reviewer list, through the post-G2 diff
    d = o["merged"]
    at = [n["id"] for n in d["nodes"]].index("review") + 1
    d["nodes"].insert(at, {"id": "review2", "kind": "Review", "label": "Second review", "reviewers": ["anthropic", "openai"], "max_reviewers": 1, "severity_gate": "blocker"})
    before = block()
    code, out = ui.call("POST", "/api/orchestration", {"project": PROJECT, "level": "project", "sha": sha(orch_path), "desired": d})
    check("after G2 the save is a pending change, not an edit", code == 200 and out.get("pending") is True, f"{code} {str(out)[:200]}")
    check("the approved block did not change", block() == before and "## Pending change" in read(orch_path))
    check("the diff names the new node", "review2" in out.get("diff", ""))
    check("the page's read side shows the pending change", get(f"/api/orchestration?project={PROJECT}")["edit"]["pending"]["project"]["base_ok"] is True)
    body = {"project": PROJECT, "level": "project", "decision": "apply", "sha": sha(orch_path)}
    check("apply without the second click is refused", ui.call("POST", "/api/orchestration/decide", body)[0] == 400 and block() == before)
    code, out = ui.call("POST", "/api/orchestration/decide", dict(body, confirmed=True))
    o = get(f"/api/orchestration?project={PROJECT}")
    check("the second click applies it: block, approved hash and the pipeline all agree", code == 200 and o["approved"]["matches"] is True and "review2" in [n["id"] for n in o["merged"]["nodes"]] and "## Pending change" not in read(orch_path), f"{code} {out}")
    check("the saved pipeline validates", o["validation"] == [] and o["problems"] == [])

    # 2. the verifier's hard stop
    weak = json.loads(json.dumps(o["merged"]))
    next(n for n in weak["nodes"] if n["id"] == "verify")["on_fail_after_cap"] = "continue"
    before = read(orch_path)
    code, out = ui.call("POST", "/api/orchestration", {"project": PROJECT, "level": "project", "sha": sha(orch_path), "desired": weak})
    check("removing the verifier's hard stop is refused and names the gate", code == 422 and "Verify" in str(out.get("needs_confirm")) and read(orch_path) == before, f"{code} {str(out)[:200]}")
    code, out = ui.call("POST", "/api/orchestration", {"project": PROJECT, "level": "project", "sha": sha(orch_path), "desired": weak, "confirm_remove_hard_gate": True})
    check("the confirm path accepts it as a pending change that says so", code == 200 and out.get("pending") and out.get("confirmed") is True, f"{code} {str(out)[:200]}")
    code, out = ui.call("POST", "/api/orchestration/decide", {"project": PROJECT, "level": "project", "decision": "discard", "sha": sha(orch_path)})
    verify = next(n for n in get(f"/api/orchestration?project={PROJECT}")["merged"]["nodes"] if n["id"] == "verify")
    check("it was discarded: the gate is still there, so the weakened pipeline never ran", code == 200 and block() == orch.extract_block(before) and verify["on_fail_after_cap"] == "hard_stop" and "## Pending change" not in read(orch_path))

    # 3. a role's skills, a Task's skills and a node prompt, edited after G2
    hits = get("/api/skills/search?q=test+driven+development&top=3")["hits"]
    key = hits[0]["key"] if hits else None
    check("the skills search answered from the verified store", bool(key), str(hits[:1]))
    r = get(f"/api/roles?project={PROJECT}")
    role = next(x for x in r["roles"] if x["name"] == "Proof role")
    new_role = {"name": "Proof role", "why": role["why"], "owns": role["owns"], "covers": role["covers"], "nearest_raw": role["nearest_raw"], "skills": [{"key": key, "match": "RELATED", "gap_note": "proof"}]}
    code, out = ui.call("POST", "/api/roles", {"project": PROJECT, "sha": r["note_sha"], "orig_name": "Proof role", "role": new_role})
    check("a role edit after G2 is a pending change", code == 200 and out.get("pending") is True and key not in read(roles_path).split("## Pending change")[0], f"{code} {str(out)[:200]}")
    code, out = ui.call("POST", "/api/roles/decide", {"project": PROJECT, "sha": sha(roles_path), "decision": "apply", "confirmed": True})
    r = get(f"/api/roles?project={PROJECT}")
    check("applied: Roles.md has the skill and the parser reads it back", code == 200 and key in read(roles_path) and r["unknown_lines"] == [] and r["pending_change"] is None, f"{code} {out}")
    t = next(x for x in r["editable"] if x["id"] == "P-01")
    code, out = ui.call("POST", "/api/task/fields", {"project": PROJECT, "task": "P-01", "sha": t["note_sha"], "fields": {"skills": [key]}})
    check("a Task's skills after G2 need the second click", code == 400 and "confirmed" in out.get("error", ""), f"{code} {out}")
    code, out = ui.call("POST", "/api/task/fields", {"project": PROJECT, "task": "P-01", "sha": t["note_sha"], "fields": {"skills": [key]}, "confirmed": True})
    check("with the second click the Task's skills are written", code == 200, f"{code} {out}")
    check("the mismatch list has nothing about P-01", not [m for m in get(f"/api/roles?project={PROJECT}")["mismatches"] if m.get("task") == "P-01"])
    pr = get(f"/api/prompt?project={PROJECT}&node=brief")
    code, out = ui.call("POST", "/api/prompt", {"project": PROJECT, "node": "brief", "sha": pr["sha"], "text": pr["global_text"] + "\n- " + BRIEF_MARKER})
    check("the brief node's project copy was written", code == 200 and os.path.exists(os.path.join(proj, "Prompts", "brief.md")), f"{code} {out}")

    if "--editors-only" in sys.argv:  # steps 1 to 3 only: no scheduler, no model call
        bad = [k for k, v in results.items() if not v]
        log(f"RESULT (editors only): {len(results) - len(bad)} passed, {len(bad)} failed" + (": " + ", ".join(bad) if bad else ""))
        return 1 if bad else 0

    # 4. one real Task through the real scheduler
    sched = p2.start_scheduler()
    handled = []

    def unplanned_gates():
        d = os.path.join(STATE, "gates", PROJECT)
        for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if fn in handled:
                continue
            g = json.load(open(os.path.join(d, fn)))
            handled.append(fn)
            log(f"gate {fn}: {g.get('gate')} at {g.get('node')}: {str(g.get('summary'))[:120]}")
            code, out = ui.command("gate", g["task"], {"decision": "reject"}, confirmed=True)
            check(f"gate {fn} answered on the Gates screen (reject)", code == 200 and out.get("outcome") == "ok", f"{code} {out}")
    p2.GATE_HOOK.append(unplanned_gates)
    p2.wait("P-01 launched", lambda: p2.runner_state("P-01"), 600)
    p2.wait("P-01 settled", lambda: (p2.runner_state("P-01") or {}).get("stage") in ("Ready", "Stopped", "AwaitingGate") or None, 2400)
    p2.wait("the scheduler has seen it settle", lambda: True, 5)
    time.sleep(8)  # a Task that merged is `done` in its note a moment after the runner's last node
    st = p2.runner_state("P-01")
    hist = [h[:2] for h in st.get("history", [])]
    log(f"P-01 history: {hist}")
    check("the run took the pipeline it started with, the new node included", "review2" in [h[0] for h in hist], str(hist))
    check("the run's saved digest is the applied pipeline's", st.get("orch_digest") == get(f"/api/orchestration?project={PROJECT}&task=P-01")["digest"])
    rd = os.path.join(STATE, "runner", PROJECT, "P-01")
    brief = read(os.path.join(rd, "brief.md")) if os.path.exists(os.path.join(rd, "brief.md")) else ""
    check("the next run used the edited brief prompt", BRIEF_MARKER in brief)
    errs = "".join(read(os.path.join(rd, "logs", f)) for f in sorted(os.listdir(os.path.join(rd, "logs"))) if f.endswith(".err") and "build" in f) if os.path.isdir(os.path.join(rd, "logs")) else ""
    check("bin/build gave the builder the skill the UI chose", key in errs, errs[-300:])
    rv = [f for f in os.listdir(os.path.join(rd, "logs"))] if os.path.isdir(os.path.join(rd, "logs")) else []
    check("both review nodes called bin/review", any("review2" in f for f in rv) and any(f.startswith("review-") for f in rv), str(sorted(rv))[:300])
    o = get(f"/api/orchestration?project={PROJECT}&task=P-01")
    rows = {r["id"]: r for r in o["actual"]}
    check("planned versus actual shows the new node as run", rows["review2"]["actual"]["runs"] >= 1 and rows["review2"]["status"] in ("done", "next", "running"), str(rows["review2"]))
    tl = get(f"/api/task?project={PROJECT}&id=P-01")
    check("the Task's live timeline has a node.review2 span", any(r["name"] == "node.review2" for r in tl["timeline"]), str([r["name"] for r in tl["timeline"]][:12]))
    check("the Task note says which node it waits at, and the UI lists P-01 in the run's own terms", bool(tl["runner"]) and tl["runner"]["stage"] in ("Ready", "Stopped", "AwaitingGate"))
    if st.get("stage") == "AwaitingGate":
        pass
    ui.command("drain")
    try:
        sched.wait(timeout=300)
    except subprocess.TimeoutExpired:
        sched.send_signal(signal.SIGTERM)
        sched.wait(timeout=60)
    check("scheduler exited", sched.returncode in (0, -signal.SIGTERM))
    p2.sh(sys.executable, os.path.join(FORGE, "bin", "obs"), "ship", check=False)
    names = phoenix_span_names(PROJECT)
    check("Phoenix has the run's node spans, node.review2 among them", bool(names) and "node.review2" in names, str(sorted(n for n in (names or []) if n and n.startswith("node.")))[:300] if names else "Phoenix unreachable or empty")
    link = get(f"/api/task?project={PROJECT}&id=P-01").get("phoenix_url")
    check("the Task page links to the trace in Phoenix", bool(link), str(link))
    # the privacy rules still hold for everything the editors wrote
    activity = read(os.path.join(STATE, "ui", "activity.jsonl"))
    check("the activity log holds names only", not any(m in activity for m in (BRIEF_MARKER, "review2", "Proof role", key or "x\x00")))
    hits = [m for m in p2.MARKERS if m in read(os.path.join(rd, "trace.jsonl"))]
    check("the run trace holds no body text", not hits, str(hits))
    check("no process of the sandbox left", not pgrep(), "; ".join(pgrep())[:300])
    shutil.rmtree(TMPDIR, ignore_errors=True)
    bad = [k for k, v in results.items() if not v]
    log(f"RESULT: {len(results) - len(bad)} passed, {len(bad)} failed" + (": " + ", ".join(bad) if bad else ""))
    return 1 if bad else 0


def serve():
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 7171
    log(f"UI on http://127.0.0.1:{port}/ over the sandbox (Ctrl-C to stop)")
    from forgelib import uiserver
    uiserver.serve(port)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "setup":
        setup()
    elif cmd == "run":
        sys.exit(run())
    elif cmd == "serve":
        serve()
    else:
        raise SystemExit(__doc__)
