"""Read the Obsidian vault's Forge notes (frontmatter and titles) and write them back with a hash guard. Standard library only.

The reader covers the shapes in reference/vault.md: scalars, numbers, booleans, inline lists (`[C-01, C-02]`, `["a", "b, c"]`),
quoted values (`"[[Story-x]]"`, `"HARD: reason"`), trailing ` # comments` and block lists. Listings carry frontmatter and the first
heading only, never note bodies. Reads are cached by file mtime and size.
"""
import contextlib, hashlib, os, re
from . import common

STATS = {"reads": 0}
_CACHE = {}  # path -> (mtime_ns, size, fm, title)
_LISTING = {}  # (forge root, project) -> (monotonic time, notes)
_FM = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)
_KEY = re.compile(r"^([A-Za-z_][\w.-]*):[ \t]*(.*)$")
_INT = re.compile(r"^-?(0|[1-9]\d*)$")
_FLOAT = re.compile(r"^-?(0|[1-9]\d*)\.\d+$")
_COMMENT = re.compile(r"\s+#.*$")


class GuardConflict(Exception):
    """The note changed (or appeared, or vanished) since it was read."""


def _quoted(s):
    """(value, rest) for a string starting with a quote."""
    q, i, out = s[0], 1, []
    while i < len(s):
        c = s[i]
        if c == "\\" and q == '"' and i + 1 < len(s):
            out.append({"n": "\n", "t": "\t"}.get(s[i + 1], s[i + 1]))
            i += 2
            continue
        if c == q:
            return "".join(out), s[i + 1:]
        out.append(c)
        i += 1
    return "".join(out), ""


def _split_list(inner):
    items, cur, q = [], [], None
    for c in inner:
        if q:
            cur.append(c)
            if c == q:
                q = None
        elif c in "\"'":
            q = c
            cur.append(c)
        elif c == ",":
            items.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    items.append("".join(cur))
    return [i.strip() for i in items if i.strip()]


def parse_value(raw):
    s = raw.strip()
    if s[:1] in ("'", '"'):
        return _quoted(s)[0]
    if s.startswith("[[") and s.endswith("]]"):
        return s
    s = _COMMENT.sub("", s).strip()
    if s.startswith("[") and s.endswith("]"):
        return [parse_value(i) for i in _split_list(s[1:-1])]
    if s in ("true", "false"):
        return s == "true"
    if _INT.match(s):
        return int(s)
    if _FLOAT.match(s):
        return float(s)
    return s


def parse_frontmatter(block):
    fm, lines, i = {}, block.split("\n"), 0
    while i < len(lines):
        m = _KEY.match(lines[i])
        i += 1
        if not m:
            continue
        key, raw = m.group(1), m.group(2)
        if raw.strip() == "" and i < len(lines) and re.match(r"^\s+-\s", lines[i]):
            items = []
            while i < len(lines) and re.match(r"^\s+-\s", lines[i]):
                items.append(parse_value(lines[i].split("-", 1)[1]))
                i += 1
            fm[key] = items
        else:
            fm[key] = parse_value(raw)
    return fm


def split_note(text):
    """(frontmatter dict, body) of note text; no frontmatter, or an unterminated block, gives ({}, text)."""
    text = text.replace("\r\n", "\n")
    m = _FM.match(text)
    if not m:
        return {}, text
    return parse_frontmatter(m.group(1)), text[m.end():]


@contextlib.contextmanager
def open_note(cfg, path, mode="rb", **kwargs):
    """Read a vault file without following a swapped file/directory symlink."""
    root = os.path.abspath(common.vault_forge(cfg))
    target = os.path.abspath(path)
    rel = os.path.relpath(target, root)
    parts = rel.split(os.sep)
    if not common.inside(target, root) or any(x in ("", ".", "..", ".obsidian") for x in parts):
        raise PermissionError("vault read fence")
    if mode not in ("r", "rb"):
        raise ValueError("open_note is read-only")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        leaf = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
        with os.fdopen(leaf, mode, **kwargs) as file:
            yield file
    finally:
        os.close(fd)


def read_text(cfg, path):
    try:
        with open_note(cfg, path, "r", encoding="utf-8", errors="replace") as file:
            return file.read().replace("\r\n", "\n")
    except FileNotFoundError:
        return None


def read_note(path, cfg=None):
    with (open_note(cfg, path, "rb") if cfg else open(path, "rb")) as f:
        STATS["reads"] += 1
        return split_note(f.read().decode("utf-8", "replace"))


def title_of(body):
    m = re.search(r"^#[ \t]+(.+?)[ \t]*$", body, re.M)
    return m.group(1) if m else ""


def link_target(v):
    """`"[[Story-x]]"` or `[[Story-x|alias]]` -> `Story-x`."""
    m = re.match(r"^\s*\[\[([^\]|#]+)", v if isinstance(v, str) else "")
    return m.group(1).strip() if m else ""


def sha256_file(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def _head(path, st, cfg=None):
    hit = _CACHE.get(path)
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2], hit[3]
    fm, body = read_note(path, cfg)
    title = title_of(body)
    _CACHE[path] = (st.st_mtime_ns, st.st_size, fm, title)
    return fm, title


def _safe_name(name):
    return isinstance(name, str) and name and name not in (".", "..") and not name.startswith(".") and "/" not in name and "\\" not in name


def projects(cfg):
    """Project folders under the vault's Forge folder (not `_*` or hidden)."""
    try:
        root = common.vault_forge(cfg)
        return sorted(n for n in os.listdir(root) if not n.startswith(("_", ".")) and os.path.isdir(os.path.join(root, n)) and common.inside(os.path.join(root, n), root))
    except (OSError, KeyError):  # no vault configured, or not there yet: no projects
        return []


def list_notes(cfg, project, max_age=0):
    """Every .md under Forge/<project>/: {rel, path, fm, title, mtime_ns}. Never the body. `max_age` seconds: reuse the last listing
    without touching the disk at all."""
    import time
    root = common.vault_forge(cfg)
    if not _safe_name(project):
        return []
    top = os.path.join(root, project)
    if not os.path.isdir(top) or not common.inside(top, root):
        return []
    key = (root, project)
    hit = _LISTING.get(key)
    if max_age and hit and time.monotonic() - hit[0] < max_age:
        return hit[1]
    out = []
    for dp, dns, fns in os.walk(top):
        dns[:] = sorted(d for d in dns if not d.startswith("."))
        for fn in sorted(fns):
            if not fn.endswith(".md"):
                continue
            p = os.path.join(dp, fn)
            try:
                st = os.stat(p)
                fm, title = _head(p, st, cfg)
            except OSError:
                continue
            out.append({"rel": os.path.relpath(p, top).replace(os.sep, "/"), "path": p, "fm": fm, "title": title, "mtime_ns": st.st_mtime_ns})
    _LISTING[key] = (time.monotonic(), out)
    return out


def find_task_note(cfg, project, task):
    """Path of the Task note `<task>.md` or `<task>-*.md` in the project folder or its tasks/ folder, or None."""
    if not _safe_name(task):
        return None
    for n in list_notes(cfg, project):
        parts = n["rel"].split("/")
        if (len(parts) == 1 or parts[:-1] == ["tasks"]) and (parts[-1] == task + ".md" or parts[-1].startswith(task + "-")):
            return n["path"]
    return None


def lane_fields(fm):
    """The scheduler's Task fields with their defaults (reference/vault.md, "Scheduler fields"): needs_user, escalations, lane_relaunches,
    data_gate, wave, pr_merged. A value of the wrong shape counts as the default."""
    num = lambda v: v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0  # noqa: E731
    return {"needs_user": fm.get("needs_user") is True, "escalations": num(fm.get("escalations")), "lane_relaunches": num(fm.get("lane_relaunches")),
            "data_gate": str(fm.get("data_gate") or ""), "wave": fm.get("wave"), "pr_merged": fm.get("pr_merged")}


def vault_write_guarded(cfg, rel, text, expect_sha):
    """Write a note only if it is still exactly what the caller read: re-read, compare sha256, refuse on mismatch.
    `expect_sha` None means the note must not exist yet. An existing note's CRLF line endings are kept."""
    root = common.vault_forge(cfg)
    path = os.path.join(root, rel)
    if ".obsidian" in rel.split("/") or not common.inside(os.path.dirname(path) or root, root):
        raise PermissionError(f"vault fence: refusing to write {rel}")
    try:
        with open(path, "rb") as f:
            current = f.read()
    except FileNotFoundError:
        current = None
    if current is None and expect_sha is not None:
        raise GuardConflict(f"{rel} is gone since it was read")
    if current is not None and (expect_sha is None or hashlib.sha256(current).hexdigest() != expect_sha):
        raise GuardConflict(f"{rel} changed since it was read")
    if current is not None and b"\r\n" in current and "\r\n" not in text:
        text = text.replace("\n", "\r\n")
    return common.vault_write(cfg, rel, text)
