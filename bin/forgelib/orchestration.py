"""The orchestration: the Task pipeline as data, in three levels (global default, project note, Task override). Standard library only.

    load(project, task)      -> the merged document plus each level, problems found while merging, and validation refusals
    merge(levels)            -> (document, problems); a level's `nodes` list replaces the order, its `patch` changes fields
    validate(doc)            -> list of refusal messages (empty = fine); the hard-gate rule is here
    render_table(doc)        -> the Markdown table; render_note / parse_note -> Forge/<project>/Orchestration.md
    digest(doc)              -> sha256 of the canonical JSON

The JSON block in the note is the truth; the table under it is regenerated. Slice 1 only reads and renders; nothing runs from it yet.
"""
import copy, hashlib, json, os, re
from . import common, vault

LEVELS = ("global", "project", "task")
TOP = {"v", "lanes", "lanes_after_limit", "tier_caps", "project_gates", "nodes", "patch", "confirm_remove_hard_gate"}
COMMON = {"id", "kind", "label"}
KINDS = {
    "Doc": {"agent", "when"},
    "Brief": {"when"},
    "Build": {"agent", "max_turns", "skills", "retry_incomplete_turns", "when"},
    "Ralph": {"runs", "loops", "judge_model", "takeover_tier", "when"},
    "Check": {"command", "on_fail", "when"},
    "Review": {"reviewers", "max_reviewers", "severity_gate", "when"},
    "Fix": {"agent", "max_rounds", "max_rounds_spike", "loop_to", "when"},
    "Verify": {"agent", "verify_skills", "on_fail", "on_fail_after_cap", "when"},
    "PR": {"blast_radius", "when"},
    "CI": {"on_fail_after_cap", "when"},
    "Merge": {"method", "when"},
    "Gate": {"gate", "when"},
}
WHEN = ("always", "tier_4", "not_tier_4", "not_spike", "irreversible_in_diff")
FAMILIES = ("openai", "codex", "kimi", "zai", "anthropic", "claude")  # a family or its CLI, as reference/tiers.md names them
SEVERITY = ("blocker", "major", "minor")
METHODS = ("squash", "merge", "rebase")
ON_FAIL = ("fix", "stop", "hard_stop", "continue")
AFTER_CAP = ("hard_stop", "continue")
AGENT = {"tier", "route", "model", "tool_by_tier"}
BLAST = ("opus", "off")
RETRY_TURNS = (80, 400)
FIX_CAP, FIX_CAP_SPIKE = 3, 1
ID = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
HARD = "set confirm_remove_hard_gate to change it"
BLOCK = re.compile(r"```forge-orchestration[ \t]*\n(.*?)\n```", re.S)
HEADING = "## Orchestration override"


# What a node added from the editor's library starts as (its id is chosen by the editor). Every kind in KINDS has one; a test keeps them valid.
STARTER = {
    "Doc": {"agent": {"model": "opus"}},
    "Brief": {},
    "Build": {"agent": {"tier": "task", "route": "auto"}, "max_turns": {"default": 40}, "skills": True},
    "Ralph": {"runs": 3, "loops": 2, "judge_model": "glm-5.3", "takeover_tier": 2, "when": "tier_4"},
    "Check": {"command": "task_check", "on_fail": "fix"},
    "Review": {"reviewers": ["kimi", "zai"], "max_reviewers": 2, "severity_gate": "major"},
    "Fix": {"agent": {"tier": "task", "route": "auto"}, "max_rounds": 3, "loop_to": "check"},
    "Verify": {"agent": {"model": "opus"}, "verify_skills": True, "on_fail": "fix", "on_fail_after_cap": "hard_stop"},
    "PR": {"blast_radius": "opus"},
    "CI": {"on_fail_after_cap": "hard_stop"},
    "Merge": {"method": "squash"},
    "Gate": {"gate": "CHECKPOINT", "when": "always"},
}


def schema():
    """What the editor builds its forms from: every kind and the fields it takes, and every enum validate() checks against."""
    return {"kinds": {k: sorted(v) for k, v in KINDS.items()}, "common": sorted(COMMON), "when": list(WHEN), "on_fail": list(ON_FAIL),
            "after_cap": list(AFTER_CAP), "families": list(FAMILIES), "severity": list(SEVERITY), "methods": list(METHODS), "blast": list(BLAST),
            "retry_turns": list(RETRY_TURNS), "fix_cap": FIX_CAP, "fix_cap_spike": FIX_CAP_SPIKE, "agent": sorted(AGENT), "top": sorted(TOP),
            "starter": copy.deepcopy(STARTER)}


def default_path(forge_dir=None):
    return os.path.join(forge_dir or common.FORGE, "reference", "orchestration.json")


def _pos(v):
    return isinstance(v, int) and not isinstance(v, bool) and v > 0


def _check_node(n, prior, all_ids, problems):
    nid = n.get("id")
    if not isinstance(nid, str) or not ID.match(nid):
        problems.append(f"invalid node id {nid!r} (lowercase letters, digits and _, starting with a letter, at most 32)")
        return
    if nid in prior:
        problems.append(f"duplicate node id '{nid}'")
    kind = n.get("kind")
    if kind not in KINDS:
        problems.append(f"node '{nid}': unknown kind '{kind}'")
        return
    for k in n:
        if k not in COMMON and k not in KINDS[kind]:
            problems.append(f"node '{nid}': unknown field '{k}' for kind {kind}")
    p = lambda msg: problems.append(f"node '{nid}': {msg}")  # noqa: E731
    if n.get("when") is not None and n["when"] not in WHEN:
        p(f"when '{n['when']}' not one of {', '.join(WHEN)}")
    if "agent" in n:
        a = n["agent"]
        if not isinstance(a, dict) or set(a) - AGENT:
            p(f"agent must be an object with only {', '.join(sorted(AGENT))}")
        elif "tool_by_tier" in a and not (isinstance(a["tool_by_tier"], dict) and all(
                k in ("1", "2", "3", "4") and isinstance(v, str) and v for k, v in a["tool_by_tier"].items())):
            p("agent.tool_by_tier must map a tier (1 to 4) to a tool name")
    if "retry_incomplete_turns" in n:
        r = n["retry_incomplete_turns"]
        if not (isinstance(r, int) and not isinstance(r, bool) and RETRY_TURNS[0] <= r <= RETRY_TURNS[1]):
            p(f"retry_incomplete_turns must be an integer from {RETRY_TURNS[0]} to {RETRY_TURNS[1]}")
    if kind == "PR" and n.get("blast_radius") is not None and n["blast_radius"] not in BLAST:
        p(f"blast_radius '{n['blast_radius']}' not one of {', '.join(BLAST)}")
    if "max_turns" in n:
        mt = n["max_turns"]
        if not (_pos(mt) or (isinstance(mt, dict) and mt and all(_pos(v) for v in mt.values()))):
            p("max_turns must be a positive integer or a map of tier to positive integer")
    if kind == "Review":
        for f in n.get("reviewers", []):
            if f not in FAMILIES:
                p(f"reviewers: unknown family '{f}' (one of {', '.join(FAMILIES)})")
        if n.get("severity_gate") is not None and n["severity_gate"] not in SEVERITY:
            p(f"severity_gate '{n['severity_gate']}' not one of {', '.join(SEVERITY)}")
        if "max_reviewers" in n and not _pos(n["max_reviewers"]):
            p("max_reviewers must be a positive integer")
    if kind == "Merge" and n.get("method") is not None and n["method"] not in METHODS:
        p(f"method '{n['method']}' not one of {', '.join(METHODS)}")
    if kind in ("Check", "Verify") and n.get("on_fail") is not None and n["on_fail"] not in ON_FAIL:
        p(f"on_fail '{n['on_fail']}' not one of {', '.join(ON_FAIL)}")
    if kind in ("Verify", "CI") and n.get("on_fail_after_cap") is not None and n["on_fail_after_cap"] not in AFTER_CAP:
        p(f"on_fail_after_cap '{n['on_fail_after_cap']}' not one of {', '.join(AFTER_CAP)}")
    if kind == "Gate" and not (isinstance(n.get("gate"), str) and n["gate"]):
        p("a Gate needs a gate name")
    if kind == "Fix":
        if n.get("loop_to") is not None:
            if "max_rounds" not in n:
                p("loops back (loop_to) but has no max_rounds")
            if n["loop_to"] not in prior:
                p(f"loop_to '{n['loop_to']}' must be an earlier node" if n["loop_to"] in all_ids else f"loop_to '{n['loop_to']}': no such node")
        if "max_rounds" in n:
            if not _pos(n["max_rounds"]):
                p("max_rounds must be a positive integer")
            elif n["max_rounds"] > FIX_CAP:
                p(f"max_rounds {n['max_rounds']} is above the cap of {FIX_CAP} (stages/5-validate.md)")
        if "max_rounds_spike" in n:
            if not _pos(n["max_rounds_spike"]):
                p("max_rounds_spike must be a positive integer")
            elif n["max_rounds_spike"] > FIX_CAP_SPIKE:
                p(f"max_rounds_spike {n['max_rounds_spike']} is above the cap of {FIX_CAP_SPIKE} (stages/5-validate.md)")


def validate(doc):
    """Refusals for a merged document. Empty list = valid. Hard-gate refusals are waived only by `confirm_remove_hard_gate`."""
    if not isinstance(doc, dict):
        return ["orchestration must be a JSON object"]
    out = []
    for k in doc:
        if k not in TOP:
            out.append(f"unknown top-level field '{k}'")
    if doc.get("v") != 1:
        out.append(f"unsupported version {doc.get('v')!r} (this Forge reads version 1)")
    if "lanes" in doc and not (_pos(doc["lanes"]) and doc["lanes"] <= 32):
        out.append("lanes must be an integer from 1 to 32")
    if "lanes_after_limit" in doc and not (_pos(doc["lanes_after_limit"]) and doc["lanes_after_limit"] <= 32):
        out.append("lanes_after_limit must be an integer from 1 to 32")
    caps = doc.get("tier_caps", {})
    if not isinstance(caps, dict):
        out.append("tier_caps must be an object")
    else:
        for k, v in caps.items():
            if k not in ("1", "2", "3", "4"):
                out.append(f"tier_caps: '{k}' is not a tier (1 to 4)")
            elif not (isinstance(v, int) and not isinstance(v, bool) and v >= 0):
                out.append(f"tier_caps: '{k}' must be a non-negative integer")
    nodes = doc.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        out.append("nodes must be a non-empty list")
        return out
    prior, ids = [], []
    all_ids = {n.get("id") for n in nodes if isinstance(n, dict)}
    for n in nodes:
        if not isinstance(n, dict):
            out.append("every node must be an object")
            continue
        _check_node(n, prior, all_ids, out)
        if isinstance(n.get("id"), str):
            prior.append(n["id"])
            ids.append(n)
    kinds = [n.get("kind") for n in ids]
    first_build = next((i for i, k in enumerate(kinds) if k in ("Build", "Ralph")), None)
    for k in ("Brief", "Doc"):  # what a builder reads must exist before the first builder node
        if k in kinds and first_build is not None and kinds.index(k) > first_build:
            out.append(f"the {k} node must come before the Build and Ralph nodes")
    if "Brief" in kinds and "Doc" in kinds and kinds.index("Brief") < kinds.index("Doc"):
        out.append("the Doc node must come before the Brief node")
    if "Merge" in kinds and "Verify" not in kinds[:kinds.index("Merge")]:
        out.append("no Verify node before Merge: nothing may merge unverified (reference/merge-safety.md)")
    for i, node in enumerate(ids):
        if node.get("kind") != "Merge":
            continue
        earlier = ids[:i]
        if not any(n.get("kind") == "Verify" and n.get("when", "always") == "always" for n in earlier):
            out.append("every Merge requires an unconditional Verify before it")
        # A G3 node that exists must come before the Merge. A pipeline with no G3 node at all is the waivable
        # hard-gate removal below (confirm_remove_hard_gate), so it is not refused here.
        has_g3 = any(n.get("kind") == "Gate" and n.get("gate") == "G3" for n in ids)
        if has_g3 and not any(n.get("kind") == "Gate" and n.get("gate") == "G3" and n.get("when", "always") in ("always", "irreversible_in_diff") for n in earlier):
            out.append("every Merge requires G3 before it")
    hard = []
    gates = doc.get("project_gates", ["G1", "G2"])
    for g in ("G1", "G2"):
        if g not in (gates if isinstance(gates, list) else []):
            hard.append(f"hard gate: {g} is missing from project_gates ({HARD})")
    for n in ids:
        if n.get("kind") == "Verify" and n.get("on_fail_after_cap") != "hard_stop":
            hard.append(f"hard gate: Verify must keep on_fail_after_cap hard_stop ({HARD})")
        if n.get("kind") == "CI" and n.get("on_fail_after_cap") != "hard_stop":
            hard.append(f"hard gate: CI must keep on_fail_after_cap hard_stop ({HARD})")
    if "Merge" in kinds:
        g3 = [n for n in ids if n.get("kind") == "Gate" and n.get("gate") == "G3"]
        if not g3:
            hard.append(f"hard gate: the G3 gate node is missing ({HARD})")
        for n in g3:
            if n.get("when") not in ("irreversible_in_diff", "always"):
                hard.append(f"hard gate: G3 weakened to when '{n.get('when')}' ({HARD})")
    if not doc.get("confirm_remove_hard_gate"):
        out.extend(hard)
    return out


def merge(levels):
    """Global -> project -> Task, by node id. `levels` is [global, project or None, task or None]. Returns (document, problems)."""
    base = copy.deepcopy(levels[0])
    problems = []
    for i, lv in enumerate(levels[1:], 1):
        if lv is None:
            continue
        name = LEVELS[i] if i < len(LEVELS) else f"level {i}"
        for k in ("v", "lanes", "lanes_after_limit", "project_gates"):
            if k in lv:
                base[k] = copy.deepcopy(lv[k])
        if isinstance(lv.get("tier_caps"), dict):
            base["tier_caps"] = {**base.get("tier_caps", {}), **lv["tier_caps"]}
        if lv.get("confirm_remove_hard_gate"):
            base["confirm_remove_hard_gate"] = True
        if "nodes" in lv:
            have = {n["id"]: n for n in base.get("nodes", []) if isinstance(n, dict) and "id" in n}
            new = []
            for it in lv["nodes"]:
                if not isinstance(it, dict) or "id" not in it:
                    problems.append(f"level {name}: a node without an id was ignored")
                elif "kind" in it:
                    new.append(copy.deepcopy(it))
                elif it["id"] in have:
                    new.append({**copy.deepcopy(have[it["id"]]), **copy.deepcopy(it)})
                else:
                    problems.append(f"level {name}: node '{it['id']}' has no kind and is not in the level above")
            base["nodes"] = new
        for nid, fields in (lv.get("patch") or {}).items():
            hit = next((n for n in base.get("nodes", []) if n.get("id") == nid), None)
            if hit is None or not isinstance(fields, dict):
                problems.append(f"level {name}: patch targets unknown node '{nid}'")
                continue
            for k, v in fields.items():
                if v is None:
                    hit.pop(k, None)
                else:
                    hit[k] = copy.deepcopy(v)
    return base, problems


def origins(levels):
    """{node id: the highest level that names it} for [global, project or None, task or None]: where the editor's "inherited from" marks come from."""
    out = {}
    for i, lv in enumerate(levels):
        if not isinstance(lv, dict):
            continue
        for n in lv.get("nodes") or []:
            if isinstance(n, dict) and "id" in n:
                out[n["id"]] = LEVELS[i]
        for nid in lv.get("patch") or {}:
            out[nid] = LEVELS[i]
    return out


def canonical(doc):
    return json.dumps(doc, sort_keys=True, separators=(",", ":"))


def digest(doc):
    return hashlib.sha256(canonical(doc).encode()).hexdigest()


def hash_field(doc):
    return "sha256:" + digest(doc)


def _agent_text(n):
    a = n.get("agent") or {}
    bits = []
    if "tier" in a:
        bits.append("Tier from Task" if a["tier"] == "task" else f"Tier {a['tier']}")
    if a.get("model"):
        bits.append(str(a["model"]))
    if a.get("route"):
        bits.append(f"route {a['route']}")
    return ", ".join(bits)


def _agent_cell(n):
    k = n.get("kind")
    if k in ("Build", "Fix", "Verify", "Doc"):
        t = _agent_text(n)
    elif k == "Ralph":
        t = f"{n.get('runs', '?')} runs x {n.get('loops', '?')} loops, judge {n.get('judge_model', '?')}, then Tier {n.get('takeover_tier', '?')}"
    elif k == "Check":
        t = "the Task's check command" if n.get("command") == "task_check" else str(n.get("command", ""))
    elif k == "Review":
        t = f"{', '.join(n.get('reviewers', []))} (up to {n.get('max_reviewers', '?')}; gate {n.get('severity_gate', '?')})"
    elif k == "Merge":
        t = str(n.get("method", ""))
    else:
        t = ""
    if n.get("when") and n["when"] != "always" and k != "Gate":
        t += (" · " if t else "") + "only " + n["when"].replace("_", " ")
    return t


def _gate_cell(n):
    k, bits = n.get("kind"), []
    if k == "Gate":
        bits.append(f"{n.get('gate', '?')} when {str(n.get('when', 'always')).replace('_', ' ')}")
    if n.get("on_fail_after_cap") == "hard_stop":
        bits.append("hard stop at the cap")
    if k == "Fix":
        bits.append(f"max {n.get('max_rounds', '?')} rounds (spike {n.get('max_rounds_spike', 'same')}) back to {n.get('loop_to', '?')}")
    return "; ".join(bits)


def render_table(doc):
    rows = ["| # | Step | Kind | Agent | Gate |", "|---|---|---|---|---|"]
    for i, n in enumerate(doc.get("nodes", []), 1):
        cells = [str(i), n.get("id", "?"), n.get("kind", "?"), _agent_cell(n), _gate_cell(n)]
        rows.append("| " + " | ".join(c.replace("|", "/") for c in cells) + " |")
    return "\n".join(rows) + "\n"


def render_note(project, doc, approved_at="", approved_hash="", merged=None):
    """Forge/<project>/Orchestration.md: frontmatter, the JSON block (the truth), then the table (regenerated)."""
    show = merged if merged is not None else (doc if "nodes" in doc else None)
    table = render_table(show) if show else "(this level only patches the default; the merged pipeline is shown in the UI)\n"
    return (f"---\ntype: orchestration\nproject: {project}\napproved_at: {approved_at}\napproved_hash: {approved_hash}\n---\n"
            f"# Orchestration: {project}\n\nThe JSON block is the truth; the table under it is regenerated on every write.\n\n"
            f"```forge-orchestration\n{json.dumps(doc, indent=1)}\n```\n\n{table}")


def extract_block(text, heading=None):
    """The raw JSON text of the first forge-orchestration block (after `heading`, up to the next `## `), or None."""
    if heading:
        i = text.find(heading)
        if i < 0:
            return None
        text = text[i + len(heading):]
        nxt = re.search(r"^## ", text, re.M)
        text = text[:nxt.start()] if nxt else text
    m = BLOCK.search(text.replace("\r\n", "\n"))
    return m.group(1) if m else None


def parse_note(text):
    """(frontmatter, document or None). A missing or malformed block gives None."""
    fm, body = vault.split_note(text)
    raw = extract_block(body)
    try:
        return fm, (json.loads(raw) if raw is not None else None)
    except ValueError:
        return fm, None


def _read_level(path, heading, what, problems, level, cfg=None):
    try:
        with (vault.open_note(cfg, path, "r", encoding="utf-8", errors="replace") if cfg else open(path, encoding="utf-8", errors="replace")) as f:
            text = f.read()
    except OSError:
        return None, {}
    fm = vault.split_note(text)[0]
    raw = extract_block(text.replace("\r\n", "\n"), heading)
    if raw is None:
        if heading is None:
            problems.append(f"{level}: {what} has no forge-orchestration block")
        return None, fm
    try:
        doc = json.loads(raw)
    except ValueError:
        problems.append(f"{level}: {what} block is not valid JSON; ignored")
        return None, fm
    if not isinstance(doc, dict):
        problems.append(f"{level}: {what} block must be a JSON object; ignored")
        return None, fm
    return doc, fm


def load(project, task=None, cfg=None, forge_dir=None):
    """Merge the three levels for a project (and a Task). Never raises on a bad vault note: the problem is reported and that level is skipped."""
    with open(default_path(forge_dir), encoding="utf-8") as f:
        glob = json.load(f)
    cfg = cfg if cfg is not None else common.load_cfg()
    problems = []
    proj_doc, proj_fm = None, {}
    if vault._safe_name(project):
        proj_doc, proj_fm = _read_level(os.path.join(common.vault_forge(cfg), project, "Orchestration.md"), None, "Orchestration.md", problems, "project", cfg=cfg)
    task_doc = None
    if task and vault._safe_name(project):
        note = vault.find_task_note(cfg, project, task)
        if note:
            task_doc, _ = _read_level(note, HEADING, "the Task note's override", problems, "task", cfg=cfg)
    merged, mp = merge([glob, proj_doc, task_doc])
    approved = {"approved_at": str(proj_fm.get("approved_at", "") or ""), "approved_hash": str(proj_fm.get("approved_hash", "") or "")}
    approved["matches"] = (hash_field(proj_doc) == approved["approved_hash"]) if (approved["approved_hash"] and proj_doc is not None) else None
    return {"merged": merged, "levels": {"global": glob, "project": proj_doc, "task": task_doc}, "problems": problems + mp,
            "validation": validate(merged), "digest": digest(merged), "approved": approved}
