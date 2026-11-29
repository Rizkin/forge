"""C7: the prior-art check G1 needs, plus the C8 brief (forgelib/brief.py): the hash, and so prior_art_approved, covers both.
It reads the Epic and the project's Prior-art note and never fetches a link: the user judges the links at G1.

    check(epic_text, note_text) -> {"refused": [..], "waived": [..], "hash": hex}
    approval(epic_text, note_text) -> the same, also refused unless prior_art_approved matches the hash
    gate_epic(cfg, project, slug) / gate_project(cfg, project) -> a refusal line, or None (bin/build, the G2 approved_hash)

The Epic declares `capabilities` and `skill_work` in its frontmatter and has a `## Prior art` section of at most 10 lines: a link to
[[Prior-art]] and one table row per capability (capability | build/buy/adapt/reuse | evidence | why). Evidence is links, or `no results`.
The Prior-art note records each search under `## <capability>` as `- <source> | query: <text> | <links | no results | failed: reason>`.
Every capability needs a search that ran for github, registry and saas, plus skills when skill_work is true. A source whose searches all
failed is refused unless `prior_art_waivers` lists `"<capability> | <source> | <token> | <date> <the user's words>"`; the token hashes
those failed search lines, so a waiver covers that capability, that source and those searches only. Anything unreadable is refused.
An Epic with `shape: skipped` (no Shape, so no G1) or `status: done` is not gated.
"""
import hashlib, json, os, re
from . import brief, common, vault

DECISIONS = {"build", "buy", "adapt", "reuse"}
SOURCES = ("github", "registry", "saas")
NO_RESULTS = "no results"
SECTION_CAP = 10
EPIC_CAP = 40
URL = re.compile(r"https?://[^\s|<>()\[\]]+")
SEARCH = re.compile(r"^- (\w+) \| query: (.+?) \| (.+)$")
WAIVER = re.compile(r"^(.+?) \| (\w+) \| ([0-9a-f]{12}) \| (\S.*)$")


def _sections(body):
    out, name = {}, None
    for line in body.split("\n"):
        m = re.match(r"^## +(.+?) *$", line)
        if m:
            name = m.group(1).strip().lower()
            out.setdefault(name, [])
        elif name is not None:
            out[name].append(line)
    return {k: [l for l in v if l.strip()] for k, v in out.items()}


def _cells(line):
    s = line.strip()
    return [c.strip() for c in s.strip("|").split("|")] if s.startswith("|") and s.endswith("|") else None


def _rows(lines, refused):
    rows = {}
    for line in lines:
        cells = _cells(line)
        if cells is None or all(set(c) <= set("-: ") for c in cells) or [c.lower() for c in cells][:2] == ["capability", "decision"]:
            continue
        if len(cells) != 4:
            refused.append(f"prior-art row needs 4 cells (capability | decision | evidence | why): {line.strip()}")
            continue
        cap = cells[0].lower()
        if cap in rows:
            refused.append(f"capability '{cells[0]}' has more than one prior-art row")
        rows[cap] = cells
    return rows


def _searches(note_body, refused):
    out = {}
    for cap, lines in _sections(note_body).items():
        for line in lines:
            m = SEARCH.match(line.strip())
            if not m:
                refused.append(f"Prior-art note, '{cap}': cannot read search line: {line.strip()}")
                continue
            source, result = m.group(1).lower(), m.group(3).strip()
            urls = URL.findall(result)
            if result.lower().startswith("failed:"):
                kind = "failed"
            elif result.lower() == NO_RESULTS:
                kind = "none"
            elif urls and not URL.sub("", result).strip(" ,;"):
                kind = "links"
            else:
                refused.append(f"Prior-art note, '{cap}': result must be links, 'no results' or 'failed: reason': {line.strip()}")
                continue
            out.setdefault(cap, []).append((source, kind, set(urls), line.strip()))
    return out


def failure_token(lines):
    return hashlib.sha256("\n".join(sorted(lines)).encode()).hexdigest()[:12]


def _waivers(fm, refused):
    if fm.get("prior_art_waiver"):
        refused.append("prior_art_waiver waives everything; record one prior_art_waivers entry per capability and source the user waived")
    raw = fm.get("prior_art_waivers") or []
    if not isinstance(raw, list):
        refused.append("prior_art_waivers must be a list")
        return {}, []
    out, canon = {}, []
    for w in raw:
        m = WAIVER.match(str(w).strip())
        if not m:
            refused.append(f"cannot read waiver (capability | source | token | date and the user's words): {w}")
            continue
        out[(m.group(1).strip().lower(), m.group(2).lower())] = (m.group(3), m.group(4).strip())
        canon.append(str(w).strip())
    return out, canon


def check(epic_text, note_text):
    refused, waived = [], []
    fm, body = vault.split_note(epic_text or "")
    _, note_body = vault.split_note(note_text or "")
    caps = fm.get("capabilities")
    skill_work = fm.get("skill_work")
    waivers, waiver_canon = _waivers(fm, refused)
    if not isinstance(caps, list) or not [c for c in caps if str(c).strip()]:
        refused.append("Epic frontmatter needs capabilities: [..], the major capabilities searched for")
        caps = []
    if not isinstance(skill_work, bool):
        refused.append("Epic frontmatter needs skill_work: true or false")
    caps = [str(c).strip().lower() for c in caps if str(c).strip()]
    body_lines = body.rstrip("\n").split("\n")
    if len(body_lines) > EPIC_CAP:
        refused.append(f"Epic is {len(body_lines)} lines; the cap is {EPIC_CAP}")
    sections = _sections(body)
    brief_refused, brief_lines = brief.check(sections)
    refused.extend(brief_refused)
    section = sections.get("prior art")
    if section is None:
        refused.append("Epic has no '## Prior art' section")
        section = []
    elif len(section) > SECTION_CAP:
        refused.append(f"'## Prior art' is {len(section)} lines; the cap is {SECTION_CAP}")
    if section and not any("[[Prior-art]]" in l for l in section):
        refused.append("'## Prior art' must link [[Prior-art]], the searches behind it")
    if not note_text:
        refused.append("no Prior-art note: record the searches in Forge/<project>/Prior-art.md")
    rows = _rows(section, refused)
    searches = _searches(note_body, refused)
    needed = SOURCES + (("skills",) if skill_work is True else ())
    for cap in caps:
        row = rows.get(cap)
        found = searches.get(cap, [])
        if not row:
            refused.append(f"capability '{cap}' has no prior-art row")
        else:
            decision, evidence, why = row[1].lower(), row[2], row[3]
            if decision not in DECISIONS:
                refused.append(f"'{cap}': decision must be build, buy, adapt or reuse, not '{row[1]}'")
            if not why:
                refused.append(f"'{cap}': the row gives no reason")
            recorded = set().union(*[u for _, _, u, _ in found]) if found else set()
            if evidence.lower() == NO_RESULTS:
                if recorded:
                    refused.append(f"'{cap}': says no results, but the searches found links; cite them")
                if decision != "build":
                    refused.append(f"'{cap}': with no results the decision can only be build")
            else:
                urls = URL.findall(evidence)
                if not urls or URL.sub("", evidence).strip(" ,;"):
                    refused.append(f"'{cap}': evidence must be links or 'no results'")
                for u in urls:
                    if u not in recorded:
                        refused.append(f"'{cap}': evidence link {u} is not in the recorded searches")
        for source in needed:
            mine = [(k, l) for s, k, _, l in found if s == source]
            if not mine:
                refused.append(f"'{cap}': no {source} search recorded")
                continue
            if {k for k, _ in mine} != {"failed"}:
                continue
            token = failure_token([l for _, l in mine])
            got = waivers.get((cap, source))
            if got and got[0] == token:
                waived.append(f"'{cap}': every {source} search failed (waived: {got[1]})")
                continue
            entry = f'"{cap} | {source} | {token} | <date> <the user\'s words>"'
            lead = (f"'{cap}': every {source} search failed since the waiver was given; a new failure needs a new waiver"
                    if got else f"'{cap}': every {source} search failed")
            refused.append(f"{lead}; retry, or the user waives it at G1: add {entry} to prior_art_waivers")
    for cap in rows:
        if cap not in caps:
            refused.append(f"prior-art row '{cap}' is not a declared capability")
    canon = json.dumps({"caps": caps, "skill_work": skill_work, "waivers": sorted(waiver_canon), "section": section, "note": note_body.strip(),
                        "brief": [l.strip() for l in brief_lines]}, sort_keys=True)
    return {"refused": refused, "waived": waived, "hash": hashlib.sha256(canon.encode()).hexdigest()}


def approval(epic_text, note_text):
    r = check(epic_text, note_text)
    approved = str(vault.split_note(epic_text or "")[0].get("prior_art_approved") or "")
    if not approved:
        r["refused"].append("no prior_art_approved: G1 has not approved this prior art")
    elif approved != r["hash"]:
        r["refused"].append("prior art changed since G1 approved it; show it at G1 again")
    return r


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _exempt(fm):
    return str(fm.get("shape") or "").lower() == "skipped" or str(fm.get("status") or "").lower() == "done"


def gate_epic(cfg, project, slug):
    """Why a build or G2 may not go ahead on Epic-<slug>, or None."""
    if not vault._safe_name(project) or not vault._safe_name(f"Epic-{slug}.md"):
        return f"FAIL: G1 prior art: bad project or Epic name {project!r}/{slug!r}"
    root = os.path.join(common.vault_forge(cfg), project)
    epic = _read(os.path.join(root, f"Epic-{slug}.md"))
    if epic is None:
        return f"FAIL: G1 prior art: no Epic-{slug}.md in Forge/{project}"
    if _exempt(vault.split_note(epic)[0]):
        return None
    r = approval(epic, _read(os.path.join(root, "Prior-art.md")))
    if not r["refused"]:
        return None
    return (f"FAIL: G1 prior art for Epic-{slug} is missing, unapproved or changed since G1 ({len(r['refused'])} refusal(s): "
            f"{r['refused'][-1]}). Run bin/priorart check --project {project} --epic {slug} --approved; present it at G1 again.")


def gate_project(cfg, project):
    """Why G2 may not set approved_hash for the project, or None: every Epic not done or skipped must pass gate_epic."""
    if not vault._safe_name(project):
        return f"FAIL: G1 prior art: bad project name {project!r}"
    root = os.path.join(common.vault_forge(cfg), project)
    try:
        slugs = sorted(n[len("Epic-"):-len(".md")] for n in os.listdir(root) if n.startswith("Epic-") and n.endswith(".md"))
    except OSError:
        slugs = []
    if not slugs:
        return f"FAIL: G1 prior art: no Epic in Forge/{project}; G2 approves an Epic"
    for slug in slugs:
        why = gate_epic(cfg, project, slug)
        if why:
            return why
    return None
