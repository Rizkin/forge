"""The scheduler's two small text chores, through the local route (forgelib/local_llm.py). Standard library only.

    quota_reset(text, cfg, project)  -> "resets HH:MM" or None     only when lanes.parse_reset found nothing in the message
    status_line(task, stage, fix_round, cfg, project) -> (line, route)   one line per running Task for `_status.md`

Both are conveniences: neither decides anything, a missing local model or a bad answer falls back (to the default backoff, to the plain
template), and neither ever goes to Haiku (the failure being read may itself be the quota; a status line is not worth a call). This is the
only scheduler file that touches the local route, and the escalation, gate and recovery code never calls it (tests/test_lane_chores.py).
"""
import re

from . import common, local_llm

HH_MM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def quota_reset(text, cfg=None, project=None):
    try:
        value, _ = local_llm.chore("quota_reset", "Message:\n" + common.redact(text, 600), validate=local_llm.CHECKS["quota_reset"], haiku=False,
                                   cfg=cfg, project=project, task="_lanes")
        reset = value.get("reset") if isinstance(value, dict) else None
        return f"resets {reset}" if isinstance(reset, str) and HH_MM.match(reset) else None
    except Exception as ex:
        common.log_error("lanechores.quota_reset", ex)
        return None


def template(task, stage, fix_round):
    return f"{task} {stage}, fix round {fix_round}"


def status_line(task, stage, fix_round, cfg=None, project=None):
    """(line, route): the local model's line when it names the Task and the stage and is short enough, else the template."""
    fallback = template(task, stage, fix_round)
    label = str(stage).capitalize()
    try:
        value, route = local_llm.chore("status_line", f"Task: {task}\nStage: {label}\nFix round: {fix_round}\nState: running",
                                       validate=lambda v: local_llm.check_status_line(v, task=task, stage=label), haiku=False, cfg=cfg,
                                       project=project, task="_lanes")
        line = value.get("line") if isinstance(value, dict) else None
        if route == "local" and isinstance(line, str) and line.strip():
            return " ".join(line.split()), "local"
    except Exception as ex:
        common.log_error("lanechores.status_line", ex)
    return fallback, "template"
