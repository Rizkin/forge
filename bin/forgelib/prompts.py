"""Per-node instruction text (C6): the global default `templates/nodes/<kind>.md`, overridden by a project copy `Forge/<project>/Prompts/<node-id>.md`.
Standard library only.

    load(cfg, project, node_id, kind, default) -> the text the runner puts in the model call; never raises, falls back to `default`
    info(cfg, project, node_id, kind)         -> which copy is in force, both texts and the project copy's sha (for the editor)
    write(cfg, project, node_id, kind, text, expect_sha)    the project copy, through the vault's hash guard

Only the instruction text is editable. Data (the Task note, the brief, the diff stat) and the fixed `VERDICT:` reply line stay in code, so an
edit cannot break how the answer is read. These files stay in the vault and are never sent to Phoenix (F3).
"""
import os, re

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
    return _read(path), path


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
            "sha": vault.sha256_file(path) if mine is not None else None}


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
