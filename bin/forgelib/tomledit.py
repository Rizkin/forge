"""Minimal, comment-preserving edits to config.toml (tomllib can only read)."""
import json, re

HEADER = re.compile(r"^\s*\[\[?([^\]]+)\]\]?\s*(#.*)?$")


def fmt(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(round(v, 6)) if isinstance(v, float) else str(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(fmt(x) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False)


def _norm(name):
    return re.sub(r"\s+", "", name)


def _span(lines, table):
    """(header index, end index) of [table], or None."""
    start = None
    for i, l in enumerate(lines):
        m = HEADER.match(l)
        if not m:
            continue
        if start is not None:
            return start, i
        if _norm(m.group(1)) == _norm(table):
            start = i
    return (start, len(lines)) if start is not None else None


def set_table(text, table, values, comment=None):
    """Replace (or append) the whole [table] with `values`."""
    lines = text.splitlines()
    body = [f"[{table}]" + (f"  # {comment}" if comment else "")] + [f"{_key(k)} = {fmt(v)}" for k, v in values.items()]
    sp = _span(lines, table)
    if sp:
        s, e = sp
        while e > s + 1 and not lines[e - 1].strip():
            e -= 1
        lines[s:e] = body
    else:
        if lines and lines[-1].strip():
            lines.append("")
        lines += body
    return "\n".join(lines) + "\n"


def set_key(text, table, key, value):
    lines = text.splitlines()
    sp = _span(lines, table)
    if not sp:
        return set_table(text, table, {key: value})
    s, e = sp
    pat = re.compile(rf"^\s*{re.escape(_key(key))}\s*=")
    for i in range(s + 1, e):
        if pat.match(lines[i]):
            lines[i] = f"{_key(key)} = {fmt(value)}"
            return "\n".join(lines) + "\n"
    ins = e
    while ins > s + 1 and not lines[ins - 1].strip():
        ins -= 1
    lines.insert(ins, f"{_key(key)} = {fmt(value)}")
    return "\n".join(lines) + "\n"


def replace_block(text, begin, end, content):
    """Replace text between marker lines (inclusive), or append the block."""
    block = f"{begin}\n{content.rstrip()}\n{end}\n"
    pat = re.compile(re.escape(begin) + r".*?" + re.escape(end) + r"\n?", re.S)
    if pat.search(text):
        return pat.sub(lambda _: block, text, count=1)
    return text.rstrip("\n") + "\n\n" + block


def _key(k):
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else json.dumps(k)
