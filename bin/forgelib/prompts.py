"""Per-node instruction text (C6): the global default `templates/nodes/<kind>.md`, overridden by a project copy `Forge/<project>/Prompts/<node-id>.md`.
Standard library only.

    load(cfg, project, node_id, kind, default) -> the text the runner puts in the model call; never raises, falls back to `default`
    info(cfg, project, node_id, kind)         -> which copy is in force, both texts and the project copy's sha (for the editor)
    write(cfg, project, node_id, kind, text, expect_sha)    the project copy, through the vault's hash guard

Only the instruction text is editable. Data (the Task note, the brief, the diff stat) and the fixed `VERDICT:` reply line stay in code, so an
edit cannot break how the answer is read. These files stay in the vault and are never sent to Phoenix (F3).
"""
import hashlib, json, os, re

from . import common, orchestration as orch, vault

KINDS = ("Doc", "Brief", "Verify", "PR")
HEAD = re.compile(r"\A<!--.*?-->[ \t]*\n+", re.S)
MAX_CHARS = 12000


def global_path(kind, forge_dir=None):
    return os.path.join(forge_dir or common.FORGE, "templates", "nodes", f"{kind}.md")


def project_rel(project, node_id):
    return f"{project}/Prompts/{node_id}.md"


def body(text):
    """The instruction text of a prompt file: no frontmatter, no leading explanatory comment."""
    return HEAD.sub("", vault.split_note(text)[1], count=1).strip("\n")


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "replace").replace("\r\n", "\n")
    except OSError:
        return None


def _project_text(cfg, project, node_id):
    if not (cfg and vault._safe_name(project) and isinstance(node_id, str) and orch.ID.match(node_id)):
        return None, None
    path = os.path.join(common.vault_forge(cfg), project_rel(project, node_id))
    return vault.read_text(cfg, path), path


def load(cfg, project, node_id, kind, default, forge_dir=None):
    try:
        mine, _ = _project_text(cfg, project, node_id)
        if mine is not None and body(mine).strip():
            return body(mine)
        theirs = _read(global_path(kind, forge_dir))
        if theirs is not None and body(theirs).strip():
            return body(theirs)
    except Exception as ex:
        common.log_error("prompts.load", ex)
    return default


def info(cfg, project, node_id, kind, forge_dir=None):
    mine, path = _project_text(cfg, project, node_id)
    theirs = _read(global_path(kind, forge_dir))
    return {"node": node_id, "kind": kind, "source": "project" if mine is not None and body(mine).strip() else "global" if theirs else "none",
            "project_text": body(mine) if mine is not None else None, "global_text": body(theirs) if theirs is not None else None,
            "sha": vault.sha256_file(path) if mine is not None else None, "pending": pending_info(cfg, project, node_id)}


def problems(text):
    if not isinstance(text, str) or not text.strip():
        return "the instruction text is empty"
    if len(text) > MAX_CHARS:
        return f"the instruction text is longer than {MAX_CHARS} characters"
    if "\x00" in text:
        return "the instruction text has a NUL character"
    if any(p.search(text) for p in common.SECRET_RE):
        return "the instruction text looks like it contains a secret; prompt files are plain instructions"
    return None


def write(cfg, project, node_id, kind, text, expect_sha):
    """Write the project copy (created on the first edit). Keeps an existing file's frontmatter. Returns the new sha."""
    mine, _ = _project_text(cfg, project, node_id)
    fm = re.match(r"\A---\n.*?\n---\n", mine, re.S).group(0) if mine and re.match(r"\A---\n.*?\n---\n", mine, re.S) else \
        f"---\ntype: prompt\nnode: {node_id}\nkind: {kind}\n---\n"
    out = fm + "\n" + text.replace("\r\n", "\n").strip("\n") + "\n"
    path = vault.vault_write_guarded(cfg, project_rel(project, node_id), out, expect_sha)
    return vault.sha256_file(path)


def _proposal_rel(project, node):
    return f"{project}/Prompts/{node}.pending.json"


def _proposal(cfg, project, node):
    path = os.path.join(common.vault_forge(cfg), _proposal_rel(project, node))
    text = vault.read_text(cfg, path)
    try:
        value = json.loads(text or "null")
    except ValueError:
        return None, path
    return (value if isinstance(value, dict) else None), path


def pending_info(cfg, project, node):
    rec, path = _proposal(cfg, project, node)
    return {"diff": rec.get("diff", ""), "sha": vault.sha256_file(path)} if rec else None


def save(cfg, project, node, kind, text, sha):
    from . import pending
    mine, path = _project_text(cfg, project, node)
    current = vault.sha256_file(path) if mine is not None else None
    if current != sha:
        raise vault.GuardConflict(node)
    if not orch.load(project, cfg=cfg)["approved"].get("approved_hash"):
        return 200, {"ok": True, "applied": True, "sha": write(cfg, project, node, kind, text, sha)}
    baseline = body(mine) if mine is not None else body(_read(global_path(kind)) or "")
    diff = pending.unified(baseline, text, node + ".md", "proposed")
    rec = {"text": text, "base_sha": current, "global_sha": hashlib.sha256(baseline.encode()).hexdigest() if current is None else None, "diff": diff}
    rel = _proposal_rel(project, node)
    prop = os.path.join(common.vault_forge(cfg), rel)
    vault.vault_write_guarded(cfg, rel, json.dumps(rec), vault.sha256_file(prop))
    return 200, {"ok": True, "pending": True, "diff": diff, "pending_sha": vault.sha256_file(prop)}


def decide(cfg, project, node, kind, request):
    decision = request.get("decision")
    if decision not in ("apply", "discard"):
        return 400, {"error": "decision must be apply or discard"}
    if decision == "apply" and request.get("confirmed") is not True:
        return 400, {"error": "apply needs confirmed: true"}
    rec, path = _proposal(cfg, project, node)
    sha = vault.sha256_file(path)
    if not rec:
        return 404, {"error": "no pending prompt change"}
    if request.get("pending_sha") != sha:
        raise vault.GuardConflict(node)
    if decision == "apply":
        why = problems(rec.get("text"))
        if why:
            return 422, {"error": why}
        if rec.get("base_sha") is None:
            live = body(_read(global_path(kind)) or "")
            if hashlib.sha256(live.encode()).hexdigest() != rec.get("global_sha"):
                raise vault.GuardConflict(node)
        write(cfg, project, node, kind, rec["text"], rec.get("base_sha"))
    vault.vault_write_guarded(cfg, _proposal_rel(project, node), "", sha)
    return 200, {"ok": True, "applied": decision == "apply", "discarded": decision == "discard"}
