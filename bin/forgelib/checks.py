"""Pre-run checks. Safety checks fail CLOSED: an unknown or crashed required check counts as a failure."""
import concurrent.futures as cf, glob, json, os, re, shutil, stat, subprocess, sys, tempfile, threading, time, tomllib, urllib.error, urllib.request
from . import common, ledger, prices, skills, tomledit

REGISTRY = os.path.join(common.FORGE, "reference", "prerequisites.toml")
PING_PROMPT = "Reply with exactly: OK"
ICON = {"pass": "✅ pass", "fail": "⛔ FAIL", "warn": "⚠ warn", "skip": "➖ skip"}
BLOCKING = ("required", "first-use")


def registry():
    with open(REGISTRY, "rb") as f:
        return tomllib.load(f)["check"]


class R(dict):
    def __init__(self, result, detail="", hint="", **extra):
        super().__init__(result=result, detail=common.redact(detail, 160), hint=common.redact(hint, 120), **extra)


# ---------------------------------------------------------------- context

class Ctx:
    def __init__(self, cfg, mode, repo=None, project=None):
        self.cfg, self.mode = cfg, mode
        self.secrets = common.load_secrets()
        self.ttl = cfg.get("telemetry", {}).get("ping_ttl_hours", 24) * 3600
        self.retry = cfg.get("telemetry", {}).get("ping_fail_retry_minutes", 60) * 60
        self.cache_path = os.path.join(common.state_dir(), "pings.json")
        self.cache = common.read_json(self.cache_path, {})
        self.live, self.background, self.required_pings = {}, set(), set()
        self.repo = self.slug = self.project = None
        self.pcfg = {}
        if repo:
            rc, top, _ = common.sh(["git", "-C", repo, "rev-parse", "--show-toplevel"], timeout=5)
            if rc == 0:
                self.repo = top.strip()
                rc, url, _ = common.sh(["git", "-C", self.repo, "remote", "get-url", "origin"], timeout=5)
                self.remote_url = url.strip() if rc == 0 else ""
                m = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(\.git)?$", self.remote_url)
                self.slug = m.group(1) if m else None
        projects = cfg.get("projects", {}) or {}
        if project:
            self.project = project
        elif self.repo:
            self.project = next((n for n, p in projects.items() if self.slug and p.get("remote") == self.slug), None) \
                or (self.slug.split("/")[1] if self.slug else os.path.basename(self.repo))
        self.pcfg = projects.get(self.project, {}) if self.project else {}
        if self.project and not self.slug and self.pcfg.get("remote"):
            self.slug = self.pcfg["remote"]

    def note_rel(self):
        return f"{self.project}/_checks.md" if self.project else "_checks.md"

    def save_cache(self, name, entry):
        cur = common.read_json(self.cache_path, {})
        cur[name] = entry
        self.cache[name] = entry
        common.write_atomic(self.cache_path, json.dumps(cur, indent=1))


# ---------------------------------------------------------------- pings

def _cwd():
    return common.state_dir("ping-cwd")


def _http(url, headers, body, timeout=30):
    """POST JSON (GET when body is None). Never returns request headers, so tokens can't leak into details."""
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data, {"content-type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return 200, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode(errors="replace")[:300]}
    except Exception as e:
        return 0, {"error": str(e)}


QUOTA = re.compile(r"quota|usage limit|rate.?limit|\b429\b|insufficient|balance|limit reached", re.I)


def _fail_detail(text):
    t = common.redact(text, 400)
    m = re.search(r"(monthly usage limit[^.]*|quota[^.]*|usage limit[^.]*|\b40[1-3]\b[^.]*|\b429\b[^.]*|insufficient[^.]*)", t, re.I)
    return (m.group(1) if m else t[-160:]).strip()


def ping_claude(ctx, model):
    rc, out, err = common.sh(["claude", "-p", PING_PROMPT, "--output-format", "json", "--model", model, "--tools", ""],
                             timeout=60, env=common.tier1_env(ctx.secrets), cwd=_cwd())
    res = [o for o in common.json_lines(out) if o.get("type") == "result"] or ([json.loads(out)] if out.strip().startswith("{") else [])
    r = res[-1] if res else {}
    ok = rc == 0 and not r.get("is_error") and "OK" in str(r.get("result", ""))
    mu = r.get("modelUsage") or {}
    served = max(mu, key=lambda k: mu[k].get("outputTokens", 0)) if mu else model
    return ok, ("OK" if ok else _fail_detail(str(r.get("result", "")) + err)), served, ledger.parse("cli:claude", out), "cli:claude"


def ping_tier2(ctx, model=None):
    t2 = ctx.cfg["roles"]["build"]["tier2"]
    env = common.zai_claude_env(ctx.cfg, ctx.secrets)
    if model:
        env.update({k: model for k in ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL")})
    rc, out, err = common.sh(["claude", "-p", PING_PROMPT, "--output-format", "json", "--tools", ""], timeout=90, env=env, cwd=_cwd())
    res = [o for o in common.json_lines(out) if o.get("type") == "result"] or ([json.loads(out)] if out.strip().startswith("{") else [])
    r = res[-1] if res else {}
    ok = rc == 0 and not r.get("is_error") and "OK" in str(r.get("result", ""))
    served = model or t2.get("served_model", "glm")
    usage = [dict(u, model=served, cost_reported=None) for u in ledger.parse("cli:claude", out)]
    merged = {k: sum(u.get(k, 0) for u in usage) for k in ("in", "out", "cache_read", "cache_write")}
    return ok, ("OK" if ok else _fail_detail(str(r.get("result", "")) + err)), served, [dict(merged, exact=True)] if usage else [], "cli:claude-on-zai"


def ping_codex(ctx):
    env = dict(os.environ)
    rc, out, err = common.sh(["codex", "exec", "--json", "--skip-git-repo-check", "-s", "read-only", PING_PROMPT], timeout=90, env=env, cwd=_cwd())
    text = ledger.text_of("cli:codex", out)
    ok = rc == 0 and "OK" in text
    model = ctx.cfg["reviewers"]["openai"].get("model", "detect")
    return ok, "OK" if ok else _fail_detail(err + out[-300:]), model, ledger.parse("cli:codex", out), "cli:codex"


KIMI_USAGE = "https://api.kimi.com/coding/v1/usages"  # the endpoint the Kimi CLI's own usage view calls


def kimi_quota_reset(timeout=6):
    """(reset ISO time, None) for the exhausted Kimi limit, or (None, why). Uses the Kimi CLI's OAuth access token
    in memory only: never printed, logged, refreshed or written. Fail-open."""
    try:
        home = os.path.expanduser(os.environ.get("KIMI_CODE_HOME", "~/.kimi-code"))
        files = sorted(glob.glob(os.path.join(home, "credentials", "*.json")))
        if not files:
            return None, "no Kimi login found"
        with open(files[0]) as f:
            cred = json.load(f)
        if not cred.get("access_token") or (cred.get("expires_at") or 0) <= time.time() + 30:
            return None, "Kimi login token expired; it refreshes on the next kimi run"
        code, data = _http(KIMI_USAGE, {"authorization": "Bearer " + cred["access_token"], "accept": "application/json"}, None, timeout)
        if code != 200:
            return None, f"usage endpoint HTTP {code}"
        out = [v.get("reset_time") for v in (data.get("usages") or {}).values()
               if isinstance(v, dict) and (v.get("used_ratio") or 0) >= 1 and v.get("reset_time")]
        return (max(out), None) if out else (None, "no exhausted limit reported")
    except Exception as ex:
        common.log_error("kimi_quota_reset", ex)
        return None, "usage lookup failed"


def kimi_quota_detail(reset, why):
    if reset:
        return f"Kimi quota exhausted until {reset[:10]} ({reset[11:16]} UTC)"
    return f"Kimi quota exhausted (reset date unavailable: {why})"


def ping_kimi(ctx):
    rc, out, err = common.sh(["kimi", "-p", PING_PROMPT, "--output-format", "stream-json"], timeout=90, cwd=_cwd())
    ok = rc == 0 and "OK" in out
    det = "OK" if ok else _fail_detail(err + out[-300:])
    if not ok and QUOTA.search(err + out):
        det = kimi_quota_detail(*kimi_quota_reset()) + " · quota: " + det
    return ok, det, ctx.cfg["reviewers"]["kimi"].get("model"), [], "cli:kimi"


def ping_zai(ctx):
    z = ctx.cfg["reviewers"]["zai"]
    model = z.get("model_id") or "glm-5.3-flash"
    key = ctx.secrets.get(z.get("key_var", "ZAI_API_TOKEN"), "")
    code, data = _http("https://api.z.ai/api/anthropic/v1/messages", {"anthropic-version": "2023-06-01", "x-api-key": key, "authorization": "Bearer " + key},
                       {"model": model, "max_tokens": 5, "messages": [{"role": "user", "content": PING_PROMPT}]})
    ok = code == 200 and bool(data.get("content"))
    return ok, "OK" if ok else f"HTTP {code}: {_fail_detail(str(data.get('error')))}", model, ledger.parse("http:anthropic", json.dumps(data)), "http:anthropic-zai"


def ping_opencode(ctx):
    t3 = ctx.cfg["roles"]["build"]["tier3"]
    b = t3.get("opencode_bin", "")
    env = dict(os.environ, OPENCODE_API_KEY=ctx.secrets.get(t3.get("opencode_key_var", "OPENCODE_API_TOKEN"), ""),
               PATH=os.path.dirname(b) + os.pathsep + os.environ.get("PATH", ""))
    rc, out, err = common.sh([b, "run", "--format", "json", "-m", t3["opencode_model"], PING_PROMPT], timeout=90, env=env, cwd=_cwd())
    text = ledger.text_of("cli:opencode", out)
    ok = rc == 0 and "OK" in text
    return ok, "OK" if ok else _fail_detail(err + out[-300:]), t3["opencode_model"], ledger.parse("cli:opencode", out), "cli:opencode"


def ping_cmd(ctx):
    t3 = ctx.cfg["roles"]["build"]["tier3"]
    b = t3.get("command_code_bin", "")
    model = t3.get("command_code_model", "deepseek/deepseek-v4.1-flash")
    env = {"PATH": os.path.dirname(b) + ":/usr/bin:/bin", "HOME": os.path.expanduser("~"), "TERM": "dumb",
           "COMMAND_CODE_API_KEY": ctx.secrets.get(t3.get("command_code_key_var", "CC_API_TOKEN"), "")}
    rc, out, err = common.sh([b, "-p", PING_PROMPT, "--output-format", "json", "--max-turns", "1", "--no-session", "--skip-onboarding", "-m", model],
                             timeout=90, env=env, cwd=_cwd())
    text = ledger.text_of("cli:cmd", out)
    ok = rc == 0 and "OK" in text
    return ok, "OK" if ok else _fail_detail(err + out[-300:]), model, ledger.parse("cli:cmd", out), "cli:cmd"


PINGS = {"claude-haiku": lambda c: ping_claude(c, "haiku"), "claude-opus": lambda c: ping_claude(c, "opus"),
         "tier2-zai": ping_tier2, "tier4-zai": lambda c: ping_tier2(c, tier4_model(c.cfg)), "codex": ping_codex, "kimi": ping_kimi,
         "zai-http": ping_zai, "opencode": ping_opencode, "command-code": ping_cmd}


def do_ping(ctx, name):
    t0 = time.time()
    try:
        ok, detail, model, usage, route = PINGS[name](ctx)
    except Exception as ex:
        ok, detail, model, usage, route = False, f"ping crashed: {ex}", None, [], "unknown"
    dt = round(time.time() - t0, 1)
    entry = {"ts": common.iso(), "ok": bool(ok), "detail": common.redact(detail, 160), "latency_s": dt, "model": model}
    try:
        ctx.save_cache(name, entry)
    except Exception as ex:
        common.log_error("pings cache", ex)
    ledger.log("checks", f"ping:{name}", route, model=model, usage=usage, prompt=PING_PROMPT, output="OK" if ok else "",
               outcome="pass" if ok else "fail", reason="" if ok else detail, project="_checks", task=f"pings-{common.iso()[:10]}")
    ctx.live[name] = dict(entry, live=True)
    return ctx.live[name]


_LOCKS, _LOCKS_GUARD = {}, threading.Lock()


def ping_state(ctx, name, required):
    """Result for a ping-backed check under the current mode (live in full mode; cache in quick mode).
    Checks run in parallel; a per-provider lock keeps two checks from pinging the same provider twice."""
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(name, threading.Lock())
    with lock:
        return _ping_state(ctx, name, required)


def _ping_state(ctx, name, required):
    if name in ctx.live:
        return ctx.live[name]
    e = ctx.cache.get(name)
    age = common.age_s(e["ts"]) if e else float("inf")
    if ctx.mode == "full" or required and (not e or not e["ok"] or age > ctx.ttl):
        return do_ping(ctx, name)
    if not e or age > ctx.ttl or (not e["ok"] and age > ctx.retry):
        ctx.background.add(name)
    return dict(e, live=False, age=age) if e else None


def _age(s):
    s = int(s)
    return f"{s // 3600}h{(s % 3600) // 60:02d}m" if s >= 3600 else f"{s // 60}m"


def via_ping(ctx, name, keys=(), pre=None, required=False):
    missing = [k for k in keys if not ctx.secrets.get(k)]
    if missing:
        return R("fail", f"{', '.join(missing)} not set in secrets.env", "add the variable name=value in an editor")
    if pre:
        r = pre()
        if r:
            return r
    p = ping_state(ctx, name, required)
    if p is None:
        return R("warn", "key set; no ping yet, pinging in background", "result shows on the next run")
    when = f"{p['latency_s']}s live" if p.get("live") else f"cached {_age(p['age'])} ago"
    bg = ", re-pinging in background" if name in ctx.background else ""
    if p["ok"]:
        return R("pass", f"{p.get('model') or ''} {when}{bg}".strip())
    return R("fail", f"{p['detail']} ({when}{bg})", "see fix steps")


# ---------------------------------------------------------------- check implementations

def which(*names):
    miss = [n for n in names if not shutil.which(n)]
    return R("fail", f"missing: {', '.join(miss)}", "install it (forge asks first)") if miss else None


def c_config(ctx):
    missing = [t for t in ("vault", "roles", "reviewers") if t not in ctx.cfg]
    return R("fail", f"missing tables: {missing}") if missing else R("pass", "parses")


def c_secrets_file(ctx):
    if not os.path.exists(common.SECRETS):
        return R("fail", "missing", f"create {common.SECRETS}, chmod 600")
    mode = stat.S_IMODE(os.stat(common.SECRETS).st_mode)
    return R("pass", f"mode 600, {len(ctx.secrets)} names") if mode == 0o600 else R("fail", f"mode {mode:o}", f"chmod 600 {common.SECRETS}")


def c_core_bins(ctx):
    return which("git", "python3", "claude") or R("pass", "git, python3, claude")


def c_forge_repo_clean(ctx):
    return R("fail", "stray .git/opencode marker") if os.path.exists(os.path.join(common.FORGE, ".git", "opencode")) else R("pass", "")


def _git_common(path):
    rc, out, _ = common.sh(["git", "-C", path, "rev-parse", "--path-format=absolute", "--git-common-dir"], timeout=5)
    return os.path.realpath(out.strip()) if rc == 0 and out.strip() else None


def targets_forge(repo):
    """True when the repo a run works on is forge itself: a checkout, clone or worktree sharing git history with the running
    copy or the live copy (the worktree a forge upgrade builds in counts). Unreadable means not forge here; the caller's pin
    check still runs, and a repo that cannot be judged is never a reason to pass."""
    if not repo:
        return False
    mine = _git_common(repo)
    return bool(mine) and mine in {_git_common(common.FORGE), _git_common(common.LIVE_FORGE)} - {None}


def c_live_forge_pinned(ctx):
    """C12 dogfood guard. Always: the live copy is clean at the forge-stable pin. When the target repo is forge itself it also
    fails closed: the pin must exist, and the run must come from the pinned live copy, never from the copy a Task edits."""
    dog = targets_forge(getattr(ctx, "repo", None))
    r = _pin_state()
    if dog and r["result"] == "fail":
        r["level"] = "required"
    if dog and r["result"] == "pass":
        if os.path.realpath(common.FORGE) != os.path.realpath(common.LIVE_FORGE):
            return R("fail", f"the target repo is forge itself and this run is from {common.FORGE}, not the pinned copy",
                     f"run bin/ from the pinned copy: {common.LIVE_FORGE}/bin/checks", level="required")
        if _toplevel(ctx.repo) == os.path.realpath(common.LIVE_FORGE):
            return R("fail", "the target repo is forge itself and is the pinned copy a Task would edit",
                     "build in a separate worktree of forge, not in the pinned copy", level="required")
    if dog and r["result"] == "fail":
        r["detail"] = "the target repo is forge itself; " + r["detail"]
    return r


def _toplevel(path):
    rc, out, _ = common.sh(["git", "-C", path, "rev-parse", "--show-toplevel"], timeout=5)
    return os.path.realpath(out.strip()) if rc == 0 and out.strip() else None


def _pin_state():
    live = common.LIVE_FORGE
    if not os.path.exists(os.path.join(live, ".git")):
        return R("fail", f"{live} is not a git clone", "install the live forge as a clone, or point FORGE_LIVE at it")
    rc, tag, _ = common.sh(["git", "-C", live, "rev-parse", "forge-stable^{commit}"], timeout=5)
    if rc != 0:
        return R("fail", "the forge-stable tag is missing", "pin the live copy: git -C <live forge> tag forge-stable <known-good commit> (tag creation pending PO confirmation)")
    rc, head, _ = common.sh(["git", "-C", live, "rev-parse", "HEAD"], timeout=5)
    rc2, dirt, _ = common.sh(["git", "-C", live, "status", "--porcelain"], timeout=5)
    if rc != 0 or rc2 != 0:
        return R("fail", "cannot read the live copy's state", f"git -C {live} status", level="required")
    # The hint is capped at 120 characters, so it carries only the one command that moves the tag (git -C names the folder to
    # run it in, so it works from anywhere); the detail says in words when to use it.
    move_tag = f"git -C {live} tag -f forge-stable HEAD"
    if dirt.strip():
        return R("fail", f"live copy has local edits: {dirt.strip().splitlines()[0][:40]}; commit or stash them first, then run the fix to move the tag", move_tag, level="required")
    if head.strip() != tag.strip():
        return R("fail", f"live copy is at {head.strip()[:10]}, the forge-stable pin is {tag.strip()[:10]}; forge updated on purpose? run the fix to move the tag, else check out forge-stable there", move_tag, level="required")
    return R("pass", f"pinned at forge-stable ({head.strip()[:10]})")


def _routing_hits(node, path=""):
    if isinstance(node, dict):
        for k, v in node.items():
            here = f"{path}.{k}" if path else k
            if k.startswith("fallback"):
                yield here
            yield from _routing_hits(v, here)
    elif isinstance(node, str) and re.search(r"openrouter", node, re.I):
        yield path


def c_no_openrouter(ctx):
    hits = [f"config {p}" for sec in ("reviewers", "roles") for p in _routing_hits(ctx.cfg.get(sec, {}), sec)]
    for rel in ("bin/review", "bin/build", "bin/forgelib/checks.py"):
        try:
            if re.search(r"openrouter\.ai", open(os.path.join(common.FORGE, rel)).read(), re.I):
                hits.append(f"{rel} calls the OpenRouter host")
        except OSError as ex:
            return R("fail", f"cannot scan {rel}: {ex}")
    if hits:
        return R("fail", "; ".join(hits), "Remove the fallback keys, openrouter values or code paths listed")
    return R("pass", "no route to OpenRouter")


def c_tier1(ctx):
    return via_ping(ctx, "claude-haiku", ["CLAUDE_CODE_OAUTH_TOKEN"], lambda: which("claude"), required=True)


def c_gh_auth(ctx):
    rc, out, err = common.sh(["gh", "auth", "status"], timeout=8)
    m = re.search(r"account (\S+)", out + err)
    return R("pass", m.group(1) if m else "logged in") if rc == 0 else R("fail", _fail_detail(err), "! gh auth login")


def _need_slug(ctx):
    return None if ctx.slug else R("fail", "no GitHub remote for this project", "add a github.com origin")


def c_gh_push(ctx):
    r = _need_slug(ctx)
    if r:
        return r
    rc, out, err = common.sh(["gh", "api", f"repos/{ctx.slug}", "--jq", ".permissions.push"], timeout=8)
    if rc == 0 and out.strip() == "true":
        return R("pass", f"{ctx.slug} permissions.push")
    return R("fail", f"{ctx.slug}: " + ("no push permission" if rc == 0 else _fail_detail(err)), "grant write access")


def c_ci_read(ctx):
    r = _need_slug(ctx)
    if r:
        return r
    rc, out, err = common.sh(["gh", "api", f"repos/{ctx.slug}/actions/runs?per_page=1", "--jq",
                              '[.total_count, (.workflow_runs[0].conclusion // "-"), (.workflow_runs[0].created_at // "-")] | @tsv'], timeout=8)
    if rc != 0:
        return R("fail", _fail_detail(err), "give the token Actions: read")
    n, concl, at = (out.strip().split("\t") + ["", "", ""])[:3]
    return R("pass", f"{n} runs; last {concl} {at[:10]}" if n != "0" else "readable; no runs yet")


def c_vault_path(ctx):
    p = common.vault_forge(ctx.cfg)
    return R("pass", p) if os.path.isdir(p) else R("fail", f"{p} missing", "create the Forge folder in Obsidian")


def c_vault_writable(ctx):
    p = os.path.join(common.vault_forge(ctx.cfg), ".forge-write-probe")
    try:
        with open(p, "w") as f:
            f.write("ok")
        os.unlink(p)
        return R("pass", "write+delete ok")
    except Exception as ex:
        return R("fail", str(ex), "check folder permissions")


def c_vault_fence(ctx):
    v = ctx.cfg["vault"]
    bad = []
    if v.get("forge_dir") != "Forge":
        bad.append(f"forge_dir is {v.get('forge_dir')!r}")
    if not common.inside(common.vault_forge(ctx.cfg), v["path"]) or os.path.realpath(common.vault_forge(ctx.cfg)) == os.path.realpath(v["path"]):
        bad.append("Forge resolves outside the vault")
    if "only inside" not in v.get("fence", ""):
        bad.append("fence text missing in config")
    return R("fail", "; ".join(bad)) if bad else R("pass", "Forge inside vault")


def c_remote(ctx):
    if not ctx.repo:
        return R("fail", "not inside a git repo")
    return R("pass", ctx.slug) if ctx.slug else R("fail", f"origin is not GitHub: {ctx.remote_url or 'none'}", "add a github.com origin")


def c_ci_workflow(ctx):
    r = _need_slug(ctx)
    if r:
        return r
    rc, out, err = common.sh(["gh", "api", f"repos/{ctx.slug}/actions/workflows", "--jq", ".total_count"], timeout=8)
    if rc != 0:
        return R("fail", _fail_detail(err))
    n = int(out.strip() or 0)
    return R("pass", f"{n} workflow(s)") if n else R("fail", "no CI workflow: the merge gate needs CI", "offer templates/ci-minimal.yml as a small PR")


ENV_NAME = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\S")


def tracked_secrets(repo):
    rc, out, _ = common.sh(["git", "-C", repo, "ls-files", "-z"], timeout=10)
    files = [f for f in out.split("\0") if f][:20000]
    hits = []
    for f in files:
        p = os.path.join(repo, f)
        if not os.path.isfile(p) or os.path.getsize(p) > 1_000_000:
            continue
        try:
            with open(p, errors="strict") as fh:
                text = fh.read()
        except Exception:
            continue
        if common.SKIP_FILES.search(f) and not common.EXAMPLE_FILES.search(f):
            names = sorted({m.group(1) for l in text.splitlines() if (m := ENV_NAME.match(l))})
            hits.append({"file": f, "names": names or ["(key material)"], "kind": "secrets file"})
            continue
        lines = [i for i, l in enumerate(text.splitlines(), 1) if any(r.search(l) for r in common.SECRET_RE)]
        if lines:
            names = sorted({m.group(1) for l in text.splitlines() if (m := ENV_NAME.match(l)) and any(r.search(l) for r in common.SECRET_RE)})
            hits.append({"file": f, "lines": lines[:10], "names": names, "kind": "secret pattern"})
    return hits


def c_no_tracked_secrets(ctx):
    if not ctx.repo:
        return R("fail", "not inside a git repo")
    hits = tracked_secrets(ctx.repo)
    if not hits:
        return R("pass", "none found")
    parts = [f"`{h['file']}`" + (f" names: {', '.join(h['names'])}" if h.get("names") else "") + (f" lines {h['lines']}" if h.get("lines") else "") for h in hits[:5]]
    keys = sorted({n for h in hits for n in h.get("names", []) if not n.startswith("(")})
    return R("fail", "tracked: " + "; ".join(parts), "untrack, .gitignore, rotate " + (", ".join(keys) or "the exposed keys"), hits=hits)


CI_TEST = re.compile(r"^\s*-?\s*run:\s*((?:python3? -m )?pytest\b[^\n#]*|npm (?:run )?test\b[^\n#]*|pnpm test\b[^\n#]*|"
                     r"go test\b[^\n#]*|cargo test\b[^\n#]*|make test\b[^\n#]*)", re.M)


def detect_test_cmd(repo):
    """The project's test command: what CI runs (the merge gate's view), else a guess from the file layout."""
    wf = os.path.join(repo, ".github", "workflows")
    if os.path.isdir(wf):
        for n in sorted(os.listdir(wf)):
            if n.endswith((".yml", ".yaml")):
                with open(os.path.join(wf, n), errors="replace") as fh:
                    m = CI_TEST.search(fh.read())
                if m and "TEST_CMD" not in m.group(1):
                    cmd = m.group(1).strip()
                    return "python3 -m " + cmd if cmd.startswith("pytest") else cmd
    j = lambda *p: os.path.exists(os.path.join(repo, *p))
    if j("package.json"):
        try:
            with open(os.path.join(repo, "package.json")) as fh:
                has_test = json.load(fh).get("scripts", {}).get("test")
            if has_test:
                return "npm test --silent"
        except Exception:
            pass
    pytests = any(re.match(r"(test_.*|.*_test)\.py$", f) for _, _, fs in _walk(repo, 2) for f in fs)
    if j("pyproject.toml") or j("pytest.ini") or j("tests") or j("setup.py") or pytests:
        return "python3 -m pytest -q -rf"
    if j("Cargo.toml"):
        return "cargo test"
    if j("go.mod"):
        return "go test ./..."
    if j("Makefile"):
        return "make test"
    return None


def _walk(root, depth):
    base = root.rstrip(os.sep).count(os.sep)
    for d, dirs, fs in os.walk(root):
        dirs[:] = [x for x in dirs if not x.startswith(".") and x != "node_modules"]
        if d.count(os.sep) - base >= depth:
            dirs[:] = []
        yield d, dirs, fs


def failing_ids(out):
    ids = re.findall(r"^(?:FAILED|ERROR)\s+(\S+)", out, re.M)
    ids += re.findall(r"^--- FAIL: (\S+)", out, re.M)
    ids += re.findall(r"^test (\S+) \.\.\. FAILED", out, re.M)
    return sorted(set(ids))


def c_tests_on_main(ctx):
    if not ctx.repo:
        return R("fail", "not inside a git repo")
    cmd = ctx.pcfg.get("test_cmd") or detect_test_cmd(ctx.repo)
    if not cmd:
        return R("fail", "no test command found", "set [projects.<name>].test_cmd in config.toml")
    common.sh(["git", "-C", ctx.repo, "fetch", "-q", "origin"], timeout=60)
    rc, ref, _ = common.sh(["git", "-C", ctx.repo, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD"], timeout=5)
    ref = ref.strip() if rc == 0 and ref.strip() else "origin/main"
    tmp = tempfile.mkdtemp(prefix="forge-main-")
    try:
        rc, _, err = common.sh(["git", "-C", ctx.repo, "worktree", "add", "-q", "--detach", tmp, ref], timeout=60)
        if rc:
            return R("fail", f"cannot check out {ref}: {_fail_detail(err)}")
        t0 = time.time()
        rc, out, err = common.sh(["bash", "-c", cmd], timeout=900, cwd=tmp)
        dt = round(time.time() - t0, 1)
    finally:
        common.sh(["git", "-C", ctx.repo, "worktree", "remove", "--force", tmp], timeout=30)
        shutil.rmtree(tmp, ignore_errors=True)
    tail = (out + err).strip().splitlines()[-1:] or [""]
    if rc == 0:
        return R("pass", f"`{cmd}` on {ref}: {tail[0][:80]} ({dt}s)", test_cmd=cmd, failures=[])
    fails = failing_ids(out + err) or [f"suite exit {rc}"]
    base = set(ctx.pcfg.get("baseline_failures", []))
    if base and set(fails) <= base:
        return R("pass", f"red baseline accepted: {len(fails)} known failure(s) on {ref}", test_cmd=cmd, failures=fails)
    new = [f for f in fails if f not in base]
    if ctx.pcfg.get("baseline_decision") == "fix-first":
        return R("fail", f"fix-first chosen; {ref} still red: {', '.join(new[:5])}", "finish the main fix Task, then re-check", test_cmd=cmd, failures=fails)
    return R("fail", f"{len(new)} failing on {ref}: {', '.join(new[:5])}", "decide once: fix main first, or `bin/checks --baseline accept`",
             test_cmd=cmd, failures=fails, decision=True)


def c_reviewer_openai(ctx):
    def pre():
        if not shutil.which("codex"):
            return R("fail", "codex missing")
        if not (os.path.exists(os.path.expanduser("~/.codex/auth.json")) or ctx.secrets.get("OPENAI_API_KEY")):
            return R("fail", "no codex login and no OPENAI_API_KEY")
    return via_ping(ctx, "codex", pre=pre)


def c_reviewer_kimi(ctx):
    if not ctx.cfg["reviewers"]["kimi"].get("available", False):
        return R("skip", "disabled in config")
    return via_ping(ctx, "kimi", pre=lambda: which("kimi"))


def c_reviewer_zai(ctx):
    return via_ping(ctx, "zai-http", ["ZAI_API_TOKEN"])


def c_reviewer_anthropic(ctx):
    return via_ping(ctx, "claude-opus", ["CLAUDE_CODE_OAUTH_TOKEN"], lambda: which("claude"))


def c_tier2(ctx, ping="tier2-zai"):
    d = os.path.expanduser(ctx.cfg["roles"]["build"]["tier2"]["config_dir"])
    return via_ping(ctx, ping, ["ZAI_API_TOKEN"], lambda: None if os.path.isdir(d) else R("fail", f"{d} missing", f"mkdir {d}"))


def tier4_model(cfg):
    return cfg["roles"]["build"].get("tier4", {}).get("model", "glm-4.5-air")


def _resolve_bin(ctx, key, name):
    """Quick mode trusts the path recorded in config; full mode re-resolves through a login shell and records it."""
    t3 = ctx.cfg["roles"]["build"]["tier3"]
    cur = t3.get(key, "")
    if ctx.mode == "full":
        rc, out, _ = common.sh(["bash", "-lc", f"command -v {name}"], timeout=15)
        found = (out.strip().splitlines() or [""])[-1]
        if found and os.access(found, os.X_OK) and found != cur:
            try:
                before = text = open(common.CFG).read()
                text = tomledit.set_key(text, "roles.build.tier3", key, found)
                if key == "opencode_bin":
                    text = tomledit.set_key(text, "roles.build.tier3", "opencode_path_dir", os.path.dirname(found))
                tomllib.loads(text)
                common.write_atomic(common.CFG, text)
                common.commit_config(f"checks: record {name} path", before=before)
                t3[key] = found
                cur = found
            except Exception as ex:
                common.log_error("resolve_bin", ex)
        elif found:
            cur = found
    return cur if cur and os.access(cur, os.X_OK) else None


def c_opencode(ctx):
    return via_ping(ctx, "opencode", ["OPENCODE_API_TOKEN"],
                    lambda: None if _resolve_bin(ctx, "opencode_bin", "opencode") else R("fail", "opencode not found", "npm install -g opencode-ai"))


def _bwrap_ok():
    if not shutil.which("bwrap"):
        return False
    rc, _, _ = common.sh(["bwrap", "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
                          "--symlink", "usr/bin", "/bin", "--unshare-pid", "--die-with-parent", "/usr/bin/true"], timeout=5)
    return rc == 0


def c_command_code(ctx):
    def pre():
        if not _resolve_bin(ctx, "command_code_bin", "cmd"):
            return R("fail", "cmd not found", "npm i -g command-code")
        if not _bwrap_ok():
            return R("fail", "bubblewrap cannot run: Command Code stays disabled")
    return via_ping(ctx, "command-code", ["CC_API_TOKEN"], pre)


def c_bubblewrap(ctx):
    return R("pass", "sandbox runs") if _bwrap_ok() else R("fail", "bwrap missing or cannot run", "sudo apt install bubblewrap")


def c_bin(name, why):
    return lambda ctx: R("pass", shutil.which(name)) if shutil.which(name) else R("fail", f"{name} not installed", why)


def c_dataview(ctx):
    d = os.path.join(ctx.cfg["vault"]["path"], ".obsidian", "plugins", "dataview")
    return R("pass", "installed") if os.path.isdir(d) else R("fail", "Dataview not installed", "Obsidian > Community plugins > Dataview")


def c_local_llm(ctx):
    from . import local_llm
    res, detail = local_llm.probe(local_llm.settings(ctx.cfg))
    return R(res, detail, "Start the Ollama app (Windows tray) or `ollama pull lfm3`; the route falls back to Haiku meanwhile" if res == "fail" else "")


def c_skills_store(ctx):
    store = skills.settings(ctx.cfg)["store"]
    try:
        index = skills.load_index(store)
    except skills.SkillError:
        return R("fail", "no skills index", "bin/skills sync")
    bad = []
    for key in index["skills"]:
        try:
            skills.verify(store, index, key)
        except skills.SkillError:
            bad.append(key)
    if bad:
        return R("fail", f"{len(bad)} stored skills fail their hash check, first: {bad[0]}", "bin/skills sync")
    return R("pass", f"{len(index['skills'])} skills verified")


IMPL = {
    "config": c_config, "secrets-file": c_secrets_file, "core-bins": c_core_bins, "forge-repo-clean": c_forge_repo_clean,
    "tier1-route": c_tier1, "no-openrouter-routing": c_no_openrouter, "gh-auth": c_gh_auth, "gh-push": c_gh_push, "ci-read": c_ci_read,
    "vault-path": c_vault_path, "vault-writable": c_vault_writable, "vault-fence": c_vault_fence,
    "remote": c_remote, "ci-workflow": c_ci_workflow, "no-tracked-secrets": c_no_tracked_secrets, "tests-on-main": c_tests_on_main,
    "live-forge-pinned": c_live_forge_pinned,
    "reviewer-openai": c_reviewer_openai, "reviewer-kimi": c_reviewer_kimi,
    "reviewer-zai": c_reviewer_zai, "reviewer-anthropic": c_reviewer_anthropic, "tier2-zai": c_tier2,
    "tier4-zai": lambda ctx: c_tier2(ctx, "tier4-zai"),
    "tier3-opencode": c_opencode, "tier3-command-code": c_command_code, "bubblewrap": c_bubblewrap,
    "playwright": c_bin("playwright", "Warning only. The first time a UI project needs it, forge asks before installing; declined = scripted manual check"), "bun": c_bin("bun", "needed by bin/watch-pr"),
    "dataview": c_dataview, "skills-store": c_skills_store, "local-llm": c_local_llm,
    "model-opus": lambda ctx: via_ping(ctx, "claude-opus", ["CLAUDE_CODE_OAUTH_TOKEN"]),
    "model-haiku": lambda ctx: via_ping(ctx, "claude-haiku", ["CLAUDE_CODE_OAUTH_TOKEN"]),
}


# ---------------------------------------------------------------- runner

def select(ctx, only=None):
    reg = registry()
    sel = [c for c in reg if only is None or c["id"] in only]
    if not only and ctx.mode == "quick":
        sel = [c for c in sel if c.get("quick")]
    if not ctx.project:
        sel = [c for c in sel if c["category"] != "project"]
    return [c for c in sel if "projects" not in c or ctx.project in c["projects"]]


def run(ctx, only=None):
    sel = select(ctx, only)
    t0 = time.time()

    def one(c):
        fn = IMPL.get(c["id"])
        if not fn:
            return c["id"], R("fail", "no implementation for this registry id (fail closed)")
        try:
            return c["id"], fn(ctx)
        except Exception as ex:
            return c["id"], R("fail", f"check crashed: {ex}")
    serial = {"tests-on-main"}
    with cf.ThreadPoolExecutor(12) as ex:
        out = dict(ex.map(one, [c for c in sel if c["id"] not in serial]))
    for c in sel:
        if c["id"] in serial:
            out.update([one(c)])
    results = {}
    for c in sel:
        r = out[c["id"]]
        lvl = "required" if r.pop("level", None) == "required" else c["level"]
        if r["result"] == "fail" and lvl == "optional":
            r["result"] = "warn"
        results[c["id"]] = dict(r, level=lvl, category=c["category"])
    return results, round(time.time() - t0, 1)


def status(results):
    blocking = [i for i, r in results.items() if r["result"] == "fail" and r["level"] in BLOCKING]
    warns = [i for i, r in results.items() if r["result"] == "warn"]
    return ("red" if blocking else "amber" if warns else "green"), blocking, warns


def spawn_background(ctx):
    if not ctx.background:
        return
    lock = os.path.join(common.state_dir(), "pings.refresh.lock")
    if common.age_s(common.read_json(lock, {}).get("ts")) < 600:
        return
    common.write_atomic(lock, json.dumps({"ts": common.iso(), "names": sorted(ctx.background)}))
    log = open(os.path.join(common.state_dir(), "background.log"), "a")
    subprocess.Popen([sys.executable, os.path.join(common.FORGE, "bin", "checks"), "--refresh-pings", ",".join(sorted(ctx.background))],
                     stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)


def refresh_pings(cfg, names):
    ctx = Ctx(cfg, "quick")
    with cf.ThreadPoolExecutor(max(1, len(names))) as ex:
        list(ex.map(lambda n: do_ping(ctx, n), [n for n in names if n in PINGS]))
    try:
        os.unlink(os.path.join(common.state_dir(), "pings.refresh.lock"))
    except FileNotFoundError:
        pass


# ---------------------------------------------------------------- persistence + notes

def last_path(ctx):
    return os.path.join(common.state_dir("checks"), ledger.safe(ctx.project or "_machine") + ".json")


def save_last(ctx, results, seconds, merge=False):
    p = last_path(ctx)
    prev = common.read_json(p, {}) if merge else {}
    res = dict(prev.get("results", {}))
    res.update(results)
    data = {"checked_at": common.iso(), "mode": prev.get("mode", ctx.mode) if merge else ctx.mode, "seconds": seconds if not merge else prev.get("seconds"), "results": res}
    common.write_atomic(p, json.dumps(data, indent=1))
    return data


def models_table(ctx):
    cfg, cache = ctx.cfg, ctx.cache
    rv, b = cfg["reviewers"], cfg["roles"]["build"]
    can = lambda m: prices.canonical(m, cfg)
    codex_mode = common.read_json(os.path.expanduser("~/.codex/auth.json"), {}).get("auth_mode")
    codex_auth = ("codex login (ChatGPT)", "subscription (ChatGPT plan)") if codex_mode == "chatgpt" else ("OPENAI_API_KEY", "pay-per-use")
    rows = [
        ("judgment", can(cfg["roles"].get("judgment", "opus")), "main session / Task subagents", "claude.ai subscription login", "subscription", "claude-opus"),
        ("notes, lessons", can(cfg["roles"].get("status_and_notes", "haiku")), "Task subagents; CLI `claude -p --model haiku` (lessons)", "subscription login; CLAUDE_CODE_OAUTH_TOKEN", "subscription", "claude-haiku"),
        ("build tier 1", can(b["tier1"].get("model", "sonnet")), "CLI `claude -p`", "CLAUDE_CODE_OAUTH_TOKEN", "subscription", "claude-haiku"),
        ("build tier 2", can(b["tier2"].get("served_model", "glm")), "CLI `claude -p` → api.z.ai/api/anthropic", "ZAI_API_TOKEN → ANTHROPIC_AUTH_TOKEN", "subscription (GLM Coding Plan)", "tier2-zai"),
        ("build tier 4", can(tier4_model(cfg)), "bin/ralph → `claude -p` → api.z.ai/api/anthropic", "ZAI_API_TOKEN → ANTHROPIC_AUTH_TOKEN", "subscription (GLM Coding Plan)", "tier4-zai"),
        ("build tier 3a", can(b["tier3"].get("opencode_model")), "CLI `opencode run`", "OPENCODE_API_TOKEN → OPENCODE_API_KEY", "subscription (opencode Go)", "opencode"),
        ("build tier 3b", can(b["tier3"].get("command_code_model")), "CLI `cmd -p` in bwrap", "CC_API_TOKEN → COMMAND_CODE_API_KEY", "credits (unverified)", "command-code"),
        ("reviewer openai", can(rv["openai"].get("model")), "CLI `codex exec`", *codex_auth, "codex"),
        ("reviewer kimi", can(rv["kimi"].get("model")), "CLI `kimi -p`", "OAuth login (~/.kimi-code)", "subscription", "kimi"),
        ("reviewer zai", can(rv["zai"].get("model_id") or rv["zai"].get("model")), "HTTP Z.ai /v1/messages", "ZAI_API_TOKEN", "subscription (GLM Coding Plan)", "zai-http"),
        ("reviewer anthropic", can("opus"), "CLI `claude -p --model opus`", "CLAUDE_CODE_OAUTH_TOKEN", "subscription", "claude-opus"),
    ]
    priced = prices.table(cfg)
    out = ["| role | model | route | auth | billing | last live ping |", "|---|---|---|---|---|---|"]
    for role, model, route, auth, bill, ping in rows:
        p = cache.get(ping)
        last = f"{p['ts'][:16].replace('T', ' ')} {'✅' if p['ok'] else '⚠ ' + p['detail'][:60]}" if p else "never"
        flag = "" if model in priced else " ⚑ unpriced"
        out.append(f"| {role} | {model}{flag} | {route} | {auth} | {bill} | {last} |")
    return out


def write_note(ctx, data):
    reg = {c["id"]: c for c in registry()}
    results = data["results"]
    st, blocking, warns = status(results)
    fm = ["---", "type: checks", f"project: {ctx.project or '_machine'}", f"checked_at: {data['checked_at']}", f"mode: {data['mode']}",
          f"status: {st}", f"blocking_count: {len(blocking)}", f"warning_count: {len(warns)}", "---"]
    body = [f"# {ctx.project or 'machine'} checks", "",
            f"Latest run only (overwritten each run, {data.get('seconds') or '?'}s). Written by `bin/checks`. Fix steps: [[_prerequisites]].", "",
            "| check | category | level | result | detail | fix hint |", "|---|---|---|---|---|---|"]
    for cid in [c for c in reg if c in results]:
        r = results[cid]
        cell = lambda s: str(s or "").replace("|", "\\|")
        body.append(f"| {cid} | {r['category']} | {r['level']} | {ICON[r['result']]} | {cell(r['detail'])} | {cell(r['hint']) if r['result'] != 'pass' else ''} |")
    if ctx.project and ctx.pcfg.get("baseline_failures"):
        body += ["", f"**Known red baseline on main** ({len(ctx.pcfg['baseline_failures'])}, recorded {ctx.pcfg.get('baseline_recorded', '?')}): "
                 + ", ".join(f"`{x}`" for x in ctx.pcfg["baseline_failures"][:20])]
    unmet = [c for c in reg if c in results and results[c]["result"] in ("fail", "warn")]
    if unmet:
        body += ["", "## How to fix (one at a time, blocking first)"]
        for cid in sorted(unmet, key=lambda c: results[c]["result"] != "fail"):
            body.append(f"**{cid}** ({results[cid]['level']}): {reg[cid]['for']}")
            body += [f"{i}. {s}" for i, s in enumerate(reg[cid]["fix"], 1)]
    body += ["", "## Configured models", *models_table(ctx)]
    unp = prices.unpriced(ctx.cfg)
    if unp:
        body.append(f"\n⚑ mapped but not priced: {', '.join(unp)}")
    common.vault_write(ctx.cfg, ctx.note_rel(), "\n".join(fm + body) + "\n")


def record_project(ctx, results):
    """After a full run with no blockers: write [projects.<name>] (first-use done) and commit the config repo."""
    text = open(common.CFG).read()
    cur = dict(ctx.pcfg)
    t = results.get("tests-on-main", {})
    vals = {"remote": ctx.slug or cur.get("remote", ""), "repo_path": ctx.repo or cur.get("repo_path", ""),
            "test_cmd": t.get("test_cmd") or cur.get("test_cmd", ""), "first_checked": cur.get("first_checked") or common.iso()[:10],
            "last_full": common.iso()[:10], "baseline_failures": cur.get("baseline_failures", [])}
    if cur.get("baseline_recorded"):
        vals["baseline_recorded"] = cur["baseline_recorded"]
    new = tomledit.set_table(text, f"projects.{tomledit._key(ctx.project)}", vals)
    tomllib.loads(new)
    common.write_atomic(common.CFG, new)
    common.commit_config(f"checks: first-use checks passed for {ctx.project}", before=text)


def set_baseline(ctx, decision):
    last = common.read_json(last_path(ctx), {}).get("results", {}).get("tests-on-main", {})
    before = text = open(common.CFG).read()
    tbl = f"projects.{tomledit._key(ctx.project)}"
    if decision == "accept":
        fails = last.get("failures") or []
        if not fails:
            raise SystemExit("no failing tests recorded for this project; run bin/checks --mode full first")
        text = tomledit.set_key(text, tbl, "baseline_failures", fails)
        text = tomledit.set_key(text, tbl, "baseline_recorded", common.iso()[:10])
        text = tomledit.set_key(text, tbl, "baseline_decision", "accept")
    else:
        text = tomledit.set_key(text, tbl, "baseline_decision", "fix-first")
    if ctx.slug:
        text = tomledit.set_key(text, tbl, "remote", ctx.slug)
    tomllib.loads(text)
    common.write_atomic(common.CFG, text)
    common.commit_config(f"checks: {ctx.project} red-main decision: {decision}", before=before)
    return last.get("failures") or []


# ---------------------------------------------------------------- generated docs

DOC_BEGIN, DOC_END = "<!-- prerequisites:begin (generated by bin/checks --render-docs) -->", "<!-- prerequisites:end -->"


def readme_section():
    reg = registry()
    out = ["## Prerequisites", "Generated from `reference/prerequisites.toml` (`bin/checks --render-docs`). "
           "Required items block every run; first-use items block a project's first run; optional items warn and forge routes "
           "around them — an optional check may escalate itself to required when its subject exists, and then it blocks.", ""]
    for lvl, title in (("required", "Required"), ("first-use", "Required on a project's first use"), ("optional", "Optional")):
        out.append(f"- **{title}:** " + ", ".join(f"`{c['id']}`" for c in reg if c["level"] == lvl))
    out += ["", "Modes: `bin/checks` picks **full** on a project's first use (no `[projects.<name>]` or no `_checks.md`), else **quick** "
            "(under 10 s; live pings at most once per provider per 24 h, cached in `~/.local/state/forge/pings.json`). "
            "Results: `Forge/<project>/_checks.md`; fix steps: `Forge/_prerequisites.md`."]
    return "\n".join(out)


def prerequisites_md():
    reg = registry()
    out = ["---", "type: prerequisites", "generated_from: reference/prerequisites.toml", f"generated_at: {common.iso()}", "---",
           "# Forge prerequisites", "Generated by `bin/checks --render-docs`. Do not edit; change `reference/prerequisites.toml` instead.", ""]
    for lvl, title in (("required", "Required (forge blocks until these pass)"), ("first-use", "Required on a project's first use"),
                       ("optional", "Optional (forge warns and routes around; a check may escalate itself to required when its subject exists)")):
        out += [f"## {title}", "| check | category | for | how checked | quick mode |", "|---|---|---|---|---|"]
        out += [f"| [[#{c['id']}]] | {c['category']} | {c['for']} | {c['how']}: {c['run'].replace('|', '/')} | {'yes' if c.get('quick') else 'no'} |"
                for c in reg if c["level"] == lvl]
        out.append("")
    out.append("## How to fix")
    for c in reg:
        out.append(f"### {c['id']}")
        out += [f"{i}. {s}" for i, s in enumerate(c["fix"], 1)]
    return "\n".join(out) + "\n"


def render_docs(cfg, check_only=False):
    readme = os.path.join(common.FORGE, "README.md")
    text = open(readme).read()
    new = tomledit.replace_block(text, DOC_BEGIN, DOC_END, readme_section())
    if check_only:
        return new == text
    if new != text:
        common.write_atomic(readme, new)
    common.vault_write(cfg, "_prerequisites.md", prerequisites_md())
    return True
