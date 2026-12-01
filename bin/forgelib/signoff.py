"""C9: delivery sign-off, hard gate G4. A user-visible release (Stage 6, G3) needs the user's sign-off on the acceptance packs first.

    check(note_text, today=None) -> {"refused": [..], "receipt": [..], "waived": [..]}
    gate(cfg, project, epic, story=None) -> (note name, that result); a missing or unreadable note is refused

Sign-off is per Epic unless the Epic says `signoff: story`; then each Story is signed off on its own and released with its own G3.
The signed note records `accepted_by` (who), `accepted_on` (YYYY-MM-DD, not in the future), `waived` (example ids the user let go,
or an empty list), and a `## Sign-off` section of 1 to 3 lines: the receipt. Anything missing, filled with a placeholder, or
unreadable is refused.
"""
import datetime, os, re
from . import common, priorart, vault

RECEIPT_CAP = 3
SCOPES = ("epic", "story")
PLACEHOLDER = re.compile(r"^<.*>$|^(tbd|todo|\?+|-+)$", re.I)
EXAMPLE_ID = re.compile(r"^[A-Za-z][\w.-]{0,40}$")


def _filled(v):
    return isinstance(v, str) and v.strip() and not PLACEHOLDER.match(v.strip())


def check(note_text, today=None):
    today = today or datetime.date.today()
    fm, body = vault.split_note(note_text or "")
    refused = []
    if not _filled(fm.get("accepted_by")):
        refused.append("accepted_by is missing: who signed off")
    on = fm.get("accepted_on")
    try:
        day = datetime.date.fromisoformat(str(on).strip())
        if day > today:
            refused.append(f"accepted_on {day} is in the future")
    except ValueError:
        refused.append("accepted_on is missing or not YYYY-MM-DD")
    waived = fm.get("waived")
    if not isinstance(waived, list):
        refused.append("waived is missing: list the example ids the user waived, or write waived: []")
        waived = []
    else:
        bad = [str(w) for w in waived if not isinstance(w, str) or not EXAMPLE_ID.match(w.strip())]
        if bad:
            refused.append("waived has entries that are not example ids: " + ", ".join(common.redact(b, 40) for b in bad))
    receipt = priorart._sections(body).get("sign-off")
    if not receipt:
        refused.append("no `## Sign-off` receipt (1 to 3 lines)")
    elif len(receipt) > RECEIPT_CAP:
        refused.append(f"the `## Sign-off` receipt has {len(receipt)} lines; the cap is {RECEIPT_CAP}")
    elif any(PLACEHOLDER.match(l.strip().lstrip("-* ").strip()) for l in receipt):
        refused.append("the `## Sign-off` receipt still has a placeholder")
    return {"refused": refused, "receipt": [l.strip() for l in receipt or []], "waived": [str(w).strip() for w in waived]}


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def gate(cfg, project, epic, story=None):
    root = os.path.join(common.vault_forge(cfg), project)
    try:
        epic_text = _read(os.path.join(root, f"Epic-{epic}.md"))
    except FileNotFoundError:
        return f"Epic-{epic}", {"refused": [f"no Epic-{epic}.md in Forge/{project}"], "receipt": [], "waived": []}
    scope = str(vault.split_note(epic_text)[0].get("signoff") or "epic").strip().lower()
    if scope not in SCOPES:
        return f"Epic-{epic}", {"refused": [f"signoff: {common.redact(scope, 20)} is not epic or story"], "receipt": [], "waived": []}
    if scope == "epic":
        if story:
            return f"Epic-{epic}", {"refused": ["this Epic signs off as a whole (signoff: epic); run without --story"], "receipt": [], "waived": []}
        return f"Epic-{epic}", check(epic_text)
    if not story:
        return f"Epic-{epic}", {"refused": ["this Epic signs off per Story (signoff: story); pass --story"], "receipt": [], "waived": []}
    name = f"Story-{story}"
    try:
        text = _read(os.path.join(root, name + ".md"))
    except FileNotFoundError:
        return name, {"refused": [f"no {name}.md in Forge/{project}"], "receipt": [], "waived": []}
    if vault.link_target(vault.split_note(text)[0].get("epic")) != f"Epic-{epic}":
        return name, {"refused": [f"{name} does not belong to Epic-{epic}"], "receipt": [], "waived": []}
    return name, check(text)
