"""The Roles.md writer: one role block at a time, every other line left exactly as it was. Standard library only.

    clean(cfg, role)                    -> (role, error): the fields as they will be written, skill rows checked against the local store
    edit(text, orig_name, role)         -> the Roles.md text with that role's four labelled lines and skills table replaced (or the role added)
    save(cfg, body) / decide(cfg, body) POST /api/roles and /api/roles/decide: before G2 the file is rewritten, after G2 a `## Pending change`
                                         section holds the whole proposed file and its diff until the user applies or discards it

A line the editor does not know (a note under a role, the `## Verifier skill` section, the older `## Pending (...)` list) is kept in place.
A skill key must be in the verified local store (its repo and commit are filled from there); a row with no key is a GAP row.
"""
import hashlib, os, re

from . import common, orchsave, pending, skills as skillslib, uiroles, vault

LABELS = ("Why this project needs it", "Owns", "Covers (Task ids)", "Nearest catalog role")
FIELD = dict(zip(LABELS, ("why", "owns", "covers", "nearest_raw")))
_LINE = re.compile(r"^- \*\*(.+?):\*\*[ \t]*(.*)$")
_TASK = re.compile(r"^[A-Za-z]+-\d+[A-Za-z]?$")
HEADER = ["| Skill key | Repo | Commit | Match | What it does not cover |", "|---|---|---|---|---|"]
MAX_SKILLS = 20


def _one(v, limit):
    return " ".join(str(v or "").replace("|", "/").split())[:limit]


def _store(cfg):
    s = skillslib.settings(cfg)
    return skillslib.load_index(s["store"])["skills"]


def clean(cfg, role):
    """(clean role, None) or (None, why not). Skill rows get repo and commit from the verified store."""
    if not isinstance(role, dict):
        return None, "role must be an object"
    name = _one(role.get("name"), 80)
    if not name or name.startswith(("#", "Pending")) or name == "Verifier skill":
        return None, "role name is empty or reserved"
    covers = role.get("covers", [])
    if not isinstance(covers, list) or len(covers) > 60 or not all(isinstance(c, str) and _TASK.match(c) for c in covers):
        return None, "covers must be a list of Task ids"
    rows = role.get("skills", [])
    if not isinstance(rows, list) or len(rows) > MAX_SKILLS:
        return None, f"a role lists at most {MAX_SKILLS} skills"
    out_rows, index = [], None
    for r in rows:
        if not isinstance(r, dict):
            return None, "each skill must be an object"
        key, label = _one(r.get("key"), 200), str(r.get("match") or "")
        if label not in uiroles.LABELS:
            return None, f"match must be one of {', '.join(uiroles.LABELS)}"
        if not key:
            if label != "GAP":
                return None, "a row without a skill key must be a GAP"
            out_rows.append({"key": "", "repo": "", "commit": "", "match": "GAP", "gap_note": _one(r.get("gap_note"), 300)})
            continue
        try:
            index = index if index is not None else _store(cfg)
        except Exception:
            return None, "the local skills store is not available (bin/skills sync)"
        e = index.get(key)
        if not e:
            return None, f"{key} is not in the local skills store"
        out_rows.append({"key": key, "repo": str(e.get("repository") or ""), "commit": str(e.get("commit") or "")[:7], "match": label,
                         "gap_note": _one(r.get("gap_note"), 300)})
    return {"name": name, "why": _one(role.get("why"), 600), "owns": _one(role.get("owns"), 600), "covers": covers,
            "nearest_raw": _one(role.get("nearest_raw"), 300), "skills": out_rows}, None


def _table(rows):
    body = [f"| `{r['key']}` | {r['repo']} | {r['commit']} | {r['match']} | {r['gap_note']} |" if r["key"] else
            f"| (none) | | | GAP | {r['gap_note']} |" for r in rows]
    return HEADER + body


def _labelled(role):
    return {label: f"- **{label}:** " + (", ".join(role["covers"]) if FIELD[label] == "covers" else role[FIELD[label]]) for label in LABELS}


def render_block(role):
    return [f"## {role['name']}", *_labelled(role).values(), "", *_table(role["skills"])]


def _span(lines, name):
    for i, line in enumerate(lines):
        if line.rstrip() == f"## {name}":
            j = next((k for k in range(i + 1, len(lines)) if lines[k].startswith("## ")), len(lines))
            return i, j
    return None


def edit(text, orig_name, role):
    """The text with `orig_name`'s block rewritten from `role`; `orig_name` None adds the role before the Verifier or Pending sections.
    ValueError if the role to edit is not there or the new name is taken."""
    lines = text.replace("\r\n", "\n").rstrip("\n").split("\n")
    if role["name"] != orig_name and _span(lines, role["name"]):
        raise ValueError(f"a role named {role['name']!r} already exists")
    if orig_name is None:
        at = next((i for i, l in enumerate(lines) if l.startswith("## ") and (l[3:].strip() == "Verifier skill" or l[3:].strip().startswith("Pending"))), len(lines))
        block = render_block(role) + [""]
        new = lines[:at] + ([""] if at and lines[at - 1].strip() else []) + block + lines[at:]
        return "\n".join(new).rstrip("\n") + "\n"
    sp = _span(lines, orig_name)
    if not sp:
        raise ValueError(f"no role named {orig_name!r}")
    s, e = sp
    want, seen, table_done, body, last_label = _labelled(role), set(), False, [], None
    for line in lines[s + 1:e]:
        m = _LINE.match(line)
        if m and m.group(1) in want:
            body.append(want[m.group(1)])
            seen.add(m.group(1))
            last_label = len(body)
        elif line.startswith("|"):
            if not table_done:
                body += _table(role["skills"])
                table_done = True
        else:
            body.append(line)
    missing = [want[x] for x in LABELS if x not in seen]
    body[last_label if last_label is not None else 0:last_label if last_label is not None else 0] = missing
    if not table_done:
        body += ([""] if body and body[-1].strip() else []) + _table(role["skills"])
    if body and body[-1].strip():
        body.append("")
    new = lines[:s] + [f"## {role['name']}"] + body + lines[e:]
    return "\n".join(new).rstrip("\n") + "\n"


# ------------------------------------------------------------------ HTTP-facing

def _rel(project):
    return f"{project}/Roles.md"


def _read(cfg, project):
    path = os.path.join(common.vault_forge(cfg), _rel(project))
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "replace").replace("\r\n", "\n"), path
    except OSError:
        return None, path


def _hash(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def pending_of(cfg, project):
    text, _ = _read(cfg, project)
    p = pending.find(text) if text else None
    if not p or p["kind"] != "roles":
        return None
    return {"diff": p["diff"], "at": p["at"], "base_ok": p["base"] == _hash(pending.strip(text))}


def save(cfg, body):
    """POST /api/roles. (status, object)."""
    project, sha, orig = body.get("project"), body.get("sha"), body.get("orig_name")
    if not (isinstance(sha, str) and re.match(r"^[0-9a-f]{64}$", sha)):
        return 400, {"error": "sha is required: the note's sha256 as the page read it"}
    if orig is not None and not isinstance(orig, str):
        return 400, {"error": "orig_name must be a role name or null"}
    role, err = clean(cfg, body.get("role"))
    if err:
        return 422, {"error": err}
    text, path = _read(cfg, project)
    if text is None:
        return 404, {"error": "this project has no Roles.md"}
    live = pending.strip(text) if pending.find(text) else text
    try:
        new = edit(live, orig, role)
    except ValueError as ex:
        return 422, {"error": str(ex)}
    if new == live and live == text:
        return 200, {"ok": True, "unchanged": True, "note_sha": vault.sha256_file(path)}
    if not orchsave.project_approved(cfg, project):
        vault.vault_write_guarded(cfg, _rel(project), new, sha)
        return 200, {"ok": True, "applied": True, "note_sha": vault.sha256_file(path)}
    diff = pending.unified(live, new, "Roles.md", "proposed")
    section = pending.build("roles", _hash(live), new, diff, orchsave.now_iso())
    vault.vault_write_guarded(cfg, _rel(project), pending.put(live, section), sha)
    return 200, {"ok": True, "pending": True, "diff": diff, "note_sha": vault.sha256_file(path)}


def decide(cfg, body):
    """POST /api/roles/decide: apply (needs `confirmed: true`) or discard the pending Roles.md change. (status, object)."""
    project, sha, decision = body.get("project"), body.get("sha"), body.get("decision")
    if decision not in ("apply", "discard"):
        return 400, {"error": "decision must be apply or discard"}
    if not (isinstance(sha, str) and re.match(r"^[0-9a-f]{64}$", sha)):
        return 400, {"error": "sha is required: the note's sha256 as the page read it"}
    if decision == "apply" and body.get("confirmed") is not True:
        return 400, {"error": "apply needs confirmed: true (the second click of the diff dialog)"}
    text, path = _read(cfg, project)
    p = pending.find(text) if text else None
    if not p or p["kind"] != "roles":
        return 404, {"error": "there is no pending change on Roles.md"}
    live = pending.strip(text)
    if decision == "discard":
        vault.vault_write_guarded(cfg, _rel(project), live, sha)
        return 200, {"ok": True, "discarded": True, "note_sha": vault.sha256_file(path)}
    if p["base"] != _hash(live):
        return 409, {"error": "Roles.md changed since this change was proposed; discard it and propose again"}
    vault.vault_write_guarded(cfg, _rel(project), p["payload"].rstrip("\n") + "\n", sha)
    return 200, {"ok": True, "applied": True, "note_sha": vault.sha256_file(path)}
