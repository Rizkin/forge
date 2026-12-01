"""C6: the Story-level acceptance pack and flow check. When a Story's last Task is done, the verifier (never the builder) runs
every approved acceptance example end-to-end on the real surface, across ALL the Story's Tasks, so a flow that spans Tasks cannot
break unseen. It writes the results as a folded pack in the Story note; `check` refuses a pack that is missing, malformed, hides a
failing example, or leans on unit tests/CI as evidence.

    approved_examples(story_text) -> (ordered ids, [refusals])
    check(story_text, today=None, tasks=None) -> {"refused", "examples", "failed", "drift", "visible_lines", "verdict"}
    tasks(cfg, project, story) -> [{"name", "status", "updated", "path"}, ..]
    gate(cfg, project, story, today=None) -> (story name, check + {"complete", "tasks"})
    record(cfg, project, story, data, today=None) -> (story name, check result + {"written", "path"})

The pack is a folded Obsidian callout between two HTML-comment sentinels (invisible in preview), so the Story's visible part stays
at most VISIBLE_CAP lines and re-recording replaces it in place:

    <!-- forge:acceptance (written by bin/acceptance; edits here are overwritten) -->
    <!-- forge:bound examples=<sha256 of the approved examples' text> tasks=<sha256 of each Task's name|status|updated> -->
    > [!check]- Acceptance pack: PASS — 3/3 pass
    > - Verifier: verifier 2026-11-30 · Evidence: real CLI, see the table
    > - Happy path: S-01 -> S-02 · Error path: S-03
    > - Spec drift: none
    > | example | result | evidence |
    > | --- | --- | --- |
    > | S-01 | pass | `forge next` printed the next ticket |
    ...
    <!-- /forge:acceptance -->

Every approved example appears exactly once with pass/fail and plain-words evidence; a failure must be named in a visible
`Failing:` line; the pack names the happy path and 1-2 error paths; and it carries a spec-drift line. Tests and CI stay as they are
but are refused as acceptance evidence. `record` takes the same facts as JSON:

    {"examples": [{"id": "S-01", "result": "pass", "evidence": ".."}],
     "happy": ["S-01", "S-02"], "error": ["S-03"], "drift": "none", "by": "verifier"}

Anything unreadable fails closed: a missing Story, an unreadable Task list, an incomplete Story or a bad pack is refused, never
passed.
"""
import datetime, hashlib, os, re
from . import common, vault

BEGIN = "<!-- forge:acceptance (written by bin/acceptance; edits here are overwritten) -->"
END = "<!-- /forge:acceptance -->"
VISIBLE_CAP = 5
RESULTS = ("pass", "fail")
PLACEHOLDER = re.compile(r"^<.*>$|^(tbd|todo|\?+|-+|none given|n/?a|pass/fail)$", re.I)
EXAMPLE_ID = re.compile(r"^[A-Za-z][\w.-]{0,40}$")
BOUND = re.compile(r"<!--\s*forge:bound examples=([0-9a-f]+) tasks=([0-9a-f]+)\s*-->")
CALLOUT = re.compile(r"^\[!([^\]]+)\][-+]?\s*(.*)$")
# Unit tests and CI are not acceptance evidence (spec C6): the pack must name the real surface.
NOT_EVIDENCE = re.compile(
    r"(?i)\b(unit[- ]?tests?|pytest|unittest|jest|vitest|mocha|jasmine|rspec|phpunit|ctest|"
    r"(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test|go test|cargo test|dotnet test|mvn (?:test|verify)|gradle test|"
    r"test suite|ci[- ]?gate|ci (?:is |was )?green|github actions?|workflow run|checks? passing)\b")
BUILDER = re.compile(r"(?i)\b(?:build(?:er)?|tier\s*[1-4])\b")
VERIFIER = re.compile(r"(?i)\bverifier\b")
FIELD = re.compile(r"(Verifier|Evidence|Happy path|Error path|Failing|Spec drift):\s*(.*?)(?=\s+·\s+(?:Verifier|Evidence|Happy path|Error path|Failing|Spec drift):|$)", re.I)


def _cells(line):
    s = line.strip()
    return [c.strip() for c in s.strip("|").split("|")] if s.startswith("|") and s.endswith("|") else None


def _is_sep(cells):
    return bool(cells) and all(set(c) <= set("-: ") for c in cells)


def _example_block(body):
    """The lines of the Story's acceptance-examples table: a `> [!..]- Acceptance examples` callout, else a
    `## Acceptance examples` section. A `>` prefix is stripped from callout lines."""
    lines = body.split("\n")
    for i, line in enumerate(lines):
        m = CALLOUT.match(line.strip().lstrip("> ").strip()) if line.strip().startswith(">") else None
        if m and m.group(2).strip().lower().startswith("acceptance examples"):
            out = []
            for nxt in lines[i:]:
                s = nxt.strip()
                if not s.startswith(">"):
                    break
                out.append(s[1:].strip())
            return out
    for i, line in enumerate(lines):
        if re.match(r"^## +\s*Acceptance examples\s*$", line.strip(), re.I):
            out = []
            for nxt in lines[i + 1:]:
                if re.match(r"^## +", nxt):
                    break
                out.append(nxt.strip())
            return out
    return []


def _example_cells(story_text):
    """The approved-examples table's data rows as cell lists, header and separator dropped."""
    body = vault.split_note(story_text or "")[1]
    rows = []
    for line in _example_block(body):
        cells = _cells(line)
        if cells is None or _is_sep(cells):
            continue
        if cells and cells[0].strip().lower() in ("id", "example", "examples"):
            continue
        rows.append(cells)
    return rows


def _example_digest(story_text):
    """A stable hash of the approved examples' full text (id and every cell), in order: a pack cannot outlive a wording change."""
    parts = ["\x1f".join(" ".join(c.split()) for c in cells) for cells in _example_cells(story_text)]
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def _tasks_digest(tasks):
    """A stable hash of the Story's Task revisions (name, status, updated): a pack cannot outlive a changed Task set."""
    parts = sorted(f"{t['name']}|{t.get('status', '')}|{t.get('updated', '')}" for t in (tasks or []))
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def approved_examples(story_text):
    """The approved example ids, in order, from the Story's acceptance-examples table; refusals for a missing table or a bad id."""
    rows = _example_cells(story_text)
    refused, ids = [], []
    if not rows:
        refused.append("Story has no approved acceptance examples (a table under 'Acceptance examples')")
    for cells in rows:
        ident = cells[0].strip()
        if not EXAMPLE_ID.match(ident):
            refused.append(f"cannot read acceptance example id: {common.redact(ident, 40) or 'empty'}")
            continue
        if ident in ids:
            refused.append(f"acceptance example {ident} appears more than once")
            continue
        ids.append(ident)
    return ids, refused


def _pack_block(story_text):
    """The text between the pack sentinels, or None when there is no pack."""
    text = story_text or ""
    if BEGIN not in text or END not in text:
        return None
    after = text.split(BEGIN, 1)[1]
    if END not in after:
        return None
    return after.split(END, 1)[0]


def _callout_lines(block):
    return [l.rstrip() for l in block.splitlines() if l.strip().startswith(">")]


def _ids(text):
    if isinstance(text, (list, tuple)):
        return [str(p).strip().strip("`") for p in text if str(p).strip()]
    parts = re.split(r"\s*(?:->|→|,|;)\s*", (text or "").strip().strip("`"))
    return [p.strip().strip("`") for p in parts if p.strip()]


def _parse_pack(story_text):
    """{title, fields, rows, visible_lines}, or None when there is no readable title."""
    block = _pack_block(story_text)
    if block is None:
        return None
    lines = _callout_lines(block)
    if not lines:
        return None
    title = None
    for line in lines:
        m = CALLOUT.match(line[1:].strip())
        if m:
            title = m.group(2).strip()
            break
    if title is None:
        return None
    fields = {}
    rows, visible = [], 0
    for line in lines:
        inner = line[1:].strip()
        cells = _cells(inner)
        if cells is not None:
            if not _is_sep(cells) and cells[0].strip().lower() not in ("example", "id"):
                rows.append(cells)
            continue
        visible += 1
        for m in FIELD.finditer(inner):
            fields[m.group(1).lower()] = m.group(2).strip()
    return {"title": title, "fields": fields, "rows": rows, "visible_lines": visible}


def _title_verdict(title):
    m = re.search(r"\b(PASS|FAIL)\b", title or "", re.I)
    return m.group(1).upper() if m else ""


def _filled(v):
    return isinstance(v, str) and bool(v.strip()) and not PLACEHOLDER.match(v.strip())


def check(story_text, today=None, tasks=None):
    """Validate one Story's acceptance pack against its approved examples. Structural problems are refusals; any failed example
    makes the verdict FAIL (so the caller exits 1) but is not itself a refusal. The pack must carry a `forge:bound` line whose
    digests match the approved examples' text and `tasks` (the Story's Task rows now); a missing or different binding is
    refused, so a pack never outlives the flow it verified (fail closed)."""
    approved, refused = approved_examples(story_text)
    pack = _parse_pack(story_text)
    if pack is None:
        refused.append("no acceptance pack: the verifier records it with `bin/acceptance record`")
        return {"refused": refused, "examples": [], "failed": [], "drift": "", "visible_lines": 0, "verdict": ""}

    bound = BOUND.search(_pack_block(story_text) or "")
    if bound is None:
        refused.append("the pack is not bound to the approved examples and Tasks; re-record it with `bin/acceptance record`")
    else:
        if bound.group(1) != _example_digest(story_text):
            refused.append("the pack is stale: the approved acceptance examples changed since it was recorded; re-record it")
        if bound.group(2) != _tasks_digest(tasks):
            refused.append("the pack is stale: the Story's Tasks changed since it was recorded; re-record it")

    if pack["visible_lines"] > VISIBLE_CAP:
        refused.append(f"the acceptance pack's visible part is {pack['visible_lines']} lines; the cap is {VISIBLE_CAP}")
    f = pack["fields"]

    by = f.get("verifier", "")
    if not _filled(by):
        refused.append("the pack does not name the verifier in a `Verifier:` line")
    elif BUILDER.search(by) or not VERIFIER.search(by):
        refused.append("the pack must be written by the verifier, never the builder (name 'verifier' in the `Verifier:` line)")

    evidence_summary = f.get("evidence", "")
    if not _filled(evidence_summary):
        refused.append("the pack has no plain-words `Evidence:` line")
    elif NOT_EVIDENCE.search(evidence_summary):
        refused.append("acceptance evidence must be the real surface, not unit tests or CI")

    seen, examples = set(), []
    for cells in pack["rows"]:
        if len(cells) < 3:
            refused.append(f"pack row needs example | result | evidence: {' | '.join(cells)}")
            continue
        ident, result, evidence = cells[0].strip(), cells[1].strip().lower(), " ".join(" ".join(cells[2:]).split())
        if not EXAMPLE_ID.match(ident):
            refused.append(f"cannot read pack row example id: {common.redact(ident, 40) or 'empty'}")
            continue
        if ident in seen:
            refused.append(f"pack row {ident} appears more than once")
            continue
        seen.add(ident)
        if result not in RESULTS:
            refused.append(f"pack row {ident}: result must be pass or fail, not {common.redact(result, 20) or 'empty'}")
        if not _filled(evidence):
            refused.append(f"pack row {ident}: evidence is missing or a placeholder")
        elif NOT_EVIDENCE.search(evidence):
            refused.append(f"pack row {ident}: unit tests and CI are not acceptance evidence; name what a person sees on the real surface")
        examples.append({"id": ident, "result": result, "evidence": evidence})
    for ident in approved:
        if ident not in seen:
            refused.append(f"approved example {ident} is not in the pack")
    for ident in seen:
        if ident not in approved:
            refused.append(f"pack row {ident} is not an approved example")

    failed = [e["id"] for e in examples if e["result"] == "fail"]
    verdict = "FAIL" if failed else "PASS"
    titled = _title_verdict(pack["title"])
    if not titled:
        refused.append("the pack title must say PASS or FAIL")
    elif titled != verdict:
        refused.append(f"the pack title says {titled} but its examples say {verdict}")

    if failed:
        line = f.get("failing", "")
        if not _filled(line):
            refused.append("a failed example needs a visible `Failing:` line naming it in plain words")
        else:
            missing = [i for i in failed if i not in line]
            if missing:
                refused.append("the `Failing:` line does not name " + ", ".join(missing))

    drift = f.get("spec drift", "")
    if not _filled(drift):
        refused.append("the pack has no `Spec drift:` line (list behaviour no approved example or spec covers, or 'none')")

    happy = _ids(f.get("happy path", ""))
    if not happy:
        refused.append("the pack names no happy path (`Happy path: S-01 -> S-02`)")
    else:
        bad = [i for i in happy if i not in approved]
        if bad:
            refused.append("happy path names examples that are not approved: " + ", ".join(bad))

    error = _ids(f.get("error path", ""))
    if not 1 <= len(error) <= 2:
        refused.append("the pack needs the happy path plus 1 or 2 error paths (`Error path: S-03`)")
    else:
        bad = [i for i in error if i not in approved]
        if bad:
            refused.append("error path names examples that are not approved: " + ", ".join(bad))
        overlap = [i for i in error if i in happy]
        if overlap:
            refused.append("an error path must be a different example from the happy path: " + ", ".join(overlap))

    return {"refused": refused, "examples": examples, "failed": failed, "drift": drift,
            "visible_lines": pack["visible_lines"], "verdict": verdict}


def tasks(cfg, project, story):
    """The Story's Task notes, by frontmatter `story: "[[Story-<story>]]"`, whatever folder they live in."""
    if not vault._safe_name(project) or not vault._safe_name(f"Story-{story}.md"):
        return []
    want = f"Story-{story}"
    out = []
    for n in vault.list_notes(cfg, project):
        fm = n["fm"]
        if str(fm.get("type") or "").strip().lower() != "task":
            continue
        if vault.link_target(fm.get("story")) != want:
            continue
        out.append({"name": os.path.splitext(os.path.basename(n["path"]))[0],
                    "status": str(fm.get("status") or "").strip().lower(),
                    "updated": str(fm.get("updated") or ""), "path": n["path"]})
    return sorted(out, key=lambda t: t["name"])


def _story_path(cfg, project, story):
    if not vault._safe_name(project) or not vault._safe_name(f"Story-{story}.md"):
        raise ValueError(f"bad project or Story name {project!r}/{story!r}")
    return os.path.join(common.vault_forge(cfg), project, f"Story-{story}.md")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _incomplete(rows):
    """The line saying why the Story-level check cannot run yet, or None when every Task is done."""
    if not rows:
        return "Story has no Tasks: add the Tasks that make up this Story"
    todo = [t for t in rows if t["status"] != "done"]
    if todo:
        done = len(rows) - len(todo)
        first = todo[0]
        return (f"the Story-level check runs when the last Task is done; {first['name']} is "
                f"{first['status'] or 'without a status'} ({done}/{len(rows)} done)")
    return None


def gate(cfg, project, story, today=None):
    """(Story name, result) when the Story's last Task is done; refused otherwise, and on anything unreadable."""
    name = f"Story-{story}"
    try:
        text = _read(_story_path(cfg, project, story))
    except FileNotFoundError:
        return name, {"refused": [f"no {name}.md in Forge/{project}"], "examples": [], "failed": [], "drift": "",
                      "visible_lines": 0, "verdict": "", "complete": False, "tasks": []}
    rows = tasks(cfg, project, story)
    why = _incomplete(rows)
    if why:
        return name, {"refused": [why], "examples": [], "failed": [], "drift": "", "visible_lines": 0,
                      "verdict": "", "complete": False, "tasks": rows}
    r = check(text, today, tasks=rows)
    r["complete"], r["tasks"] = True, rows
    return name, r


def _cell(text, limit=200):
    return common.redact(text, limit).replace("|", "/")


def _validate_data(approved, data):
    """Refusals for the JSON record() takes, plus the rows in approved order."""
    refused, rows, seen = [], [], set()
    items = data.get("examples") if isinstance(data, dict) else None
    if not isinstance(items, list) or not items:
        return ["record needs examples:[{id, result, evidence}, ..]"], []
    by_id = {}
    for item in items:
        if not isinstance(item, dict):
            refused.append("every example must be an object with id, result and evidence")
            continue
        ident = str(item.get("id") or "").strip()
        result = str(item.get("result") or "").strip().lower()
        evidence = " ".join(str(item.get("evidence") or "").split())
        if ident not in approved:
            refused.append(f"example {common.redact(ident, 40) or 'empty'} is not an approved example")
            continue
        if ident in seen:
            refused.append(f"example {ident} appears more than once")
            continue
        seen.add(ident)
        if result not in RESULTS:
            refused.append(f"example {ident}: result must be pass or fail")
        if not _filled(evidence):
            refused.append(f"example {ident}: evidence is missing or a placeholder")
        elif NOT_EVIDENCE.search(evidence):
            refused.append(f"example {ident}: unit tests and CI are not acceptance evidence")
        reason = " ".join(str(item.get("reason") or "").split()) or evidence
        by_id[ident] = {"id": ident, "result": result, "evidence": evidence, "reason": reason}
    for ident in approved:
        if ident not in by_id:
            refused.append(f"approved example {ident} is missing from the pack")
        else:
            rows.append(by_id[ident])
    return refused, rows


def render(rows, happy, error, drift, by, day, examples_digest="", tasks_digest=""):
    """The canonical folded pack, with at most VISIBLE_CAP visible (non-table) lines. The digests, when given, are written as an
    invisible `forge:bound` comment line (not a `>` line, so the visible cap is untouched)."""
    failed = [r for r in rows if r["result"] == "fail"]
    passed = len(rows) - len(failed)
    title = f"Acceptance pack: {'FAIL' if failed else 'PASS'} — {passed}/{len(rows)} pass" + \
            (f"; {', '.join(r['id'] for r in failed)} fails" if failed else "")
    lines = []
    if examples_digest:
        lines.append(f"<!-- forge:bound examples={examples_digest} tasks={tasks_digest} -->")
    lines += [f"> [!check]- {title}",
              f"> - Verifier: {by} {day.isoformat()} · Evidence: the real surface, see the table",
              f"> - Happy path: {' -> '.join(happy)} · Error path: {', '.join(error)}"]
    if failed:
        lines.append("> - Failing: " + "; ".join(f"{r['id']} — {_cell(r['reason'], 120)}" for r in failed))
    lines.append(f"> - Spec drift: {_cell(drift, 200)}")
    lines += ["> | example | result | evidence |", "> | --- | --- | --- |"]
    lines += [f"> | {r['id']} | {r['result']} | {_cell(r['evidence'], 200)} |" for r in rows]
    return BEGIN + "\n" + "\n".join(lines) + "\n" + END + "\n"


def _replace(text, block):
    if BEGIN in text and END in text:
        return re.sub(re.escape(BEGIN) + r".*?" + re.escape(END), lambda _: block.rstrip("\n"), text, count=1, flags=re.S)
    return text.rstrip("\n") + "\n\n" + block


def record(cfg, project, story, data, today=None):
    """Write the verifier's pack into the Story note, hash-guarded, and return check's result on what was written. Refuses (and
    writes nothing) when the Story is incomplete, an example is not approved, evidence is a placeholder or a test, or the paths
    and drift are missing. The write hashes the bytes this function read, so a Story that changed or vanished in between raises
    GuardConflict and the concurrent edit is never overwritten."""
    day = today or datetime.date.today()
    name = f"Story-{story}"
    path = _story_path(cfg, project, story)
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return name, {"refused": [f"no {name}.md in Forge/{project}"], "examples": [], "failed": [], "drift": "",
                      "visible_lines": 0, "verdict": "", "written": False, "path": None}
    sha = hashlib.sha256(raw).hexdigest()
    text = raw.decode("utf-8").replace("\r\n", "\n")
    rows_status = tasks(cfg, project, story)
    why = _incomplete(rows_status)
    if why:
        return name, {"refused": [why], "examples": [], "failed": [], "drift": "", "visible_lines": 0,
                      "verdict": "", "written": False, "path": None}
    approved, refused = approved_examples(text)
    if not isinstance(data, dict):
        data = {}
    more, rows = _validate_data(approved, data)
    refused += more
    by = " ".join(str(data.get("by") or "verifier").split())
    if BUILDER.search(by) or not VERIFIER.search(by):
        refused.append("the pack must be written by the verifier, never the builder; set by to 'verifier'")
    happy, error = _ids(data.get("happy")), _ids(data.get("error"))
    drift = " ".join(str(data.get("drift") or "").split())
    if not _filled(drift):
        refused.append("record needs a drift line: behaviour no approved example or spec covers, or 'none'")
    if not happy:
        refused.append("record needs happy:[example ids]")
    if not 1 <= len(error) <= 2:
        refused.append("record needs error:[1 or 2 example ids]")
    if refused:
        return name, {"refused": refused, "examples": [], "failed": [], "drift": drift, "visible_lines": 0,
                      "verdict": "", "written": False, "path": None}
    block = render(rows, happy, error, drift, by, day, _example_digest(text), _tasks_digest(rows_status))
    new = _replace(text, block)
    r = check(new, today, tasks=rows_status)
    if r["refused"]:
        return name, dict(r, written=False, path=None)
    rel = path[len(common.vault_forge(cfg)):].lstrip("/\\").replace("\\", "/")
    vault.vault_write_guarded(cfg, rel, new, sha)
    return name, dict(r, written=True, path=rel)
