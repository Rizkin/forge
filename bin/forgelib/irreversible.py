"""Goal: flag anything in the diff that is not known to be safe, so the user decides at G3.
This is not a sandbox: it reads the diff and cannot stop any command from running.
Commands built at runtime from variables are flagged when visible in the diff and otherwise are a known limit.
Known gaps: proposals/g3-git-check-backlog.md

The G3 trigger: is anything irreversible in the Task's diff? Decided by code. Standard library only.

    classify(diff, prod_hosts=())  -> {"verdict": "clean" | "clear" | "unclear", "hits": [{"kind", "file"}], "hunks": text}
    check(diff, ask=None, prod_hosts=()) -> ("pass" | "gate", reason)

Only added lines are scanned, and not docs (.md, .rst, .txt, docs/). A clear hit waits for the user. A change the patterns cannot
judge (a generated migration, a --force-with-lease push) goes to `ask(hunks)`: one Opus call with just the matching hunks, redacted.
Its answer must contain `irreversible: false` to pass; `true`, anything else, no answer or no `ask` waits for the user. Never a local model (E9).
"""
import ast, os, re, shlex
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
CANDIDATE = re.compile(r"\bgit\b|\brm\b|[$`]\S*\s+(branch|push)\b", re.I)
SAFE_READS = {"status", "log", "diff", "show", "rev-parse", "ls-files", "fetch"}
UNSAFE_LONG = ("--output", "--no-index", "--upload-pack", "--receive-pack", "--exec", "--prune", "--force", "--ext-diff")
GIT_UNREADABLE = re.compile(r"\bgit\s+(-\S+\s+)*(?!(status|log|diff|show|rev-parse|ls-files|fetch|remote)\b)[a-z]", re.I)
ASSIGN = re.compile(r"\w+=")
WRAPPERS = {"sudo", "command", "exec", "env", "time", "nohup", "xargs", "nice", "!", "if", "then", "else", "elif", "do", "while", "until", "{"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "ash"}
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


def _plain_git(args):
    """True only for a read-only git command the allowlist names, with no global options and no option that writes or runs a program."""
    j = 1 if args[:1] == ["--no-pager"] else 0
    if j >= len(args):
        return False
    sub, rest = args[j], args[j + 1:]
    shorts, longs = _flags(rest)
    if any(_long(o, name, 3) for o in longs for name in UNSAFE_LONG):
        return False
    if sub == "remote":
        return rest in (["-v"], ["--verbose"])
    if sub not in SAFE_READS:
        return False
    if sub == "fetch":
        positional = [a for a in rest if not a.startswith("-")]
        return not (set(shorts) & set("fpuP")) and not any(":" in a or a.startswith("+") for a in positional)
    return True


def _rm_rf(args):
    """True for an rm that is both recursive and forced, however the flags are spelled (-rf, -fr, -r -f, -Rf, --recursive --force)."""
    shorts, longs = _flags(args)
    recursive = "r" in shorts or "R" in shorts or any(_long(o, "--recursive", 3) for o in longs)
    force = "f" in shorts or any(_long(o, "--force", 3) for o in longs)
    return recursive and force


def _statement_kinds(st, depth):
    kinds = set()
    for tok in st:
        if " " in tok and CANDIDATE.search(tok):
            kinds |= _shell_kinds(tok, depth + 1)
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
    wrapped = os.path.basename(st[i]) in WRAPPERS
    for k, tok in enumerate(st):
        name = os.path.basename(tok)
        if name in ("git", "rm") and (wrapped or all(ASSIGN.match(t) or t in WRAPPERS or t.endswith(":") or t.startswith("-") for t in st[:k])):
            if name == "git" and not _plain_git(st[k + 1:]):
                kinds.add("git_not_allowlisted")
            elif name == "rm" and _rm_rf(st[k + 1:]):
                kinds.add("rm_rf")
    return kinds


def _shell_kinds(text, depth=0):
    """Git use that is not plainly read-only, found by tokenizing each logical line the way a shell would. A line that cannot be read with
    confidence (eval, sh -c, a variable or `$(...)` as the command, an alias, an unbalanced quote, nesting deeper than 3) counts as unsafe."""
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
            if GIT_UNREADABLE.search(line):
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
    """Only a closed set of migration calls may bypass the unclear path."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return False
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    return bool(calls) and all(isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
                              and n.func.value.id in ("op", "migrations") and n.func.attr in ADDITIVE for n in calls)


def _delete_without_where(added):
    # The semicolon is a statement boundary; WHERE in a later statement never counts.
    for statement in "\n".join(added).split(";"):
        if DELETE.search(statement) and not WHERE.search(statement):
            return True
    return False


def classify(diff, prod_hosts=()):
    hits, unclear, hunks = [], [], []
    for path, added, hunk in _files(diff or ""):
        if DOCS.search(path):
            continue
        text = "\n".join(added)
        kinds = [k for k, rx in CLEAR if rx.search(text)]
        kinds += sorted(_shell_kinds(text))
        if _delete_without_where(added):
            kinds.append("delete_no_where")
        if any(h and h in text for h in prod_hosts):
            kinds.append("production_host")
        if kinds:
            hits += [{"kind": k, "file": path} for k in kinds]
            continue
        retained = [l[1:] for l in hunk.splitlines() if l.startswith((" ", "+")) and not l.startswith("+++")]
        removed_where = any(l.startswith("-") and not l.startswith("---") and WHERE.search(l) for l in hunk.splitlines())
        if DELETE.search("\n".join(retained)) and (removed_where or _delete_without_where(retained)):
            unclear.append({"kind": "changed_delete", "file": path})
            hunks.append(hunk)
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
