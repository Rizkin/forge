"""C7: the prior-art check G1 needs. It reads the Epic and the project's Prior-art note and never fetches a link: the user judges the links at G1.

    check(epic_text, note_text) -> {"refused": [..], "waived": [..], "hash": hex}

The Epic declares `capabilities` and `skill_work` in its frontmatter and has a `## Prior art` section of at most 10 lines: a link to
[[Prior-art]] and one table row per capability (capability | build/buy/adapt/reuse | evidence | why). Evidence is links, or `no results`.
The Prior-art note records each search under `## <capability>` as `- <source> | query: <text> | <links | no results | failed: reason>`.
Every capability needs a search that ran for github, registry and saas, plus skills when skill_work is true. A source whose searches all
failed is refused unless the Epic carries `prior_art_waiver` (the user's waiver at G1). Anything the check cannot read is refused.
"""
import hashlib, json, re
from . import vault

DECISIONS = {"build", "buy", "adapt", "reuse"}
SOURCES = ("github", "registry", "saas")
NO_RESULTS = "no results"
SECTION_CAP = 10
EPIC_CAP = 40
URL = re.compile(r"https?://[^\s|<>()\[\]]+")
SEARCH = re.compile(r"^- (\w+) \| query: (.+?) \| (.+)$")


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
            out.setdefault(cap, []).append((source, kind, set(urls)))
    return out


def check(epic_text, note_text):
    refused, waived = [], []
    fm, body = vault.split_note(epic_text or "")
    _, note_body = vault.split_note(note_text or "")
    caps = fm.get("capabilities")
    skill_work = fm.get("skill_work")
    waiver = str(fm.get("prior_art_waiver") or "").strip()
    if not isinstance(caps, list) or not [c for c in caps if str(c).strip()]:
        refused.append("Epic frontmatter needs capabilities: [..], the major capabilities searched for")
        caps = []
    if not isinstance(skill_work, bool):
        refused.append("Epic frontmatter needs skill_work: true or false")
    caps = [str(c).strip().lower() for c in caps if str(c).strip()]
    body_lines = body.rstrip("\n").split("\n")
    if len(body_lines) > EPIC_CAP:
        refused.append(f"Epic is {len(body_lines)} lines; the cap is {EPIC_CAP}")
    section = _sections(body).get("prior art")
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
            recorded = set().union(*[u for _, _, u in found]) if found else set()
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
            kinds = {k for s, k, _ in found if s == source}
            if not kinds:
                refused.append(f"'{cap}': no {source} search recorded")
            elif kinds == {"failed"}:
                (waived if waiver else refused).append(f"'{cap}': every {source} search failed" + (f" (waived: {waiver})" if waiver else "; retry, or the user waives it at G1"))
    for cap in rows:
        if cap not in caps:
            refused.append(f"prior-art row '{cap}' is not a declared capability")
    canon = json.dumps({"caps": caps, "skill_work": skill_work, "waiver": waiver, "section": section, "note": note_body.strip()}, sort_keys=True)
    return {"refused": refused, "waived": waived, "hash": hashlib.sha256(canon.encode()).hexdigest()}
