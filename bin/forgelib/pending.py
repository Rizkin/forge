"""A `## Pending change` section: an edit to an approved note that waits for the user's OK. Standard library only.

    build(kind, base, payload, diff, at) -> the section text (heading, a marker comment, the proposed payload in a fence, the diff in a fence)
    find(text)  -> {kind, base, at, payload, diff} or None
    put(text, section) / strip(text)     one section at most; a new proposal replaces the old one
    unified(old, new)                   the diff text

`base` names what the proposal was made against (a hash). Applying checks it still matches, so a note that moved on is never overwritten
by a stale proposal. The heading is exactly `## Pending change`: Roles.md's older `## Pending (notes were busy ...)` list is a different thing.
The section ends at the next `## ` heading outside a fence (a proposed Roles.md carries `## ` lines of its own inside its fence).
"""
import difflib, re

HEADING = "## Pending change"
_MARK = re.compile(r"<!-- forge-pending kind=(\w+) base=(\S+) at=(\S+) -->")
_FENCE = re.compile(r"^(`{3,})(forge-pending-\w+|diff)[ \t]*\n(.*?)\n\1[ \t]*$", re.S | re.M)
_OPEN = re.compile(r"^(`{3,})")


def unified(old, new, a="current", b="proposed"):
    return "\n".join(difflib.unified_diff(old.splitlines(), new.splitlines(), a, b, lineterm=""))


def _fence(text):
    return "`" * max(4, max([len(m) for m in re.findall(r"`+", text)] + [0]) + 1)


def build(kind, base, payload, diff, at):
    f1, f2 = _fence(payload), _fence(diff)
    return (f"{HEADING}\n<!-- forge-pending kind={kind} base={base} at={at} -->\n\n"
            f"{f1}forge-pending-{kind}\n{payload}\n{f1}\n\n{f2}diff\n{diff}\n{f2}\n")


def _extent(text):
    """(start, end) character offsets of the section in `text` (LF line endings), or None."""
    lines = text.split("\n")
    pos, start, fence = 0, None, 0
    for i, line in enumerate(lines):
        if start is None:
            if line.rstrip() == HEADING:
                start = pos
        else:
            m = _OPEN.match(line)
            if fence:
                if m and len(m.group(1)) >= fence and not line.strip("` \t"):
                    fence = 0
            elif m:
                fence = len(m.group(1))
            elif line.startswith("## "):
                return start, pos
        pos += len(line) + 1
    return (start, len(text)) if start is not None else None


def find(text):
    text = text.replace("\r\n", "\n")
    ext = _extent(text)
    if not ext:
        return None
    sec = text[ext[0]:ext[1]]
    mark = _MARK.search(sec)
    if not mark:
        return None
    parts = {tag: body for _, tag, body in _FENCE.findall(sec)}
    payload = next((v for k, v in parts.items() if k.startswith("forge-pending-")), None)
    if payload is None:
        return None
    return {"kind": mark.group(1), "base": mark.group(2), "at": mark.group(3), "payload": payload, "diff": parts.get("diff", "")}


def strip(text):
    text = text.replace("\r\n", "\n")
    ext = _extent(text)
    if not ext:
        return text
    return (text[:ext[0]] + text[ext[1]:]).rstrip("\n") + "\n"


def put(text, section):
    return strip(text).rstrip("\n") + "\n\n" + section
