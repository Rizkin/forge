"""The orchestration editor's save path: validate, then write the level's note, a pending change, or a proposal. Standard library only.

    prepare(...)   the level document an edit produces, its refusals, and the hard gates it would newly weaken
    save(...)      project or task level: before G2 the note is rewritten, after G2 a `## Pending change` section is written instead
    decide(...)    apply (the second click) or discard the pending change
    propose(...)   global level: a proposal file in $FORGE_STATE_DIR/proposals, never a Forge file
    apply_proposal(path) / list_proposals()    the Forge-chat side

Every function returns (http status, object) or a plain value; none logs content. Writes go through vault.vault_write_guarded, so a note that
changed since the page read it raises vault.GuardConflict (the server answers 409). The hard-gate rule (C10): a refusal that is new after
the edit needs `confirm_remove_hard_gate`, which only the UI's second-click dialog sends; it is then stored in that level's block, because
the runner refuses a pipeline that fails validation, and it is dropped again once the weakening is gone.
"""
import copy, json, os, re, time

from . import common, orchestration as orch, pending, priorart, render, vault

HARD = "hard gate:"
FLAG = "confirm_remove_hard_gate"
TOP_SCALARS = ("lanes", "lanes_after_limit", "project_gates")
PROPOSAL = re.compile(r"^orchestration-\d{8}T\d{6}Z(-\d+)?\.json$")
APPLY_CMD = "bin/orchestration apply-proposal"


def pretty(doc):
    return json.dumps(doc, indent=1, sort_keys=True)


def _plain(doc):
    d = copy.deepcopy(doc)
    d.pop(FLAG, None)
    return d


def _hard(msgs):
    return [m for m in msgs if m.startswith(HARD)]


def level_doc(above, desired, old):
    """The smallest level document that, merged over `above`, gives `desired`: a patch when the node list has the same ids and kinds in the
    same order (and the level was not already a full list), else the full node list. A node field is removed with null in a patch."""
    out = {"v": 1}
    for k in TOP_SCALARS:
        if k in desired and desired[k] != above.get(k):
            out[k] = copy.deepcopy(desired[k])
    caps = {k: v for k, v in (desired.get("tier_caps") or {}).items() if (above.get("tier_caps") or {}).get(k) != v}
    if caps:
        out["tier_caps"] = caps
    dn, an = desired.get("nodes") or [], above.get("nodes") or []
    shape = lambda ns: [(n.get("id"), n.get("kind")) for n in ns]  # noqa: E731
    if shape(dn) != shape(an) or (old and "nodes" in old):
        out["nodes"] = copy.deepcopy(dn)
        return out
    patch = {}
    for d, a in zip(dn, an):
        ch = {k: copy.deepcopy(v) for k, v in d.items() if k not in ("id", "kind") and a.get(k) != v}
        ch.update({k: None for k in a if k not in ("id", "kind") and k not in d})
        if ch:
            patch[d["id"]] = ch
    if patch:
        out["patch"] = patch
    return out


def prepare(cfg, project, level, task, desired, confirm=False, forge_dir=None):
    """{"ok": True, "new", "old", "merged", "confirmed"} or {"ok": False, "errors": [...]} or {"ok": False, "needs_confirm": [...]}."""
    if level not in ("global", "project", "task"):
        return {"ok": False, "errors": ["level must be global, project or task"]}
    if not isinstance(desired, dict):
        return {"ok": False, "errors": ["the orchestration must be a JSON object"]}
    ld = orch.load(project, task if level == "task" else None, cfg=cfg, forge_dir=forge_dir)
    glob, proj, tsk = ld["levels"]["global"], ld["levels"]["project"], ld["levels"]["task"]
    if level == "global":
        above, old = None, glob
        new = _plain(desired)
        before = glob
    else:
        above = glob if level == "project" else orch.merge([glob, proj, None])[0]
        old = proj if level == "project" else tsk
        new = level_doc(above, desired, old)
        before = orch.merge([glob, proj, tsk if level == "task" else None])[0]
    levels = [new, None, None] if level == "global" else [glob, new, None] if level == "project" else [glob, proj, new]
    merged, problems = orch.merge(levels)
    refusals = orch.validate(_plain(merged))
    errors = problems + [m for m in refusals if not m.startswith(HARD)]
    if errors:
        return {"ok": False, "errors": errors}
    hard_after, hard_before = _hard(refusals), _hard(orch.validate(_plain(before)))
    flag_old = bool(old and old.get(FLAG))
    carried = flag_old or bool(above and above.get(FLAG))
    needs = [m for m in hard_after if m not in hard_before] or ([] if carried else hard_after)
    if needs and not confirm:
        return {"ok": False, "needs_confirm": needs}
    if hard_after and (needs or flag_old):
        new[FLAG] = True
        merged, _ = orch.merge(levels)
    left = orch.validate(merged)
    if left:
        return {"ok": False, "errors": left}
    return {"ok": True, "new": new, "old": old, "merged": merged, "confirmed": bool(needs), "hard": hard_after}


# ------------------------------------------------------------------ note text

def set_block(text, doc, heading=None):
    """`text` with the forge-orchestration block replaced (inside `heading`'s section when given). A missing heading or block is added."""
    text = text.replace("\r\n", "\n")
    fence = f"```forge-orchestration\n{json.dumps(doc, indent=1)}\n```"
    if heading is None:
        return orch.BLOCK.sub(lambda m: fence, text, count=1) if orch.BLOCK.search(text) else text.rstrip("\n") + f"\n\n{fence}\n"
    m = re.search(rf"^{re.escape(heading)}[ \t]*\n", text, re.M)
    if not m:
        return text.rstrip("\n") + f"\n\n{heading}\n\n{fence}\n"
    nxt = re.search(r"^## ", text[m.end():], re.M)
    end = m.end() + nxt.start() if nxt else len(text)
    region = text[m.end():end]
    region = orch.BLOCK.sub(lambda mm: fence, region, count=1) if orch.BLOCK.search(region) else f"\n{fence}\n\n" + region.lstrip("\n")
    return text[:m.end()] + region.rstrip("\n") + "\n" + (("\n" + text[end:]) if nxt else "")


def set_table(text, table):
    """The table that follows the first block replaced by `table` (added when there is none)."""
    m = orch.BLOCK.search(text)
    if not m:
        return text
    rest = text[m.end():]
    lead = re.match(r"\n*", rest).end()
    t = re.match(r"(?:\|[^\n]*\n?)+", rest[lead:])
    tail = rest[lead + t.end():] if t else rest[lead:]
    return text[:m.end()] + "\n\n" + table.rstrip("\n") + "\n" + (("\n" + tail.lstrip("\n")) if tail.strip() else "")


def _paths(cfg, project, level, task):
    """(relative path in the Forge vault folder, absolute path or None, heading)."""
    if level == "project":
        rel = f"{project}/Orchestration.md"
        p = os.path.join(common.vault_forge(cfg), rel)
        return rel, (p if os.path.isfile(p) else None), None
    path = vault.find_task_note(cfg, project, task)
    if not path:
        return None, None, orch.HEADING
    return os.path.relpath(path, common.vault_forge(cfg)).replace(os.sep, "/"), path, orch.HEADING


def _read(path):
    if not path:
        return None
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "replace").replace("\r\n", "\n")


def project_approved(cfg, project):
    return bool(orch.load(project, cfg=cfg)["approved"]["approved_hash"])


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime())


def _note_after_save(cfg, project, level, text, new, merged):
    """The note text with the level's block (and, in the project note, its table) replaced."""
    if level == "project":
        if text is None:
            return orch.render_note(project, new, merged=merged)
        return set_table(set_block(text, new), orch.render_table(merged))
    return set_block(text, new, orch.HEADING)


def save(cfg, body, forge_dir=None):
    """POST /api/orchestration for the project and task levels. (status, object)."""
    project, level, task, sha = body.get("project"), body.get("level"), body.get("task"), body.get("sha")
    if level not in ("project", "task"):
        return 400, {"error": "level must be project or task here (global edits become proposals)"}
    if sha is not None and not (isinstance(sha, str) and re.match(r"^[0-9a-f]{64}$", sha)):
        return 400, {"error": "sha must be the note's sha256 as the page read it, or null for a note that does not exist yet"}
    rel, path, heading = _paths(cfg, project, level, task)
    if rel is None:
        return 404, {"error": f"no such task: {task!r}"}
    prep = prepare(cfg, project, level, task, body.get("desired"), body.get("confirm_remove_hard_gate") is True, forge_dir)
    if not prep["ok"]:
        if "needs_confirm" in prep:
            return 422, {"error": "this edit removes or weakens a hard gate", "needs_confirm": prep["needs_confirm"]}
        return 422, {"error": "the orchestration is not valid", "errors": prep["errors"]}
    new, old = prep["new"], prep["old"]
    if body.get("dry_run") is True:  # the editor's live check: everything above, nothing written
        return 200, {"ok": True, "dry_run": True, "after_g2": project_approved(cfg, project) and not (level == "project" and path is None)}
    text = _read(path)
    if text is not None and pending.find(text) and pending.find(text)["kind"] != "orchestration":
        return 409, {"error": "this note has a pending change of another kind; decide it first"}
    if old is not None and orch.canonical(old) == orch.canonical(new) and not (text and pending.find(text)):
        return 200, {"ok": True, "unchanged": True, "note_sha": vault.sha256_file(path) if path else None}
    if text is None and level == "task":
        return 404, {"error": "the Task note is gone"}
    approved = project_approved(cfg, project)
    if level == "project" and text is None:
        approved = False
    if not approved:
        out = _note_after_save(cfg, project, level, text, new, prep["merged"])
        vault.vault_write_guarded(cfg, rel, out, sha)
        return 200, {"ok": True, "applied": True, "note_sha": vault.sha256_file(os.path.join(common.vault_forge(cfg), rel)),
                     "digest": orch.digest(prep["merged"])}
    diff = pending.unified(pretty(old or {"v": 1}), pretty(new))
    section = pending.build("orchestration", orch.hash_field(old or {"v": 1}), pretty(new), diff, now_iso())
    vault.vault_write_guarded(cfg, rel, pending.put(text, section), sha)
    return 200, {"ok": True, "pending": True, "diff": diff, "confirmed": prep["confirmed"],
                 "note_sha": vault.sha256_file(os.path.join(common.vault_forge(cfg), rel))}


def pending_of(cfg, project, level, task=None):
    """The pending orchestration change of a note, or None: {diff, at, base_ok}."""
    _, path, _ = _paths(cfg, project, level, task)
    text = _read(path)
    p = pending.find(text) if text else None
    if not p or p["kind"] != "orchestration":
        return None
    cur = orch.load(project, task if level == "task" else None, cfg=cfg)["levels"][level]
    return {"diff": p["diff"], "at": p["at"], "base_ok": p["base"] == orch.hash_field(cur or {"v": 1})}


def decide(cfg, body, forge_dir=None):
    """POST /api/orchestration/decide: apply (needs `confirmed: true`, the second click) or discard a pending change. (status, object)."""
    project, level, task, sha, decision = body.get("project"), body.get("level"), body.get("task"), body.get("sha"), body.get("decision")
    if level not in ("project", "task") or decision not in ("apply", "discard"):
        return 400, {"error": "level must be project or task and decision apply or discard"}
    if not (isinstance(sha, str) and re.match(r"^[0-9a-f]{64}$", sha)):
        return 400, {"error": "sha is required: the note's sha256 as the page read it"}
    if decision == "apply" and body.get("confirmed") is not True:
        return 400, {"error": "apply needs confirmed: true (the second click of the diff dialog)"}
    rel, path, heading = _paths(cfg, project, level, task)
    text = _read(path)
    p = pending.find(text) if text else None
    if not p or p["kind"] != "orchestration":
        return 404, {"error": "there is no pending change on this note"}
    if decision == "discard":
        vault.vault_write_guarded(cfg, rel, pending.strip(text), sha)
        return 200, {"ok": True, "discarded": True, "note_sha": vault.sha256_file(path)}
    try:
        new = json.loads(p["payload"])
    except ValueError:
        return 422, {"error": "the pending change is not valid JSON; discard it"}
    ld = orch.load(project, task if level == "task" else None, cfg=cfg, forge_dir=forge_dir)
    cur = ld["levels"][level]
    if p["base"] != orch.hash_field(cur or {"v": 1}):
        return 409, {"error": "the note's orchestration changed since this change was proposed; discard it and propose again"}
    glob, proj, tsk = ld["levels"]["global"], ld["levels"]["project"], ld["levels"]["task"]
    merged, problems = orch.merge([glob, new if level == "project" else proj, new if level == "task" else None])
    left = problems + orch.validate(merged)
    if left:
        return 422, {"error": "the pending change is no longer valid", "errors": left}
    why = priorart.gate_project(cfg, project) if level == "project" else None
    if why:
        return 409, {"error": why}
    out = _note_after_save(cfg, project, level, pending.strip(text), new, merged)
    if level == "project":
        out = render.set_frontmatter(out, {"approved_at": now_iso(), "approved_hash": orch.hash_field(new)})
    vault.vault_write_guarded(cfg, rel, out, sha)
    return 200, {"ok": True, "applied": True, "digest": orch.digest(merged), "note_sha": vault.sha256_file(path)}


# ------------------------------------------------------------------ global level: proposals

def proposals_dir(create=True):
    """$FORGE_STATE_DIR/proposals. Reading it (the page's list) never creates it."""
    if create:
        return common.state_dir("proposals")
    return os.path.join(os.path.expanduser(os.environ.get("FORGE_STATE_DIR", "~/.local/state/forge")), "proposals")


def propose(cfg, body, forge_dir=None):
    """Global level: validate, then write orchestration-<ts>.json and its .diff under $FORGE_STATE_DIR/proposals. Touches no Forge file."""
    prep = prepare(cfg, body.get("project"), "global", None, body.get("desired"), body.get("confirm_remove_hard_gate") is True, forge_dir)
    if not prep["ok"]:
        if "needs_confirm" in prep:
            return 422, {"error": "this edit removes or weakens a hard gate", "needs_confirm": prep["needs_confirm"]}
        return 422, {"error": "the orchestration is not valid", "errors": prep["errors"]}
    glob = orch.load(None, cfg=cfg, forge_dir=forge_dir)["levels"]["global"]
    if body.get("dry_run") is True:
        return 200, {"ok": True, "dry_run": True}
    if orch.canonical(glob) == orch.canonical(prep["new"]):
        return 200, {"ok": True, "unchanged": True}
    d, stamp = proposals_dir(), time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    name, n = f"orchestration-{stamp}.json", 1
    while os.path.exists(os.path.join(d, name)):
        n += 1
        name = f"orchestration-{stamp}-{n}.json"
    diff = pending.unified(pretty(glob), pretty(prep["new"]), "reference/orchestration.json", "proposed")
    common.write_atomic(os.path.join(d, name), json.dumps({"v": 1, "created": now_iso(), "base_digest": orch.digest(glob), "doc": prep["new"]}, indent=1))
    common.write_atomic(os.path.join(d, name[:-5] + ".diff"), diff + "\n")
    return 200, {"ok": True, "proposal": name, "diff": diff, "command": f"{APPLY_CMD} {os.path.join(d, name)}"}


def list_proposals(forge_dir=None):
    d, out = proposals_dir(create=False), []
    glob = None
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return out
    for name in names:
        if not PROPOSAL.match(name):
            continue
        rec = common.read_json(os.path.join(d, name), None)
        if not isinstance(rec, dict) or not isinstance(rec.get("doc"), dict):
            continue
        if glob is None:
            glob = orch.load(None, cfg={}, forge_dir=forge_dir)["levels"]["global"]
        try:
            with open(os.path.join(d, name[:-5] + ".diff")) as f:
                diff = f.read()
        except OSError:
            diff = ""
        out.append({"file": name, "created": rec.get("created"), "base_ok": rec.get("base_digest") == orch.digest(glob), "diff": diff[:20000],
                    "command": f"{APPLY_CMD} {os.path.join(d, name)}"})
    return out


def discard_proposal(name):
    if not PROPOSAL.match(str(name)):
        return 400, {"error": "not a proposal file name"}
    d, found = proposals_dir(create=False), False
    for ext in (".json", ".diff"):
        try:
            os.remove(os.path.join(d, name[:-5] + ext))
            found = True
        except OSError:
            pass
    return (200, {"ok": True, "discarded": True}) if found else (404, {"error": "no such proposal"})


def format_default(doc):
    """reference/orchestration.json's style: one top-level key per line, one node per line."""
    lines = []
    for k, v in doc.items():
        if k == "nodes":
            continue
        lines.append(f' "{k}": {json.dumps(v)},')
    lines.append(' "nodes": [')
    lines += [f"  {json.dumps(n)}," for n in doc.get("nodes", [])]
    if doc.get("nodes"):
        lines[-1] = lines[-1].rstrip(",")
    lines += [" ]"]
    return "{\n" + "\n".join(lines) + "\n}\n"


def apply_proposal(path, forge_dir=None, confirm_hard_gate=False, write=True):
    """Forge-chat side: check a proposal against the current default and write reference/orchestration.json. Never commits.
    Returns (ok, message, diff)."""
    rec = common.read_json(path, None)
    if not isinstance(rec, dict) or not isinstance(rec.get("doc"), dict):
        return False, f"{path} is not an orchestration proposal", ""
    dest = orch.default_path(forge_dir)
    cur = common.read_json(dest, {})
    if rec.get("base_digest") != orch.digest(cur):
        return False, "the default changed since this proposal was made; propose again from the UI", ""
    doc = rec["doc"]
    refusals = orch.validate(doc)
    if refusals:
        return False, "refused: " + "; ".join(refusals), ""
    plain = orch.validate(_plain(doc))
    if _hard(plain) and not confirm_hard_gate:
        return False, "this removes or weakens a hard gate; read the diff and pass --confirm-remove-hard-gate to apply it", ""
    text = format_default(doc)
    with open(dest, encoding="utf-8") as f:
        old = f.read()
    diff = pending.unified(old, text, "reference/orchestration.json", "proposed")
    if write:
        common.write_atomic(dest, text)
    return True, "written; review the diff and commit it" if write else "checked; nothing written", diff
