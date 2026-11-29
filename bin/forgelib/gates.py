"""What every builder run must satisfy before it starts: the fix-round cap, the pushed Task doc, and G1 prior art on the Task's Epic."""
import os, subprocess
from . import common, priorart, skills, vault

FIX_ROUNDS = {"production": 3, "spike": 1}


def max_fix_rounds(work_class):
    """3 for a production Task (the default), 1 for a spike."""
    return FIX_ROUNDS.get(work_class, FIX_ROUNDS["production"])


def work_class(project, task):
    """The Task note's `work_class:` (production or spike). A note that cannot be read, or an unknown value, means production."""
    try:
        got = skills.task_scalar(common.load_cfg(), project, task, "work_class", "production").lower()
    except Exception:
        return "production"
    return got if got in FIX_ROUNDS else "production"


def task_doc(task):
    return f"docs/forge/{task}.md"


def adhoc(project, task):
    return project == "_adhoc" or str(task).startswith("adhoc-")


def doc_intact(wt, project, task):
    """True while the Task doc is still in HEAD and on disk (ad-hoc runs have none)."""
    if adhoc(project, task):
        return True
    doc = task_doc(task)
    in_head = subprocess.run(["git", "-C", wt, "cat-file", "-e", f"HEAD:{doc}"], capture_output=True).returncode == 0
    return in_head and os.path.isfile(os.path.join(wt, doc))


def refusal(wt, project, task, phase, attempt):
    """The reason this builder run may not start, or None. Ad-hoc runs (no Task) are exempt."""
    if adhoc(project, task):
        return None
    cls = work_class(project, task) if phase == "fix" else "production"
    if phase == "fix" and attempt > max_fix_rounds(cls):
        return (f"FAIL: fix-round cap: {project}/{task} ({cls}) has used {attempt - 1} fix rounds (cap {max_fix_rounds(cls)}). Rebuild nothing. "
                "Run the verifier on the current head (stages/5-validate.md). PASS or PASS+NOTES with green CI: merge and "
                "list the leftover findings under '## Follow-ups' in the Task note. Verifier FAIL or a real CI failure: "
                "hard stop. Set status: blocked, blocked_reason: \"HARD: <one line>\", report to the user.")
    doc = task_doc(task)
    if subprocess.run(["git", "-C", wt, "cat-file", "-e", f"@{{u}}:{doc}"], capture_output=True).returncode:
        return (f"FAIL: {doc} is not on the pushed Task branch. Before any build, Opus writes it from "
                "templates/task-doc.md (architecture and process, human readable); commit it and "
                "git push -u origin <branch> (stages/4-build.md step 4).")
    return epic_refusal(project, task)


def epic_refusal(project, task):
    """The Task note's `epic:` must pass priorart.gate_epic. No readable vault, no Task note, or no `epic:` (a bug fix) is not gated."""
    try:
        cfg = common.load_cfg()
        path = vault.find_task_note(cfg, project, task)
    except Exception:
        return None
    if not path:
        return None
    target = vault.link_target(vault.read_note(path)[0].get("epic") or "")
    if not target:
        return None
    if not target.startswith("Epic-"):
        return f"FAIL: G1 prior art: the Task's epic: link {target!r} is not an Epic note"
    return priorart.gate_epic(cfg, project, target[len("Epic-"):])
