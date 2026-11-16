"""The G3 trigger: is anything irreversible in the Task's diff? Decided by code. Standard library only.

    classify(diff, prod_hosts=())  -> {"verdict": "clean" | "clear" | "unclear", "hits": [{"kind", "file"}], "hunks": text}
    check(diff, ask=None, prod_hosts=()) -> ("pass" | "gate", reason)

Only added lines are scanned, and not docs (.md, .rst, .txt, docs/). A clear hit waits for the user. A change the patterns cannot
judge (a generated migration, a --force-with-lease push) goes to `ask(hunks)`: one Opus call with just the matching hunks, redacted.
Its answer must contain `irreversible: false` to pass; `true`, anything else, no answer or no `ask` waits for the user. Never a local model (E9).
"""
import ast, re, shlex
from . import common

DOCS = re.compile(r"(^|/)docs?/|\.(md|rst|txt)$", re.I)
MIGRATION = re.compile(r"(^|/)(migrations?|alembic/versions|db/migrate)/", re.I)
CLEAR = [
    ("drop", re.compile(r"\bDROP\s+(TABLE|DATABASE|SCHEMA|COLUMN|INDEX|VIEW)\b|\bDROP\s+CONSTRAINT\b", re.I)),
    ("truncate", re.compile(r"\bTRUNCATE\b", re.I)),
    ("alter_drop", re.compile(r"\bALTER\s+TABLE\b.*\bDROP\b", re.I)),
    ("rm_rf", re.compile(r"\brm\s+(-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r|--recursive\b)")),
    ("force_push", re.compile(r"\bgit\s+push\b[^\n]*(--force(?!-with-lease)\b|\s-f\b)")),
    ("deploy", re.compile(r"\b(npm|pnpm|yarn)\s+publish\b|\btwine\s+upload\b|\bcargo\s+publish\b|\bkubectl\s+(apply|delete)\b|"
                          r"\bterraform\s+(apply|destroy)\b|\bfly\s+deploy\b|\bvercel\b[^\n]*--prod\b|\bgh\s+release\s+create\b|"
                          r"\bhelm\s+(upgrade|install)\b|\bdocker\s+push\b")),
    ("migration_removes", re.compile(r"\b(DeleteModel|RemoveField|drop_column|drop_table|DropColumn|DropTable|dropColumn|dropTable|remove_column)\b")),
]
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


def _shell_kinds(text):
    kinds = set()
    for line in text.splitlines():
        try:
            tokens = shlex.split(line, comments=True)
        except ValueError:
            continue  # regex and migration-unclear checks still run
        for i, token in enumerate(tokens):
            if token == "rm":
                opts = tokens[i + 1:]
                recursive = "--recursive" in opts or any(x.startswith("-") and not x.startswith("--") and "r" in x[1:] for x in opts)
                force = "--force" in opts or any(x.startswith("-") and not x.startswith("--") and "f" in x[1:] for x in opts)
                if recursive and force:
                    kinds.add("rm_rf")
            if token == "git" and "push" in tokens[i + 1:]:
                opts = tokens[tokens.index("push", i + 1) + 1:]
                if "--force" in opts or "-f" in opts:
                    kinds.add("force_push")
    return sorted(kinds)


def classify(diff, prod_hosts=()):
    hits, unclear, hunks = [], [], []
    for path, added, hunk in _files(diff or ""):
        if DOCS.search(path):
            continue
        text = "\n".join(added)
        kinds = [k for k, rx in CLEAR if rx.search(text)]
        kinds += _shell_kinds(text)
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
