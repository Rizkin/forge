"""What the UI may change: commands for the scheduler and Task frontmatter fields. Standard library only.

    command(ctx, body)       POST /api/command       -> (status, object): one JSON file in the scheduler's inbox
    fields(ctx, body)        POST /api/task/fields   -> (status, object): six Task keys, through the vault's hash guard
    command_result(ctx, project, id), gates(ctx, project)    the read side of the two

The server (uiserver.py) has already checked Host, Origin and the per-start token. Here: kill and gate answers must carry
`confirmed: true` (only the second click of a confirm dialog sets it), every value is validated, and nothing but names reaches the
activity log. A field edit sends the sha256 of the note as the page read it; if the file changed since (an Obsidian edit) the answer is 409.
"""
import json, os, re

from . import common, events, lanes, orchsave, render, tasknote, uidata, vault

COMMANDS = ("kill", "pause", "resume", "relaunch", "tier", "gate", "stop", "drain")
CONFIRMED = ("kill", "gate")
NO_TASK = ("stop", "drain")
FIELDS = ("status", "tier", "blocked_by", "roles", "skills", "verify_skills")
CAPS = {"skills": 3, "verify_skills": 1}  # per Task, as stages/2-specify.md says; `bin/build` and the verifier inject no more than this
APPROVED = ("roles", "skills", "verify_skills")  # what G2 approved: after it these need the second click (a before and after dialog)
ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
ITEM = re.compile(r'^[^"\\\n\r]{1,200}$')
CMD_ID = re.compile(r"^[0-9a-f-]{8,64}$")
SHA = re.compile(r"^[0-9a-f]{64}$")
GATE_KEYS = ("gate", "task", "node", "summary", "options", "asked_at")


def _bad(msg, code=400):
    return code, {"error": msg}


def _tier(v):
    return isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 4


def command(ctx, body):
    project, cmd, task = body.get("project"), body.get("cmd"), body.get("task")
    args = body.get("args", {})
    if cmd not in COMMANDS:
        return _bad(f"unknown command {cmd!r}")
    if cmd in CONFIRMED and body.get("confirmed") is not True:
        return _bad(f"{cmd} needs confirmed: true (the second click of the confirm dialog)")
    if not isinstance(args, dict):
        return _bad("args must be an object")
    try:
        uidata.need_project(ctx, project)
    except uidata.NotFound as ex:
        return _bad(str(ex), 404)
    if cmd not in NO_TASK:
        if not isinstance(task, str) or not ID.match(task):
            return _bad("task must be a Task id")
        try:
            uidata._find_task(ctx, project, task)
        except uidata.NotFound as ex:
            return _bad(str(ex), 404)
    else:
        task = None
    if cmd == "tier" and not _tier(args.get("tier")):
        return _bad("args.tier must be an integer from 1 to 4")
    if cmd == "gate" and args.get("decision") not in ("approve", "reject"):
        return _bad("args.decision must be approve or reject")
    clean = {k: v for k, v in args.items() if k in ("tier", "decision")}
    cid = lanes.send(project, cmd, task, clean, by="ui", confirmed=body.get("confirmed") is True)
    uidata.activity_append("command", f"{cmd} {task or project}", "queued")
    return 200, {"id": cid, "queued": True}


def command_result(ctx, project, cid):
    uidata.need_project(ctx, project)
    if not cid or not CMD_ID.match(cid):
        return _bad("id= must be a command id")
    base = os.path.join(events._state_root(), "lanes", project, "inbox")
    for name in (os.path.join(base, "done", cid + ".json"), os.path.join(base, cid + ".json")):
        try:
            with open(name) as f:
                rec = json.load(f)
        except (OSError, ValueError):
            continue
        return 200, {"id": cid, "outcome": rec.get("outcome") or "pending"}
    return _bad("no such command", 404)


def _checked(fields_):
    """The clean values to write, or an error message."""
    if not isinstance(fields_, dict) or not fields_:
        return None, "fields must be a non-empty object"
    extra = [k for k in fields_ if k not in FIELDS]
    if extra:
        return None, f"not editable here: {', '.join(sorted(map(str, extra)))} (allowed: {', '.join(FIELDS)})"
    out = {}
    for k, v in fields_.items():
        if k == "status":
            if v not in uidata.STATUSES:
                return None, f"status must be one of {', '.join(uidata.STATUSES)}"
        elif k == "tier":
            if not _tier(v):
                return None, "tier must be an integer from 1 to 4"
        else:
            if not isinstance(v, list) or len(v) > 20 or not all(isinstance(x, str) and ITEM.match(x) for x in v):
                return None, f"{k} must be a list of at most 20 short strings without quotes"
            if k == "blocked_by" and not all(ID.match(x) for x in v):
                return None, "blocked_by must be a list of Task ids"
            if k in CAPS and len(v) > CAPS[k]:
                return None, f"{k} takes at most {CAPS[k]} entr{'y' if CAPS[k] == 1 else 'ies'} per Task"
        out[k] = v
    return out, None


def fields(ctx, body):
    project, task, sha = body.get("project"), body.get("task"), body.get("sha")
    values, err = _checked(body.get("fields"))
    if err:
        return _bad(err)
    if not isinstance(sha, str) or not SHA.match(sha):
        return _bad("sha is required: the note's sha256 as the page read it")
    try:
        uidata.need_project(ctx, project)
        if not isinstance(task, str) or not ID.match(task):
            return _bad("task must be a Task id")
        n = uidata._find_task(ctx, project, task)
    except uidata.NotFound as ex:
        return _bad(str(ex), 404)
    rel = f"{project}/{n['rel']}"
    names = ",".join(sorted(values))
    held = [k for k in APPROVED if k in values and values[k] != (n["fm"].get(k) if isinstance(n["fm"].get(k), list) else [])]
    if held and body.get("confirmed") is not True and orchsave.project_approved(ctx.cfg, project):
        return _bad(f"{', '.join(held)} were approved at G2: changing them needs confirmed: true (the second click of the before-and-after dialog)", 400)
    try:
        with open(n["path"], "rb") as f:
            raw = f.read()
        text = raw.decode("utf-8", "replace").replace("\r\n", "\n")
        new = render.set_frontmatter(text, {k: tasknote.fmt(v) for k, v in values.items()})
        vault.vault_write_guarded(ctx.cfg, rel, new, sha)
    except vault.GuardConflict:
        uidata.activity_append("task.fields", f"{task} {names}", "conflict")
        return 409, {"error": "changed in Obsidian, reload"}
    except (OSError, PermissionError) as ex:
        common.log_error("uiwrite.fields", ex)
        return _bad("the note could not be written", 500)
    vault._LISTING.clear()
    vault._CACHE.clear()
    uidata.activity_append("task.fields", f"{task} {names}", "ok")
    return 200, {"ok": True, "note_sha": vault.sha256_file(n["path"]), "task": uidata._task_row(uidata._find_task(ctx, project, task))}


def gates(ctx, project):
    """The gates the runners are waiting at (the files bin/runner writes), names and summaries only."""
    uidata.need_project(ctx, project)
    d = os.path.join(events._state_root(), "gates", project)
    out = []
    try:
        names = sorted(os.listdir(d))
    except OSError:
        names = []
    for fn in names:
        try:
            with open(os.path.join(d, fn)) as f:
                rec = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict):
            out.append({k: rec.get(k) for k in GATE_KEYS})
    return {"gates": out, "now": ctx.now()}
