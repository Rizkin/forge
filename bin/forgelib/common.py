import datetime, json, os, re, subprocess, sys, tempfile, time, tomllib, traceback

FORGE = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
CFG = os.path.expanduser(os.environ.get("FORGE_CONFIG", "~/.config/forge/config.toml"))
CFG_DIR = os.path.dirname(CFG)
SECRETS = os.path.expanduser(os.environ.get("FORGE_SECRETS", "~/.config/forge/secrets.env"))
LIVE_FORGE = os.path.expanduser(os.environ.get("FORGE_LIVE", "~/.claude/skills/forge"))

SKIP_FILES = re.compile(r"(^|/)(\.env(\..*)?|secrets?\.(env|json|ya?ml|toml)|.*\.(pem|key)|id_rsa.*)$")
EXAMPLE_FILES = re.compile(r"(^|/)\.env\.(example|sample|template|dist)$")
SECRET_PATTERNS = [
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----", r"\bAKIA[0-9A-Z]{16}\b", r"\bgh[pousr]_[A-Za-z0-9]{30,}\b",
    r"\bgithub_pat_[A-Za-z0-9_]{30,}\b", r"\bsk-[A-Za-z0-9_\-]{20,}\b", r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b",
    r"(?i)\b(api[_-]?key|secret|token|passwd|password)\b\s*[:=]\s*['\"][^'\"\s]{16,}['\"]",
]
SECRET_RE = [re.compile(p) for p in SECRET_PATTERNS]
LONG_TOKEN = re.compile(r"\b[A-Za-z0-9_\-\.]{40,}\b")


def get_diff(base, cwd=None, skip=()):
    """(diff of base...HEAD without secrets-type files or the `skip` paths, the skipped file names)."""
    run = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True, check=True, cwd=cwd).stdout
    names = run("diff", "--name-only", f"{base}...HEAD").split()
    dropped = lambda n: SKIP_FILES.search(n) or n in skip
    keep = [n for n in names if not dropped(n)]
    skipped = [n for n in names if dropped(n)]
    return (run("diff", f"{base}...HEAD", "--", *keep) if keep else ""), skipped


def scan(diff):
    """Line numbers of added diff lines that look like secrets (never their content)."""
    return [i for i, line in enumerate(diff.splitlines(), 1)
            if line.startswith("+") and not line.startswith("+++") and any(p.search(line) for p in SECRET_RE)]


def load_cfg():
    with open(CFG, "rb") as f:
        return tomllib.load(f)


def preflight_test():
    """True when a scripted run sets FORGE_PREFLIGHT_TEST: forge never opens the live secrets.env."""
    return os.environ.get("FORGE_PREFLIGHT_TEST", "") not in ("", "0")


def load_secrets():
    """Names/values from secrets.env — the FORGE_SECRETS override; nothing at all in preflight test mode without one."""
    if preflight_test() and "FORGE_SECRETS" not in os.environ:
        return {}
    out = {}
    if os.path.exists(SECRETS):
        with open(SECRETS) as f:
            lines = f.read().splitlines()
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:]
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip("'\"")
    return out


def load_env():
    env = dict(os.environ)
    for k, v in load_secrets().items():
        env.setdefault(k, v)
    return env


_secret_values = None


def redact(s, limit=None):
    """Remove secret values (exact secrets.env values, known key shapes, long opaque tokens)."""
    global _secret_values
    if s is None:
        return ""
    s = str(s)
    if _secret_values is None:
        try:
            _secret_values = sorted({v for v in load_secrets().values() if len(v) >= 8}, key=len, reverse=True)
        except Exception:
            _secret_values = []
    for v in _secret_values:
        s = s.replace(v, "<redacted>")
    for r in SECRET_RE:
        s = r.sub("<redacted>", s)
    s = LONG_TOKEN.sub("<redacted>", s)
    s = re.sub(r"\x1b\[[0-9;]*m", "", s)
    s = " ".join(s.split())
    if limit and len(s) > limit:
        s = s[: limit - 1] + "…"
    return s


def redact_block(s, limit=None):
    """`redact` for multi-line text: same secret removal, line breaks kept (diff hunks, Task notes, log tails)."""
    return "\n".join(redact(line) if line.strip() else "" for line in str(s or "").splitlines())[: limit or None]


def state_dir(*parts):
    d = os.path.expanduser(os.environ.get("FORGE_STATE_DIR", "~/.local/state/forge"))
    p = os.path.join(d, *parts)
    os.makedirs(p, exist_ok=True)
    return p


def now():
    return datetime.datetime.now(datetime.timezone.utc)


def iso(t=None):
    return (t or now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s):
    try:
        return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


def age_s(ts):
    t = parse_iso(ts)
    return (now() - t).total_seconds() if t else float("inf")


def log_error(where, exc=None):
    """Telemetry fail-open sink: never raises."""
    try:
        msg = redact(f"{type(exc).__name__}: {exc}" if exc else traceback.format_exc(), 400)
        with open(os.path.join(state_dir(), "errors.log"), "a") as f:
            f.write(f"{iso()} {where} {msg}\n")
    except Exception:
        pass


def read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def write_atomic(path, text):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".forge-")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def vault_forge(cfg):
    v = cfg["vault"]
    return os.path.join(v["path"], v.get("forge_dir", "Forge"))


def inside(path, root):
    p, r = os.path.realpath(path), os.path.realpath(root)
    return p == r or p.startswith(r + os.sep)


def vault_write(cfg, rel, text):
    """The only way forge scripts write to the vault: fence-checked, atomic."""
    root = vault_forge(cfg)
    path = os.path.join(root, rel)
    if ".obsidian" in rel.split("/") or not inside(os.path.dirname(path) or root, root):
        raise PermissionError(f"vault fence: refusing to write {rel}")
    write_atomic(path, text)
    return path


def in_git_worktree(path):
    p = os.path.realpath(path)
    while p != "/":
        if os.path.exists(os.path.join(p, ".git")):
            return True
        p = os.path.dirname(p)
    return False


def git_exclude(wt, pattern):
    """Add `pattern` to the worktree repo's .git/info/exclude (once), so a state folder never shows up in git status."""
    gd = subprocess.run(["git", "-C", wt, "rev-parse", "--git-common-dir"], capture_output=True, text=True, check=True).stdout.strip()
    path = os.path.join(gd if os.path.isabs(gd) else os.path.join(wt, gd), "info", "exclude")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    have = open(path).read().split() if os.path.exists(path) else []
    if pattern not in have:
        with open(path, "a") as f:
            f.write(f"\n{pattern}\n")


def sh(cmd, timeout=10, env=None, cwd=None, input=None):
    """(rc, stdout, stderr); rc 124 on timeout, 127 if missing.
    PWD follows cwd: some CLIs (opencode) trust $PWD over the real cwd and would act on the caller's repo."""
    if cwd:
        env = dict(os.environ if env is None else env, PWD=os.path.abspath(cwd))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd,
                           input=input, stdin=None if input is not None else subprocess.DEVNULL)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout}s"
    except FileNotFoundError:
        return 127, "", f"{cmd[0]} not found"


def json_lines(text):
    for line in (text or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                yield json.loads(line)
            except Exception:
                continue


STRIP_TIER1 = ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL",
               "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ZAI_API_TOKEN"]


def tier1_env(secrets=None):
    """Env for `claude -p` on the Anthropic subscription: OAuth token only, foreign provider vars stripped."""
    secrets = load_secrets() if secrets is None else secrets
    env = {k: v for k, v in os.environ.items() if k not in STRIP_TIER1 and k != "CLAUDE_CODE_OAUTH_TOKEN"}
    if secrets.get("CLAUDE_CODE_OAUTH_TOKEN"):
        env["CLAUDE_CODE_OAUTH_TOKEN"] = secrets["CLAUDE_CODE_OAUTH_TOKEN"]
    return env


def zai_claude_env(cfg, secrets=None):
    """Env for Tier 2: Claude Code pointed at Z.ai with its own config dir."""
    secrets = load_secrets() if secrets is None else secrets
    t2 = cfg["roles"]["build"]["tier2"]
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN")}
    env.update(CLAUDE_CONFIG_DIR=os.path.expanduser(t2["config_dir"]), ANTHROPIC_BASE_URL=t2["base_url"],
               ANTHROPIC_AUTH_TOKEN=secrets.get("ZAI_API_TOKEN", ""))
    env.update({k: str(v) for k, v in t2.get("extra_env", {}).items()})
    return env


def git_identity(repo):
    """Author for commits forge makes in its own repos: the repo's last author, else the gh account."""
    rc, out, _ = sh(["git", "-C", repo, "log", "-1", "--format=%an%n%ae"])
    if rc == 0 and out.strip():
        n, e = out.strip().split("\n", 1)
        return n, e
    return "forge", "forge@localhost"


def commit_config(message, paths=("config.toml",), before=None):
    """Commit the config repo (never secrets.env). Fail-open: returns False on any problem.
    before = the file text the script started from. If that differs from HEAD, the user has uncommitted edits:
    leave everything uncommitted rather than bundle their edits into forge's commit."""
    try:
        n, e = git_identity(CFG_DIR)
        if before is not None:
            rc, head, _ = sh(["git", "-C", CFG_DIR, "show", "HEAD:config.toml"])
            if rc != 0 or head != before:
                log_error("commit_config", f"config.toml had uncommitted edits; not committing: {message}")
                return False
        sh(["git", "-C", CFG_DIR, "add", "--", *paths])
        rc, out, _ = sh(["git", "-C", CFG_DIR, "diff", "--cached", "--quiet"])
        if rc == 0:
            return True
        rc, _, err = sh(["git", "-C", CFG_DIR, "-c", f"user.name={n}", "-c", f"user.email={e}", "commit", "-q", "-m",
                         message + "\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"])
        return rc == 0
    except Exception as ex:
        log_error("commit_config", ex)
        return False
