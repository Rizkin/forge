"""Roles & Skills for the UI: parse Forge/<project>/Roles.md (templates/roles.md), join it with the Tasks, list the mismatches. Read-only.

Only the Roles.md fields the UI shows are returned: per role why, owns, covers, nearest catalog role, and the skills table (key, repo,
commit, match label, what it does not cover). Note bodies are never returned. Skill text comes from the verified local store.
"""
import os, re
from . import common, pending, skills as skillslib, vault

LABELS = ("EXACT", "RELATED", "NEAREST", "GAP")
LABELLED = {"Why this project needs it": "why", "Owns": "owns", "Covers (Task ids)": "covers", "Nearest catalog role": "nearest"}
_LINE = re.compile(r"^- \*\*(.+?):\*\*[ \t]*(.*)$")
_NEAREST = re.compile(r"^row (\d+), (.+?), (.+?) \((.+)\)$")
_KEY = re.compile(r"`([^`\s]+:[^`\s]+)`")
_TASK_ID = re.compile(r"\b[A-Za-z]+-\d+[A-Za-z]?\b")
_CACHE = {}  # key -> (mtime_ns, first paragraph)


def _row(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def parse(text):
    """{"roles": [...], "verifier": [keys], "pending": [lines], "intro": [lines], "unknown": [(line number, text)]}.
    Every line is accounted for: a line the parser does not recognise lands in `unknown` (the handoff's no-unknown-lines check)."""
    if pending.HEADING in text:  # a proposed Roles.md waits in its own section; its lines are not part of the roles
        text = pending.strip(text)
    fm, body = vault.split_note(text)
    off = text.replace("\r\n", "\n").count("\n") - body.count("\n")
    out = {"roles": [], "verifier": [], "pending": [], "intro": [], "unknown": [], "project": fm.get("project", ""), "type": fm.get("type", "")}
    role, section = None, "intro"
    for i, line in enumerate(body.split("\n"), 1 + off):
        s = line.rstrip()
        if not s.strip():
            continue
        if s.startswith("# ") and role is None and section == "intro":
            continue
        if s.startswith("## "):
            name = s[3:].strip()
            if name == "Verifier skill":
                role, section = None, "verifier"
            elif name.startswith("Pending"):
                role, section = None, "pending"
            else:
                role = {"name": name, "why": "", "owns": "", "covers": [], "nearest": None, "nearest_raw": "", "skills": []}
                out["roles"].append(role)
                section = "role"
            continue
        if section == "intro":
            out["intro"].append(s)
        elif section == "verifier":
            out["verifier"] += _KEY.findall(s)
            if not _KEY.search(s):
                out["unknown"].append((i, s))
        elif section == "pending":
            if s.startswith("- "):
                out["pending"].append(s[2:])
            else:
                out["unknown"].append((i, s))
        elif section == "role":
            m = _LINE.match(s)
            if m and m.group(1) in LABELLED:
                f, v = LABELLED[m.group(1)], m.group(2).strip()
                if f == "covers":
                    role["covers"] = _TASK_ID.findall(v)
                elif f == "nearest":
                    role["nearest_raw"] = v
                    nm = _NEAREST.match(v)
                    role["nearest"] = {"row": int(nm.group(1)), "category": nm.group(2), "status": nm.group(3), "role": nm.group(4)} if nm else None
                else:
                    role[f] = v
            elif s.startswith("|"):
                cells = _row(s)
                if cells and cells[0] in ("Skill key",) or set(s.replace("|", "").strip()) <= set("-: "):
                    continue
                if len(cells) < 5:
                    out["unknown"].append((i, s))
                    continue
                key = _KEY.search(cells[0])
                label = cells[3].strip()
                role["skills"].append({"key": key.group(1) if key else None, "repo": cells[1], "commit": cells[2],
                                       "match": label if label in LABELS else (label or None), "gap_note": cells[4]})
            else:
                out["unknown"].append((i, s))
    return out


def first_paragraph(text):
    body = vault.split_note(text)[1]
    for block in re.split(r"\n\s*\n", body):
        b = block.strip()
        if b and not b.startswith(("#", "```", "|", "---")):
            return " ".join(b.split())[:600]
    return ""


def skill_info(cfg, key, with_text=False):
    """{key, name, repo, commit, license, words, paragraph, hash_ok, error} from the verified store. Never raises."""
    info = {"key": key, "name": None, "paragraph": "", "hash_ok": None, "error": None}
    try:
        s = skillslib.settings(cfg)
        index = skillslib.load_index(s["store"])
        e = index["skills"].get(key)
        if not e:
            info["error"] = "not in the local store"
            return info
        info.update(name=e.get("name"), repo=e.get("repository"), commit=e.get("commit"), license=e.get("license"), words=e.get("words"))
        try:
            path, text = skillslib._read_verified(s["store"], index, key)
        except skillslib.SkillError as ex:
            info["hash_ok"], info["error"] = False, str(ex)[:160]
            return info
        info["hash_ok"] = True
        hit = _CACHE.get(key)
        mt = os.stat(path).st_mtime_ns
        if hit and hit[0] == mt:
            info["paragraph"] = hit[1]
        else:
            info["paragraph"] = first_paragraph(text)
            _CACHE[key] = (mt, info["paragraph"])
        if with_text:
            info["text"] = text
    except skillslib.SkillError as ex:
        info["error"] = str(ex)[:160]
    except Exception as ex:
        common.log_error("uiroles.skill_info", ex)
        info["error"] = "store unreadable"
    return info


def build(cfg, project, tasks, orch_doc, live_ids=()):
    """The /api/roles payload. `tasks` are board task dicts; `live_ids` the ids running now."""
    path = os.path.join(common.vault_forge(cfg), project, "Roles.md")
    try:
        with vault.open_note(cfg, path, "r", encoding="utf-8", errors="replace") as f:
            parsed = parse(f.read())
    except OSError:
        return {"project": project, "found": False, "roles": [], "skills": [], "matrix": {"roles": [], "tasks": []}, "mismatches": [], "unknown_lines": []}
    by_id = {t["id"]: t for t in tasks}
    names = [r["name"] for r in parsed["roles"]]
    nodes = (orch_doc or {}).get("nodes", [])
    build_steps = [n["id"] for n in nodes if n.get("kind") in ("Build", "Fix", "Ralph") and n.get("skills", True)]
    verify_steps = [n["id"] for n in nodes if n.get("kind") == "Verify" and n.get("verify_skills", True)]
    roles_out, skill_rows, table_keys = [], {}, {}
    for r in parsed["roles"]:
        tasks_cov = [{"id": tid, "status": by_id[tid]["status"] if tid in by_id else None, "known": tid in by_id,
                      "lists_role": (r["name"] in by_id[tid]["roles"]) if tid in by_id else None} for tid in r["covers"]]
        table_keys[r["name"]] = {s["key"] for s in r["skills"] if s["key"]}
        roles_out.append({**{k: r[k] for k in ("name", "why", "owns", "covers", "nearest", "nearest_raw", "skills")}, "tasks": tasks_cov,
                          "active": any(t["id"] in live_ids or t["status"] == "doing" for t in tasks_cov),
                          "has_gap": any(s["match"] == "GAP" for s in r["skills"])})
        for s in r["skills"]:
            if not s["key"]:
                continue
            row = skill_rows.setdefault(s["key"], {"key": s["key"], "repo": s["repo"], "commit": s["commit"], "matches": [], "roles": [],
                                                   "tasks": [], "verify_tasks": []})
            if s["match"] not in row["matches"]:
                row["matches"].append(s["match"])
            row["roles"].append(r["name"])
    for t in tasks:
        for key in t["skills"]:
            skill_rows.setdefault(key, {"key": key, "repo": key.split(":")[0], "commit": None, "matches": [], "roles": [], "tasks": [], "verify_tasks": []})["tasks"].append(t["id"])
        for key in t["verify_skills"]:
            skill_rows.setdefault(key, {"key": key, "repo": key.split(":")[0], "commit": None, "matches": [], "roles": [], "tasks": [], "verify_tasks": []})["verify_tasks"].append(t["id"])
    for key in parsed["verifier"]:
        skill_rows.setdefault(key, {"key": key, "repo": key.split(":")[0], "commit": None, "matches": [], "roles": [], "tasks": [], "verify_tasks": []})["verifier_default"] = True
    for row in skill_rows.values():
        info = skill_info(cfg, row["key"])
        row.update(name=info.get("name"), paragraph=info["paragraph"], hash_ok=info["hash_ok"], store_error=info["error"],
                   receives={"build": build_steps if row["tasks"] else [], "verify": verify_steps if (row["verify_tasks"] or row.get("verifier_default")) else []})
    mism = []
    for t in tasks:
        for rn in t["roles"]:
            if rn not in names:
                mism.append({"rule": 1, "task": t["id"], "role": rn, "text": f"{t['id']} has role '{rn}', which is not in Roles.md"})
        have = set().union(*[table_keys.get(rn, set()) for rn in t["roles"]]) if t["roles"] else None
        for key in t["skills"]:
            if have is not None and key not in have:
                mism.append({"rule": 2, "task": t["id"], "skill": key, "text": f"{t['id']} uses {key}, which is in none of its roles' tables"})
        if len(t["skills"]) > 3:
            mism.append({"rule": 3, "task": t["id"], "text": f"{t['id']} lists {len(t['skills'])} skills (at most 3)"})
        if len(t["verify_skills"]) > 1:
            mism.append({"rule": 3, "task": t["id"], "text": f"{t['id']} lists {len(t['verify_skills'])} verify_skills (at most 1)"})
    for r in roles_out:
        for c in r["tasks"]:
            if c["known"] and c["lists_role"] is False:
                mism.append({"rule": 4, "task": c["id"], "role": r["name"], "text": f"Roles.md says {r['name']} covers {c['id']}, but the Task does not list that role"})
        if r["has_gap"]:
            todo = [c["id"] for c in r["tasks"] if c["status"] == "todo"]
            if todo:
                mism.append({"rule": 5, "role": r["name"], "text": f"{r['name']} has a GAP and still has todo Tasks: {', '.join(todo)}"})
    matrix = {"roles": names, "tasks": []}
    for t in tasks:
        if not (t["roles"] or t["skills"]):
            continue
        matrix["tasks"].append({"id": t["id"], "status": t["status"], "epic": t.get("epic"), "story": t.get("story"),
                                "cells": {rn: [k for k in t["skills"] if k in table_keys.get(rn, ())] for rn in names if rn in t["roles"]},
                                "verify": t["verify_skills"], "roles": t["roles"]})
    return {"project": project, "found": True, "roles": roles_out, "skills": sorted(skill_rows.values(), key=lambda r: r["key"]), "matrix": matrix,
            "mismatches": mism, "verifier_skills": parsed["verifier"], "pending": parsed["pending"], "unknown_lines": [(line, "unrecognized role line") for line, _ in parsed["unknown"]]}
