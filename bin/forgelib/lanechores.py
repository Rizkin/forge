"""The scheduler's two small text chores, through the local route (forgelib/local_llm.py). Standard library only.

    quota_reset(text, cfg, project)  -> "resets HH:MM" or None     only when lanes.parse_reset found nothing in the message
    status_line(task, stage, fix_round, cfg, project) -> (line, route)   one line per running Task for `_status.md`

Both are conveniences: neither decides anything, a missing local model or a bad answer falls back (to the default backoff, to the plain
template), and neither ever goes to Haiku (the failure being read may itself be the quota; a status line is not worth a call). This is the
only scheduler file that touches the local route, and the escalation, gate and recovery code never calls it (tests/test_lane_chores.py).
"""
import re

from . import common, local_llm

RESET_SOURCE = re.compile(r"(?:resets?|reset time|available again|allowance returns|next reset)[^\n.;]{0,60}?(\d{1,2})(?::(\d{2}))?\s*([ap]m)?(?:\s*\(?((?:[A-Za-z_+-]+/)+[A-Za-z_+-]+|UTC)\)?)?", re.I)


def grounded_reset(text, value):
    if local_llm.check_quota_reset(value) is not True or value.get("reset") is None:
        return None
    for m in RESET_SOURCE.finditer(text):
        hour, minute, ampm, zone = int(m[1]), int(m[2] or 0), (m[3] or "").lower(), m[4]
        if m[2] is None and not ampm:
            continue  # bare 9 is ambiguous
        if ampm:
            if not 1 <= hour <= 12:
                continue
            hour = hour % 12 + (12 if ampm == "pm" else 0)
        if hour > 23 or minute > 59:
            continue
        if value["reset"] == f"{hour:02}:{minute:02}" and value.get("zone") == zone:
            return "resets " + value["reset"] + (f" ({zone})" if zone else "")
    return None


HH_MM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def quota_reset(text, cfg=None, project=None):
    try:
        value, _ = local_llm.chore("quota_reset", "Message:\n" + common.redact(text, 600), validate=local_llm.CHECKS["quota_reset"], haiku=False,
                                   cfg=cfg, project=project, task="_lanes")
        return grounded_reset(common.redact(text, 600), value)
    except Exception as ex:
        common.log_error("lanechores.quota_reset", ex)
        return None


def runner_state(stage):
    return {"paused": "paused", "awaitinggate": "awaiting_gate", "ready": "ready", "stopped": "stopped"}.get(str(stage).lower(), "running")


def template(task, stage, fix_round, state=None, stale=False):
    state = state or runner_state(stage)
    return f"{task} {stage}, fix round {fix_round}" + (" · " + state if state != "running" else "") + (" · STALE" if stale else "")


def status_line(task, stage, fix_round, cfg=None, project=None, *, stale=False, hb_age_s=None):
    """(line, route): the local model's line when it names the Task and the stage and is short enough, else the template."""
    state = runner_state(stage)
    fallback = template(task, stage, fix_round, state, stale)
    label = {"ci": "CI", "pr": "PR", "awaitinggate": "AwaitingGate"}.get(str(stage).lower(), str(stage).capitalize())
    try:
        value, route = local_llm.chore("status_line", f"Task: {task}\nStage: {label}\nFix round: {fix_round}\nState: {state}\nStale: {str(stale).lower()}\nHeartbeat age seconds: {int(hb_age_s) if hb_age_s is not None else 'unknown'}",
                                       validate=lambda v: local_llm.check_status_line(v, task=task, stage=label, fix_round=fix_round, stale=stale, state=state), haiku=False, cfg=cfg,
                                       project=project, task="_lanes")
        line = value.get("line") if isinstance(value, dict) else None
        if route == "local" and local_llm.check_status_line(value, task=task, stage=label, fix_round=fix_round, stale=stale, state=state) is True:
            return " ".join(line.split()), "local"
    except Exception as ex:
        common.log_error("lanechores.status_line", ex)
    return fallback, "template"
