"""C8: the fixed brief G1 approves. priorart.check runs it, so the G1 hash, bin/build and the G2 hash cover the brief as well.

    check(sections) -> (refusals, the section's lines)

The Epic's `## Brief` section holds exactly these lines, in any order, each filled in (a value still `<like this>` is the template):
    - Outcome: <one user-visible sentence>
    - User and trigger: <who, and what makes them reach for it>
    - Success measure: <what we would see>
    - Constraints: hosting: <..>; cost: <..>; privacy: <..>; latency: <..>; irreversible: <..>
    - Exclusions: <..>
    - Risks: 1 to 3, as 1. <..>; 2. <..>; 3. <..>
    - Appetite: time: <..>; cost: <..>
    - Review date: <YYYY-MM-DD>
The prior-art decision is the Epic's `## Prior art` section, checked by priorart.check.
"""
import datetime, re

FIELDS = ("outcome", "user and trigger", "success measure", "constraints", "exclusions", "risks", "appetite", "review date")
SUBFIELDS = {"constraints": ("hosting", "cost", "privacy", "latency", "irreversible"), "appetite": ("time", "cost")}
LINE = re.compile(r"^- ([A-Za-z ]+?): *(.*)$")
RISK = re.compile(r"^(\d+)\. *(.+)$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _unfilled(v):
    v = v.strip()
    return not v or (v.startswith("<") and v.endswith(">"))


def _risks(value, refused):
    """The top risks, 1 to 3 of them, numbered 1. ..; 2. ..; 3. ..; 4 or more, a gap or an unnumbered risk refuses."""
    parts = value.split(";")
    ok = 1 <= len(parts) <= 3
    for i, part in enumerate(parts, 1):
        m = RISK.match(part.strip())
        ok = ok and bool(m) and m.group(1) == str(i) and not _unfilled(m.group(2))
    if not ok:
        refused.append(f"brief 'risks': 1 to 3, as 1. ..; 2. ..; 3. .. (got: {value})")


def _subfields(name, value, refused):
    want = SUBFIELDS[name]
    parts = {}
    for p in value.split(";"):
        k, sep, v = p.partition(":")
        k = k.strip().lower()
        if not sep or k not in want or k in parts:
            refused.append(f"brief '{name}': write it as " + "; ".join(f"{w}: .." for w in want) + f" (got: {value})")
            return
        parts[k] = v
    for w in want:
        if w not in parts or _unfilled(parts[w]):
            refused.append(f"brief '{name}': '{w}' is not filled in (write 'none' if there is none)")


def check(sections):
    """sections: the Epic body split by priorart._sections. Returns (refusals, the brief's lines for the G1 hash)."""
    refused = []
    lines = sections.get("brief")
    if lines is None:
        return ["Epic has no '## Brief' section (templates/epic.md): G1 approves the brief"], []
    got = {}
    for line in lines:
        m = LINE.match(line.strip())
        name = m.group(1).strip().lower() if m else None
        if name not in FIELDS:
            refused.append(f"brief: cannot read line (one of: {', '.join(FIELDS)}): {line.strip()}")
            continue
        if name in got:
            refused.append(f"brief: '{name}' is given more than once")
            continue
        got[name] = m.group(2).strip()
    for name in FIELDS:
        value = got.get(name)
        if value is None:
            refused.append(f"brief: no '{name}' line")
        elif _unfilled(value):
            refused.append(f"brief: '{name}' is not filled in")
        elif name in SUBFIELDS:
            _subfields(name, value, refused)
        elif name == "outcome" and re.search(r"[.!?]\s+\S", value):
            refused.append("brief 'outcome': one sentence only")
        elif name == "risks":
            _risks(value, refused)
        elif name == "review date":
            if not review_date(value):
                refused.append(f"brief 'review date': a real date as YYYY-MM-DD (got: {value})")
    return refused, lines


def review_date(value):
    """The date a brief's review-date value names, or None."""
    v = (value or "").strip()
    if not DATE.match(v):
        return None
    try:
        return datetime.date.fromisoformat(v)
    except ValueError:
        return None
