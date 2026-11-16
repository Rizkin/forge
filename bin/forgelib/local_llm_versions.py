"""The prompt version store for the local chores. Standard library only.

$FORGE_STATE_DIR/local_llm/prompts/<chore>/v<N>.json   one version: system, schema, examples (at most 6), parent, source, status, scores
$FORGE_STATE_DIR/local_llm/prompts/<chore>/active.json {"version", "previous", "promoted_seq", ...}: what local_llm.load_prompt serves
v1 is Forge's templates/local_llm/<chore>.json; it is copied into the state folder the first time a later version is promoted, so a
rollback always has somewhere to go. Nothing here touches a Forge file. Version numbers are never reused.
"""
import json, os, re

from . import common, local_llm

STATUSES = ("seed", "candidate", "shadow", "active", "previous", "discarded", "rolled_back")


def _root():
    base = local_llm._state_root()
    if common.in_git_worktree(base):
        raise PermissionError("prompt store refuses to write inside a git worktree")
    return os.path.join(base, "local_llm", "prompts")


def _dir(chore):
    if not isinstance(chore, str) or not local_llm.NAME.match(chore):
        raise ValueError(f"bad chore name {chore!r}")
    return os.path.join(local_llm._state_root(), "local_llm", "prompts", chore)


def _write(path, obj):
    _root()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def _load(path):
    try:
        with open(path) as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError):
        return None


def path_of(chore, n):
    return os.path.join(_dir(chore), f"v{int(n)}.json")


def numbers(chore):
    out = []
    try:
        for name in os.listdir(_dir(chore)):
            m = re.fullmatch(r"v(\d+)\.json", name)
            if m:
                out.append(int(m.group(1)))
    except OSError:
        pass
    return sorted(out)


def read(chore, n):
    return _load(path_of(chore, n))


def _template(chore):
    return _load(os.path.join(local_llm.TEMPLATES, chore + ".json"))


def read_or_seed(chore, n):
    """A version's record. v1 falls back to the Forge template when no state file exists yet."""
    rec = read(chore, n)
    if rec is not None or int(n) != 1:
        return rec
    t = _template(chore)
    if t is None:
        return None
    return {"version": 1, "chore": chore, "system": t.get("system"), "schema": t.get("schema"), "examples": list(t.get("examples") or []),
            "parent": None, "source": "seed", "status": "seed", "scores": None, "created": None}


def active(chore):
    """{"version", "previous", ...}. With nothing promoted yet the template is the live version, v1."""
    a = _load(os.path.join(_dir(chore), "active.json"))
    if a and isinstance(a.get("version"), int) and not isinstance(a["version"], bool) and a["version"] >= 1:
        return a
    return {"version": 1, "previous": None, "promoted_seq": None}


def _seed(chore):
    if read(chore, 1) is None:
        rec = read_or_seed(chore, 1)
        if rec is None:
            raise ValueError(f"no v1 template for {chore}")
        rec["status"] = "active" if active(chore)["version"] == 1 else "previous"
        _write(path_of(chore, 1), rec)


def create(chore, base_n, *, system, examples, schema, source, note="", scores=None):
    """A new candidate version built on `base_n`: what is None is inherited. Returns its number."""
    base = read_or_seed(chore, base_n)
    if base is None:
        raise ValueError(f"no version {base_n} of {chore}")
    _seed(chore)
    n = max(numbers(chore) + [1]) + 1
    ex = [e for e in (base["examples"] if examples is None else examples) if isinstance(e, dict)]
    rec = {"version": n, "chore": chore, "system": base["system"] if system is None else system,
           "schema": base["schema"] if schema is None else schema, "examples": ex[-local_llm.MAX_EXAMPLES:],
           "parent": int(base_n), "source": source, "status": "candidate", "scores": scores, "created": common.iso(), "note": str(note)[:300]}
    _write(path_of(chore, n), rec)
    return n


def set_status(chore, n, status, **extra):
    rec = read(chore, n)
    if rec is None:
        raise ValueError(f"no version {n} of {chore}")
    if status not in STATUSES:
        raise ValueError(f"bad status {status!r}")
    rec["status"] = status
    rec.update(extra)
    _write(path_of(chore, n), rec)


def promote(chore, n, *, seq, scores, note=""):
    rec = read(chore, n)
    if rec is None:
        raise ValueError(f"no version {n} of {chore}")
    if rec.get("status") == "rolled_back":
        raise ValueError(f"v{n} was rolled back and is not promoted again")
    cur = active(chore)["version"]
    if int(n) == cur:
        return
    _seed(chore)
    if read(chore, cur) is not None:
        set_status(chore, cur, "previous")
    rec = read(chore, n)
    rec["status"], rec["scores"] = "active", scores
    _write(path_of(chore, n), rec)
    _write(os.path.join(_dir(chore), "active.json"),
           {"version": int(n), "previous": cur, "promoted_seq": seq, "promoted_at": common.iso(), "rb_checked": False, "note": str(note)[:300]})


def rollback(chore, to=None):
    """Move active.json back to `to` (default: the version this one replaced). Returns (from, to)."""
    a = active(chore)
    cur = a["version"]
    target = a.get("previous") if to is None else to
    if not isinstance(target, int) or isinstance(target, bool) or target == cur:
        raise ValueError("nothing to roll back to")
    if read_or_seed(chore, target) is None:
        raise ValueError(f"no version {target} of {chore}")
    _seed(chore)
    if read(chore, cur) is not None:
        set_status(chore, cur, "rolled_back")
    if read(chore, target) is not None and read(chore, target).get("status") != "rolled_back":
        set_status(chore, target, "active")
    _write(os.path.join(_dir(chore), "active.json"),
           {"version": target, "previous": None, "promoted_seq": None, "rolled_back_from": cur, "rolled_back_at": common.iso(), "rb_checked": True})
    return cur, target


def mark_checked(chore):
    a = active(chore)
    a["rb_checked"] = True
    _write(os.path.join(_dir(chore), "active.json"), a)


def listing(chore):
    """Every version record, oldest first (v1 from the template when it was never copied)."""
    out = []
    for n in sorted(set(numbers(chore)) | {1}):
        rec = read_or_seed(chore, n)
        if rec is not None:
            out.append(rec)
    return out
