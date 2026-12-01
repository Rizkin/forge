"""The editors' POST endpoints (slice 3a). Standard library only.

    orchestration(ctx, body)    POST /api/orchestration           validate and save one level; global becomes a proposal
    orch_decide(ctx, body)      POST /api/orchestration/decide    apply (confirmed) or discard a pending change, or discard a proposal
    roles(ctx, body)            POST /api/roles                   one role block of Roles.md
    roles_decide(ctx, body)     POST /api/roles/decide            apply (confirmed) or discard the pending Roles.md change
    prompt(ctx, body)           POST /api/prompt                  the project copy of a node's instruction text

The server (uiserver.py) has already checked Host, Origin, the per-start token, the content type and the size. Here: the vault's hash guard
(409 when the note changed since the page read it), then the rules in orchsave.py, rolesedit.py and prompts.py. Every call leaves one
content-free line in the activity log (action, project and level or node, outcome); the text of a prompt, role or diff never does.
"""
import re

from . import common, orchestration as orch, orchsave, prompts, rolesedit, uidata, vault

SHA = re.compile(r"^[0-9a-f]{64}$")


def _run(what, target, fn, quiet=False):
    """Call fn() -> (status, obj); map the vault's refusals; log one line (none for a dry run: the editor's live check writes nothing)."""
    try:
        code, obj = fn()
        if quiet:
            return code, obj
    except vault.GuardConflict:
        uidata.activity_append(what, target, "conflict")
        return 409, {"error": "changed in Obsidian, reload"}
    except PermissionError as ex:
        common.log_error(f"uiedit.{what}", ex)
        uidata.activity_append(what, target, "refused: fence")
        return 403, {"error": "the vault fence refused this write"}
    except OSError as ex:
        common.log_error(f"uiedit.{what}", ex)
        uidata.activity_append(what, target, "error")
        return 500, {"error": "the note could not be written"}
    outcome = ("pending" if obj.get("pending") else "applied" if obj.get("applied") else "discarded" if obj.get("discarded") else
               "proposal" if obj.get("proposal") else "unchanged" if obj.get("unchanged") else "ok") if code == 200 else f"refused: {code}"
    uidata.activity_append(what, target, outcome)
    return code, obj


def _project(ctx, body):
    try:
        uidata.need_project(ctx, body.get("project"))
    except uidata.NotFound as ex:
        return {"error": str(ex)}
    return None


def orchestration(ctx, body):
    bad = _project(ctx, body)
    if bad:
        return 404, bad
    level, task = body.get("level"), body.get("task")
    if level == "task":
        try:
            uidata._find_task(ctx, body["project"], task)
        except (uidata.NotFound, TypeError):
            return 404, {"error": f"no such task: {task!r}"}
    target = f"{body['project']} {level}" + (f" {task}" if level == "task" else "")
    dry = body.get("dry_run") is True
    if level == "global":
        return _run("orchestration.propose", target, lambda: orchsave.propose(ctx.cfg, body), dry)
    return _run("orchestration.save", target, lambda: orchsave.save(ctx.cfg, body), dry)


def orch_decide(ctx, body):
    bad = _project(ctx, body)
    if bad:
        return 404, bad
    level, task = body.get("level"), body.get("task")
    if level == "global":
        if body.get("decision") != "discard":
            return 400, {"error": "a global proposal is applied in a Forge chat (bin/orchestration apply-proposal); the UI can only discard it"}
        return _run("orchestration.proposal", f"{body['project']} global", lambda: orchsave.discard_proposal(body.get("file")))
    if level == "task":
        try:
            uidata._find_task(ctx, body["project"], task)
        except (uidata.NotFound, TypeError):
            return 404, {"error": f"no such task: {task!r}"}
    return _run(f"orchestration.{body.get('decision')}", f"{body['project']} {level}" + (f" {task}" if level == "task" else ""),
                lambda: orchsave.decide(ctx.cfg, body))


def roles(ctx, body):
    bad = _project(ctx, body)
    if bad:
        return 404, bad
    return _run("roles.save", body["project"], lambda: rolesedit.save(ctx.cfg, body))


def roles_decide(ctx, body):
    bad = _project(ctx, body)
    if bad:
        return 404, bad
    return _run(f"roles.{body.get('decision')}", body["project"], lambda: rolesedit.decide(ctx.cfg, body))


def prompt(ctx, body):
    bad = _project(ctx, body)
    if bad:
        return 404, bad
    project, node, text, sha = body["project"], body.get("node"), body.get("text"), body.get("sha")
    if sha is not None and not (isinstance(sha, str) and SHA.match(sha)):
        return 400, {"error": "sha must be the copy's sha256 as the page read it, or null when there is no project copy yet"}
    try:
        info = uidata.prompt(ctx, project, node)
    except uidata.NotFound as ex:
        return 404, {"error": str(ex)}
    if body.get("decision"):
        return _run("prompt.decide", f"{project} {node}", lambda: prompts.decide(ctx.cfg, project, node, info["kind"], body))
    why = prompts.problems(text)
    if why:
        return 422, {"error": why}

    def write():
        if info["sha"] is None and sha is not None:
            raise vault.GuardConflict(node)
        return prompts.save(ctx.cfg, project, node, info["kind"], text, sha)
    return _run("prompt.save", f"{project} {node}", write)
