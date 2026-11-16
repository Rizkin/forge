"""Test sets for the local chores and the rule that decides whether a new prompt version may go live. Standard library only.

A case is one line of JSON: {"input", "expect", "match": "exact|enum|parse|rule"}.
  exact  the answer text equals `expect`
  enum   the answer is a one-key JSON object whose value is `expect` (error_label)
  parse  the answer, parsed, equals `expect` (quota_reset)
  rule   only the chore's own check must pass; `expect` carries its parameters or null (status_line, lessons_draft)
Every case also has to pass the chore's check, because an answer the check refuses is never used.

Forge's own cases ship in templates/local_llm/evals/<chore>.jsonl and are never dropped. The run-time pool in
$FORGE_STATE_DIR/local_llm/evals/<chore>.jsonl takes cases whose truth came from code or from an Opus verdict, never from Haiku alone,
so a review cannot write its own exam. The union is capped at CASE_MAX per chore, oldest pool cases dropped first.
"""
import hashlib, json, os, re, time

from . import common, local_llm

SHIPPED_EVALS = os.path.join(local_llm.TEMPLATES, "evals")
FORGE_EVALS = SHIPPED_EVALS
CASE_MAX = 200
MATCHES = ("exact", "enum", "parse", "rule")
POOL_SOURCES = ("code", "opus")
JSON_CHORES = ("error_label", "quota_reset", "status_line", "task_note_status")


class Unreached(Exception):
    """The local model gave no answer. A score would be meaningless, so the caller stops instead of judging."""


def case_id(chore, text):
    return hashlib.sha1(f"{chore}\n{text}".encode()).hexdigest()[:12]


def pool_path(chore):
    return os.path.join(local_llm._state_root(), "local_llm", "evals", chore + ".jsonl")


def _ok_chore(chore):
    if not isinstance(chore, str) or not local_llm.NAME.match(chore):
        raise ValueError("bad chore name")


def _valid(c):
    return isinstance(c, dict) and isinstance(c.get("input"), str) and c["input"].strip() and c.get("match") in MATCHES and "expect" in c


def _read(path, src):
    out = []
    try:
        with open(path) as f:
            for line in f:
                try:
                    c = json.loads(line)
                except ValueError:
                    continue
                if _valid(c):
                    out.append(c)
    except OSError:
        pass
    return out


def load_forge(chore):
    _ok_chore(chore)
    out = []
    for c in _read(os.path.join(FORGE_EVALS, chore + ".jsonl"), "forge"):
        out.append({"id": case_id(chore, c["input"]), "input": c["input"], "expect": c["expect"], "match": c["match"], "src": "forge"})
    return out


def load_pool(chore):
    _ok_chore(chore)
    out = []
    for c in _read(pool_path(chore), "pool"):
        if c.get("source") in POOL_SOURCES:
            out.append({"id": case_id(chore, c["input"]), "input": c["input"], "expect": c["expect"], "match": c["match"], "src": "pool",
                        "source": c["source"], "ts": c.get("ts")})
    return out


def cases(chore):
    """Forge's cases, then the pool, capped at CASE_MAX: the oldest pool cases go first, Forge's never."""
    forge = load_forge(chore)
    seen = {c["id"] for c in forge}
    pool = [c for c in load_pool(chore) if c["id"] not in seen]
    room = max(0, CASE_MAX - len(forge))
    return forge + (pool[-room:] if room else [])


def add_pool(chore, text, expect, match, source):
    """True when added, False for an input already in either set. Only code or Opus truth is accepted: ValueError otherwise."""
    _ok_chore(chore)
    if source not in POOL_SOURCES:
        raise ValueError(f"pool cases come from code or Opus, not {source!r}")
    if match not in MATCHES or not isinstance(text, str) or not text.strip():
        raise ValueError("bad case")
    cid = case_id(chore, text)
    if any(c["id"] == cid for c in load_forge(chore) + load_pool(chore)):
        return False
    path = pool_path(chore)
    base = os.path.dirname(path)
    if common.in_git_worktree(base):
        raise PermissionError("test pool refuses to write inside a git worktree")
    os.makedirs(base, mode=0o700, exist_ok=True)
    row = {"input": text, "expect": expect, "match": match, "source": source, "ts": common.iso()}
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a") as f:
        f.write(json.dumps(row, separators=(",", ":")) + "\n")
    os.chmod(path, 0o600)
    _trim_pool(chore)
    return True


def _trim_pool(chore):
    """Keep the pool file itself no longer than the room the union has, so it cannot grow without end."""
    path = pool_path(chore)
    room = max(0, CASE_MAX - len(load_forge(chore)))
    rows = _read(path, "pool")
    if len(rows) <= max(room, 1) + 50:
        return
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        for r in rows[-max(room, 1):]:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")
    os.replace(tmp, path)


def derive_ctx(chore, text):
    """The parameters a chore's check needs, read back from the logged input (the status line names its Task and stage)."""
    if chore != "status_line":
        return {}
    # the decision log redacts and collapses whitespace, so a logged input is one line: "Task: T-4 Stage: Review Fix round: 1 State: running"
    m = re.search(r"Task:\s*(\S+)\s+Stage:\s*(.+?)\s+Fix round:", text, re.S)
    return {"task": m.group(1), "stage": m.group(2).strip()} if m else {}


def parse_answer(chore, raw):
    """The answer as the route sees it: parsed JSON for the JSON chores (None if it is not JSON), trimmed text otherwise."""
    if not isinstance(raw, str):
        return None
    if chore in JSON_CHORES:
        try:
            return json.loads(raw)
        except ValueError:
            return None
    return raw.strip()


def check_ok(chore, text, raw):
    """Does the chore's own check accept this answer for this input?"""
    value = parse_answer(chore, raw)
    check = local_llm.CHECKS.get(chore)
    if value is None or check is None:
        return False
    try:
        return check(value, **derive_ctx(chore, text)) is True
    except Exception:
        return False


def passes(chore, case, raw):
    if not check_ok(chore, case["input"], raw):
        return False
    value, expect, match = parse_answer(chore, raw), case["expect"], case["match"]
    if match == "rule":
        return True
    if match == "exact":
        return value == expect if not isinstance(value, dict) else value == expect
    if match == "enum":
        return isinstance(value, dict) and len(value) == 1 and list(value.values())[0] == expect
    return value == expect  # parse


def score(chore, ask, cases_=None):
    """Run every case through `ask(input) -> raw answer or None`. {"passed", "total", "results": {case id: bool}}."""
    cs = cases(chore) if cases_ is None else cases_
    results = {}
    for c in cs:
        raw = ask(c["input"])
        if raw is None:
            raise Unreached(chore)
        results[c["id"]] = passes(chore, c, raw)
    return {"passed": sum(results.values()), "total": len(results), "results": results}


def promotable(candidate, active):
    """(ok, why). Promote only when the candidate scores at least what the active version scores AND passes every case the active one passes."""
    if candidate["total"] != active["total"]:
        return False, "the two scores ran on different test sets"
    if candidate["passed"] < active["passed"]:
        return False, f"score {candidate['passed']} < {active['passed']} of {active['total']}"
    broken = [i for i, ok in active["results"].items() if ok and not candidate["results"].get(i)]
    if broken:
        return False, f"regressed {len(broken)} case(s) the active version passes (first: {broken[0]})"
    return True, f"score {candidate['passed']} >= {active['passed']}, no regression"
