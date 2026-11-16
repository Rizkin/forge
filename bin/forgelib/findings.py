"""Reviewer findings as data: parse a reply, decide whether a fix round is required, scope a re-review to the fix diff."""
import json, os

SEVERITIES = ("blocker", "major", "minor")
STATUSES = ("fixed", "not_fixed")


def _reply(text):
    """The first JSON object in `text` that has a `findings` list, or None."""
    dec, text = json.JSONDecoder(), text or ""
    i = text.find("{")
    while i != -1:
        try:
            obj, _ = dec.raw_decode(text, i)
        except ValueError:
            obj = None
        if isinstance(obj, dict) and isinstance(obj.get("findings"), list):
            return obj
        i = text.find("{", i + 1)
    return None


def normalize(x):
    sev = str(x.get("severity", "")).strip().lower()
    line = x.get("line")
    if isinstance(line, str) and line.strip().isdigit():
        line = int(line)
    return {"severity": sev if sev in SEVERITIES else "minor", "file": str(x.get("file") or ""),
            "line": line if isinstance(line, int) else None, "claim": str(x.get("claim") or ""),
            "evidence": str(x.get("evidence") or "")}


def parse_reply(text):
    """{"findings": [...], "prior": [{"id", "status"}]} from a reviewer's reply, or None when nothing parses.
    A prior status that is not fixed/not_fixed counts as not_fixed."""
    obj = _reply(text)
    if obj is None:
        return None
    prior = []
    for p in obj.get("prior") if isinstance(obj.get("prior"), list) else []:
        if isinstance(p, dict) and isinstance(p.get("id"), int):
            prior.append({"id": p["id"], "status": p.get("status") if p.get("status") in STATUSES else "not_fixed"})
    return {"findings": [normalize(x) for x in obj["findings"] if isinstance(x, dict)], "prior": prior}


def parse(text):
    """The findings in a reviewer's reply, or None when the reply does not parse (never read as 'no findings')."""
    got = parse_reply(text)
    return None if got is None else got["findings"]


GATES = ("blocker", "major", "minor")


def needs_fix(finding, gate="major"):
    """Does this finding block? The review node's `severity_gate` says from where: `blocker` = only blockers; `major` (the default, and
    the rule before the gate was configurable) = a blocker or a major that carries evidence; `minor` = any finding at all."""
    if gate == "minor":
        return True
    return finding["severity"] == "blocker" or (gate == "major" and finding["severity"] == "major" and bool(finding["evidence"].strip()))


def fix_required(found, gate="major"):
    """Any finding that blocks at `gate` (see needs_fix)."""
    return any(needs_fix(x, gate) for x in found)


def counts(found):
    sev = [x["severity"] for x in found]
    proven = sum(1 for x in found if x["severity"] == "major" and x["evidence"].strip())
    return {"blockers": sev.count("blocker"), "majors_proven": proven, "majors_unproven": sev.count("major") - proven,
            "minors": sev.count("minor")}


def _norm(path):
    p = os.path.normpath(str(path or ""))
    return p[2:] if p.startswith("./") else p


def scope_to(found, files):
    """(findings on a file in `files`, the rest): the rest are deferred to the Task's follow-ups."""
    keep = {_norm(p) for p in files}
    inside = [x for x in found if _norm(x["file"]) in keep]
    return inside, [x for x in found if _norm(x["file"]) not in keep]
