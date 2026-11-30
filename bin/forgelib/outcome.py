"""C10: the outcome review. On or after the brief's review date the board (templates/board.md) and `bin/outcome due` show
'outcome review due' until the recorded review is one `bin/outcome check` accepts; a partial or misspelled record keeps the
reminder up. A project turns reviews off with `[projects.<name>].outcome_review = false` in config.toml, and those Epics record
`outcome_review: false` as well, because board notes are queries and cannot read config.toml.

    due_date(epic_text, today=None) -> the date the Epic's outcome review is due by, or None
    check(note_text, today=None) -> {"refused": [..], "verdict": .., "reviewed_on": .., "findings": [..]}
    check_note(cfg, project, epic) -> (note name, that result); a bad name or a missing note is refused, never passed
    scan(cfg, project, epic=None, today=None) -> {"due": [..], "refused": [..], "off": bool}

The record lives in the Epic's frontmatter (stages/6-release.md): `outcome: achieved | adjust | stop`, `reviewed_on: YYYY-MM-DD`
(not in the future) and `outcome_findings: ["<class>: <one line>", ..]` where <class> is defect, scope gap, design gap or wrong
assumption — the classes the next Shape feeds on (stages/1-shape.md). `[]` is a complete record for achieved; adjust and stop
need at least one finding, because they exist to change the next Shape. `bin/outcome check` refuses anything unreadable or unfilled.
The board's query in templates/board.md mirrors check() for the due line; tests/test_outcome.py runs both over the same notes
and asserts they agree, so the two cannot drift apart.
"""
import datetime, os, re
from . import brief, common, priorart, signoff, vault

VERDICTS = ("achieved", "adjust", "stop")
CLASSES = ("defect", "scope gap", "design gap", "wrong assumption")
FINDING = re.compile(r"^(" + "|".join(CLASSES) + r")\s*:\s*(\S.*)$", re.I)
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DUE_LINE = "outcome review due: Epic-{slug} (review date {date})"


def due_date(epic_text, today=None):
    """The date an Epic's outcome review is due by, or None. Not due: the Epic opted out (`outcome_review: false`), the record
    is one check accepts (so a partial or misspelled record stays due), there is no brief, or the review date does not read
    or is still in the future."""
    today = today or datetime.date.today()
    fm, body = vault.split_note(epic_text or "")
    if fm.get("outcome_review") is False or not check(epic_text, today)["refused"]:
        return None
    for line in priorart._sections(body).get("brief") or []:
        m = brief.LINE.match(line.strip())
        if m and m.group(1).strip().lower() == "review date":
            d = brief.review_date(m.group(2))
            return d if d and d <= today else None
    return None


def check(note_text, today=None):
    """The outcome review recorded in one Epic's frontmatter. Nothing unreadable counts as recorded."""
    today = today or datetime.date.today()
    fm, _ = vault.split_note(note_text or "")
    refused = []
    verdict = str(fm.get("outcome") or "").strip().lower()
    if verdict not in VERDICTS:
        refused.append(f"outcome: record achieved, adjust or stop (got: {common.redact(fm.get('outcome'), 40) or 'nothing'})")
    reviewed = str(fm.get("reviewed_on") or "").strip()
    day = None
    if DATE.match(reviewed):
        try:
            day = datetime.date.fromisoformat(reviewed)
        except ValueError:
            day = None
    if day is None:
        refused.append("reviewed_on is missing or not YYYY-MM-DD")
    elif day > today:
        refused.append(f"reviewed_on {reviewed} is in the future")
    raw = fm.get("outcome_findings")
    if not isinstance(raw, list):
        refused.append("outcome_findings is missing: one '<class>: <one line>' per finding (defect, scope gap, design gap, wrong assumption), or []")
        raw = []
    findings = []
    for f in raw:
        m = FINDING.match(str(f).strip())
        if not m or signoff.PLACEHOLDER.match(m.group(2).strip()):
            refused.append("cannot read finding, write '<class>: <one line>' (class one of: " + ", ".join(CLASSES) + "): " + common.redact(f, 60))
        else:
            findings.append(f"{m.group(1).lower()}: {m.group(2).strip()}")
    if verdict in ("adjust", "stop") and not findings:
        refused.append(f"outcome '{verdict}' needs at least one finding; it exists to change the next Shape")
    return {"refused": refused, "verdict": verdict, "reviewed_on": reviewed, "findings": findings}


def _epic_path(cfg, project, epic):
    if not vault._safe_name(project) or not vault._safe_name(f"Epic-{epic}.md"):
        raise ValueError(f"bad project or Epic name {project!r}/{epic!r}")
    return os.path.join(common.vault_forge(cfg), project, f"Epic-{epic}.md")


def check_note(cfg, project, epic):
    """(note name, check's result) for the project's Epic-<epic>.md; a missing note is refused, never passed."""
    name = f"Epic-{epic}"
    try:
        with open(_epic_path(cfg, project, epic), encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return name, {"refused": [f"no Epic-{epic}.md in Forge/{project}"], "verdict": "", "reviewed_on": "", "findings": []}
    return name, check(text)


def scan(cfg, project, epic=None, today=None):
    """Every Epic of the project whose outcome review is due, and why it could not tell. `off`: the project turned outcome
    reviews off in config.toml, so nothing is due and nothing is refused."""
    today = today or datetime.date.today()
    out = {"due": [], "refused": [], "off": False}
    if not vault._safe_name(project):
        out["refused"].append(f"bad project name {project!r}")
        return out
    projects = cfg.get("projects") or {}
    pcfg = projects.get(project, {}) if isinstance(projects, dict) else None
    if not isinstance(pcfg, dict):
        out["refused"].append("cannot read the [projects] table in config.toml")
        return out
    setting = pcfg.get("outcome_review", True)
    if setting is False:
        out["off"] = True
        return out
    if setting is not True:
        out["refused"].append(f"[projects.{project}] outcome_review must be on (true) or off (false) in config.toml")
        return out
    if epic is not None and not vault._safe_name(f"Epic-{epic}.md"):
        out["refused"].append(f"bad Epic name {epic!r}")
        return out
    root = os.path.join(common.vault_forge(cfg), project)
    try:
        names = sorted(n for n in os.listdir(root) if n.startswith("Epic-") and n.endswith(".md"))
    except OSError as e:
        out["refused"].append(f"cannot read Forge/{project}: {type(e).__name__}")
        return out
    if epic is not None:
        names = [n for n in names if n == f"Epic-{epic}.md"]
        if not names:
            out["refused"].append(f"no Epic-{epic}.md in Forge/{project}")
    for n in names:
        try:
            with open(os.path.join(root, n), encoding="utf-8") as f:
                text = f.read()
        except OSError:
            out["refused"].append(f"cannot read {n}")
            continue
        d = due_date(text, today)
        if d:
            out["due"].append(DUE_LINE.format(slug=n[len("Epic-"):-len(".md")], date=d.isoformat()))
    return out
