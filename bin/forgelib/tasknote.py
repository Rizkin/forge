"""Task-note writes by code (the runner and the scheduler): frontmatter fields and appended sections, always through the hash guard.

    update(cfg, project, task, fields=None, section=None, lines=None) -> True if written, False if there is no note
    NoteConflict is raised when the note changed under us twice in a row (an Obsidian edit): the caller stops, the user's edit wins.

The body is never rewritten: only listed frontmatter keys change, and lines not yet present are appended under a heading.
"""
import hashlib, json, re
from . import common, render, vault

SAFE = re.compile(r"^[A-Za-z0-9_./-]+$")


class NoteConflict(Exception):
    """The note kept changing between our read and our write."""


def fmt(v):
    """A frontmatter value as the vault reader parses it back: bare when plain, double-quoted otherwise, always one line."""
    if v is True or v is False:
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, (list, tuple)):  # an inline list, items double-quoted: ["C-01", "C-02"]
        return "[" + ", ".join(json.dumps(" ".join(str(x).split())[:200]) for x in v) + "]"
    s = " ".join(str(v).split())[:300]
    return s if SAFE.match(s) else '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def add_lines(text, heading, lines):
    """Append `lines` under `heading` (created at the end if missing), skipping any line already in the note. Idempotent."""
    new = [l for l in lines if l.strip() and l not in text]
    if not new:
        return text
    if re.search(rf"^{re.escape(heading)}[ \t]*$", text, re.M):
        m = re.search(rf"^{re.escape(heading)}[ \t]*\n", text, re.M)
        nxt = re.search(r"^## ", text[m.end():], re.M)
        at = m.end() + nxt.start() if nxt else len(text)
        head, tail = text[:at].rstrip("\n"), text[at:]
        return head + "\n" + "\n".join(new) + "\n" + (("\n" + tail) if tail else "")
    return text.rstrip("\n") + f"\n\n{heading}\n" + "\n".join(new) + "\n"


def _apply(text, fields, section, lines):
    if fields:
        text = render.set_frontmatter(text, {k: fmt(v) for k, v in fields.items()})
    if section and lines:
        text = add_lines(text, section, lines)
    return text


def update(cfg, project, task, fields=None, section=None, lines=None):
    path = vault.find_task_note(cfg, project, task)
    if not path:
        return False
    rel = path[len(common.vault_forge(cfg)):].lstrip("/\\").replace("\\", "/")
    for attempt in (1, 2):
        with open(path, "rb") as f:
            raw = f.read()
        sha = hashlib.sha256(raw).hexdigest()
        text = raw.decode("utf-8", "replace").replace("\r\n", "\n")
        new = _apply(text, fields, section, lines)
        if new == text:
            return True
        try:
            vault.vault_write_guarded(cfg, rel, new, sha)
            return True
        except vault.GuardConflict:
            if attempt == 2:
                raise NoteConflict(rel)
    return False
