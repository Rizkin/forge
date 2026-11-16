"""The Local model panel's server side (slice 3b). Standard library only.

    status(ctx)           GET  /api/llm           the improvement loop's state: route, counters, versions, reviews, shadow runs, proposals
    rollback(ctx, body)   POST /api/llm/rollback  {"chore", "to"?}: one chore back to its previous (or a named) version; one click
    deep(ctx, body)       POST /api/llm/deep      start a deep review now (the UI button); runs detached, answers 202

The server (uiserver.py) has already checked Host, Origin and the per-start token for the two POSTs. Every write leaves one content-free
line in the activity log (names and version numbers only). Viewing asks nothing. The read side carries no decision text: only counts,
rates, version numbers, the review log's reasons and the proposal summaries.
"""
import os, re, subprocess

from . import common, local_llm_loop as loop, uidata

VERSION = re.compile(r"^v?(\d{1,4})$")


def _loop(ctx):
    return loop.Loop(cfg=ctx.cfg)


def status(ctx):
    return _loop(ctx).status()


def rollback(ctx, body):
    chore, to = body.get("chore"), body.get("to")
    if chore not in loop.CHORES:
        uidata.activity_append("llm.rollback", str(chore)[:30], "refused: unknown chore")
        return 400, {"error": f"chore must be one of {', '.join(loop.CHORES)}"}
    if to is not None:
        m = VERSION.match(str(to)) if isinstance(to, (int, str)) and not isinstance(to, bool) else None
        if not m:
            uidata.activity_append("llm.rollback", chore, "refused: bad version")
            return 400, {"error": "to must be a version number such as 2 or v2"}
        to = int(m.group(1))
    try:
        frm, target = _loop(ctx).rollback(chore, to, by="ui")
    except (ValueError, PermissionError) as ex:
        uidata.activity_append("llm.rollback", chore, "refused: " + str(ex)[:20])
        return 409, {"error": str(ex)}
    uidata.activity_append("llm.rollback", f"{chore} v{frm} to v{target}", "ok")
    return 200, {"ok": True, "chore": chore, "from": frm, "to": target}


def deep(ctx, body):
    exe = os.path.join(common.FORGE, "bin", "llm-loop")
    try:
        subprocess.Popen([exe, "review", "--deep"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError as ex:
        common.log_error("uillm.deep", ex)
        uidata.activity_append("llm.deep", "", "error")
        return 500, {"error": "could not start the review (logged)"}
    uidata.activity_append("llm.deep", "", "started")
    return 202, {"ok": True, "started": True}
