"""The G3 trigger: is anything irreversible in the Task's diff? Decided by code. Standard library only.

    classify(diff, prod_hosts=())  -> {"verdict": "clean" | "clear" | "unclear", "hits": [{"kind", "file"}], "hunks": text}
    check(diff, ask=None, prod_hosts=()) -> ("pass" | "gate", reason)

Only added lines are scanned, and not docs (.md, .rst, .txt, docs/). A clear hit waits for the user. A change the patterns cannot
judge (a generated migration, a --force-with-lease push) goes to `ask(hunks)`: one Opus call with just the matching hunks, redacted.
Its answer must contain `irreversible: false` to pass; `true`, anything else, no answer or no `ask` waits for the user. Never a local model (E9).
"""
import os, re, shlex
from . import common

DOCS = re.compile(r"(^|/)docs?/|\.(md|rst|txt)$", re.I)
MIGRATION = re.compile(r"(^|/)(migrations?|alembic/versions|db/migrate)/", re.I)
CLEAR = [
    ("drop", re.compile(r"\bDROP\s+(TABLE|DATABASE|SCHEMA|COLUMN|INDEX|VIEW)\b|\bDROP\s+CONSTRAINT\b", re.I)),
    ("truncate", re.compile(r"\bTRUNCATE\b", re.I)),
    ("alter_drop", re.compile(r"\bALTER\s+TABLE\b.*\bDROP\b", re.I)),
    ("rm_rf", re.compile(r"\brm\s+(-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r|--recursive\b)")),
    ("deploy", re.compile(r"\b(npm|pnpm|yarn)\s+publish\b|\btwine\s+upload\b|\bcargo\s+publish\b|\bkubectl\s+(apply|delete)\b|"
                          r"\bterraform\s+(apply|destroy)\b|\bfly\s+deploy\b|\bvercel\b[^\n]*--prod\b|\bgh\s+release\s+create\b|"
                          r"\bhelm\s+(upgrade|install)\b|\bdocker\s+push\b")),
    ("migration_removes", re.compile(r"\b(DeleteModel|RemoveField|drop_column|drop_table|DropColumn|DropTable|dropColumn|dropTable|remove_column)\b")),
]
CANDIDATE = re.compile(r"\bgit\b|[$`]\S*\s+(branch|push)\b", re.I)
GIT_OPS = re.compile(r"\b(branch|push)\b|--delete|--force")
ASSIGN = re.compile(r"\w+=")
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "ash"}
GLOBAL_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--attr-source"}
SEPARATORS = set(";&|()<>")


def _statements(line):
    lex = shlex.shlex(line, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    out, cur = [], []
    for tok in lex:
        if set(tok) <= SEPARATORS:
            out.append(cur)
            cur = []
        elif tok != "$":
            cur.append(tok)
    return [s for s in out + [cur] if s]


def _flags(args):
    shorts, longs = "", []
    for a in args:
        if a == "--":
            break
        if a.startswith("--"):
            longs.append(a.split("=")[0])
        elif a.startswith("-") and len(a) > 1:
            shorts += a[1:]
    return shorts, longs


def _long(opt, name, minlen):
    return len(opt) >= minlen and name.startswith(opt)


def _git_command_kinds(args):
    j, kinds = 0, set()
    while j < len(args) and args[j].startswith("-"):
        opt = args[j]
        j += 1
        if opt in GLOBAL_WITH_VALUE:
            if opt == "-c" and j < len(args) and args[j].lower().startswith("alias."):
                kinds.add("shell_unparsed")
            j += 1
        elif opt.lower().startswith("--config-env=alias."):
            kinds.add("shell_unparsed")
    if j >= len(args):
        return kinds
    sub, rest = args[j], args[j + 1:]
    shorts, longs = _flags(rest)
    if sub.startswith(("$", "`")) or (sub == "config" and any(a.lower().startswith("alias.") for a in rest)):
        kinds.add("shell_unparsed")
    elif sub == "branch":
        delete = "d" in shorts.lower() or any(_long(o, "--delete", 3) for o in longs)
        force = "f" in shorts or "D" in shorts or any(_long(o, "--force", 4) for o in longs)
        if delete and force:
            kinds.add("force_branch_delete")
    elif sub == "push" and ("f" in shorts or any(_long(o, "--force", 4) for o in longs)):
        kinds.add("force_push")
    return kinds


def _statement_kinds(st, depth):
    kinds = set()
    for tok in st:
        if " " in tok and CANDIDATE.search(tok):
            kinds |= _git_kinds(tok, depth + 1)
    i = 0
    while i < len(st) and ASSIGN.match(st[i]):
        i += 1
    if i >= len(st):
        return kinds
    cmd = os.path.basename(st[i])
    if cmd.startswith(("$", "`")) or cmd in ("eval", "alias"):
        kinds.add("shell_unparsed")
    elif cmd in SHELLS and any(a.startswith("-") and not a.startswith("--") and "c" in a for a in st[i + 1:]):
        kinds.add("shell_unparsed")
    for k, tok in enumerate(st):
        if os.path.basename(tok) == "git":
            kinds |= _git_command_kinds(st[k + 1:])
    return kinds


def _git_kinds(text, depth=0):
    """Irreversible git use found by tokenizing each logical line the way a shell would. A line that cannot be read with confidence
    (eval, sh -c, a variable or `$(...)` as the command, an alias, an unbalanced quote, nesting deeper than 3) counts as irreversible."""
    kinds = set()
    for line in text.replace("\\\n", " ").splitlines():
        if not CANDIDATE.search(line):
            continue
        if depth >= 3:
            kinds.add("shell_unparsed")
            continue
        parts = line.split("`")
        if len(parts) % 2 == 0:
            kinds.add("shell_unparsed")
            continue
        spaced = "".join(p + (" ( " if n % 2 == 0 else " ) ") for n, p in enumerate(parts[:-1])) + parts[-1]
        try:
            stmts = _statements(spaced)
        except ValueError:
            if GIT_OPS.search(line):
                kinds.add("shell_unparsed")
            continue
        for st in stmts:
            kinds |= _statement_kinds(st, depth)
    return kinds


DELETE = re.compile(r"\bDELETE\s+FROM\b", re.I)
WHERE = re.compile(r"\bWHERE\b", re.I)
FORCE_LEASE = re.compile(r"--force-with-lease")
ANSWER = re.compile(r"irreversible:\s*(true|false)\b", re.I)
HUNK_CAP = 8000


def _files(diff):
    """[(path, [added lines], hunk text)] per file in a unified diff."""
    out, cur = [], None
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            m = re.match(r"diff --git a/(.*?) b/(.*)$", line)
            cur = [m.group(2) if m else line, [], [line]]
            out.append(cur)
        elif cur is not None:
            cur[2].append(line)
            if line.startswith("+") and not line.startswith("+++"):
                cur[1].append(line[1:])
    return [(p, a, "\n".join(h)) for p, a, h in out]


ADDITIVE = {"AddField", "CreateModel", "AddIndex", "AddConstraint", "add_column", "create_table", "create_index", "add_index"}
OPS = re.compile(r"\b(?:migrations|op)\.(\w+)\(")


def _additive_only(text):
    """A migration whose every operation (migrations.X(...) or op.X(...)) is one that only adds."""
    ops = OPS.findall(text)
    return bool(ops) and all(o in ADDITIVE for o in ops)


def _delete_without_where(added):
    for i, line in enumerate(added):
        if DELETE.search(line) and not WHERE.search(" ".join(added[i:i + 4])):
            return True
    return False


def classify(diff, prod_hosts=()):
    hits, unclear, hunks = [], [], []
    for path, added, hunk in _files(diff or ""):
        if DOCS.search(path) or not added:
            continue
        text = "\n".join(added)
        kinds = [k for k, rx in CLEAR if rx.search(text)]
        kinds += sorted(_git_kinds(text))
        if _delete_without_where(added):
            kinds.append("delete_no_where")
        if any(h and h in text for h in prod_hosts):
            kinds.append("production_host")
        if kinds:
            hits += [{"kind": k, "file": path} for k in kinds]
            continue
        if MIGRATION.search(path) and _additive_only(text):
            continue
        if MIGRATION.search(path) or FORCE_LEASE.search(text):
            unclear.append({"kind": "migration" if MIGRATION.search(path) else "force_with_lease", "file": path})
            hunks.append(hunk)
    if hits:
        return {"verdict": "clear", "hits": hits, "hunks": ""}
    if unclear:
        return {"verdict": "unclear", "hits": unclear, "hunks": common.redact_block("\n\n".join(hunks))[:HUNK_CAP]}
    return {"verdict": "clean", "hits": [], "hunks": ""}


def _where(hits):
    return ", ".join(sorted({f"{h['kind']} in {h['file']}" for h in hits}))[:300]


def check(diff, ask=None, prod_hosts=()):
    """("pass", reason) or ("gate", reason). The reason names kinds and files, never diff content."""
    r = classify(diff, prod_hosts)
    if r["verdict"] == "clean":
        return "pass", "nothing irreversible in the diff"
    if r["verdict"] == "clear":
        return "gate", "irreversible: " + _where(r["hits"])
    if ask is None:
        return "gate", "cannot judge, nobody to ask: " + _where(r["hits"])
    try:
        reply = ask(r["hunks"])
    except Exception as ex:  # an Opus failure never lets an unjudged change through
        common.log_error("irreversible.ask", ex)
        reply = None
    m = ANSWER.search(reply or "")
    if m and m.group(1).lower() == "false":
        return "pass", "judged reversible: " + _where(r["hits"])
    return "gate", ("judged irreversible: " if m else "unparseable answer: ") + _where(r["hits"])
