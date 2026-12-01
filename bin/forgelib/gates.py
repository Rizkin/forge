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


def refusal(wt, project, task, phase, attempt, tier=None, att_type=None, budget=True):
    """The reason this builder run may not start, or None. Ad-hoc runs (no Task) are exempt. Order: fix-round cap, pushed Task doc, G1,
    then the failure budget (budget.py; fails closed). `budget=False` asks only "is the Task doc pushed" (runner_nodes.node_Doc)."""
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
    why = epic_refusal(project, task)
    if why or not budget:
        return why
    return budget_refusal(project, task, phase, attempt, tier, att_type)


def budget_refusal(project, task, phase, attempt, tier=None, att_type=None):
    from . import budget as _budget
    return _budget.refusal(project, task, phase, attempt, tier, att_type)


def _shape_epics(root, project):
    """The slugs of the project's Epics that went through Shape and are not done: a Task of theirs needs G1, so a Task note that
    cannot be found next to one refuses. A project with no such Epic (Feature and Bug entries skip Shape) returns []. A vanished
    Epic file is skipped; any other read error raises."""
    top = os.path.join(root, project)
    try:
        names = sorted(os.listdir(top))
    except FileNotFoundError:
        return []
    out = []
    for n in names:
        if not (n.startswith("Epic-") and n.endswith(".md")):
            continue
        try:
            fm = vault.read_note(os.path.join(top, n))[0]
        except FileNotFoundError:
            continue
        if not priorart._exempt(fm):
            out.append(n[len("Epic-"):-len(".md")])
    return out


def epic_refusal(project, task):
    """The Task note's `epic:` must pass priorart.gate_epic, and the check fails closed: a config or vault read error, a bad project
    name, or a Task note that cannot be found in a project with an Epic that went through Shape refuses the build. A found note decides
    as before: no `epic:` (a bug fix) is not gated. Feature and Bug entries skip Shape, so a project whose Epics all skipped Shape, are
    done, or do not exist is not refused for a missing note."""
    try:
        cfg = common.load_cfg()
        root = common.vault_forge(cfg)
    except Exception as ex:
        return (f"FAIL: G1 prior art: cannot read the forge config or the vault path ({type(ex).__name__}: {common.redact(str(ex), 200)}). "
                "The G1 check fails closed; fix the config and run again")
    if not os.path.isdir(root):
        return f"FAIL: G1 prior art: the vault's Forge folder is not readable: {root}. The G1 check fails closed; fix the vault and run again"
    if not vault._safe_name(project):
        return f"FAIL: G1 prior art: bad project name {project!r}: the G1 check cannot read it"
    try:
        path = vault.find_task_note(cfg, project, task)
        if path:
            fm = vault.read_note(path)[0]
        else:
            shape = _shape_epics(root, project)
    except Exception as ex:
        return (f"FAIL: G1 prior art: cannot read the vault ({type(ex).__name__}: {common.redact(str(ex), 200)}). "
                "The G1 check fails closed; fix the vault and run again")
    if path is None:
        if shape:
            return (f"FAIL: G1 prior art: no Task note matches {project}/{task}, and Forge/{project} has an Epic that went through Shape, "
                    "so the build may not start without checking G1. Record the Task note with its `epic:` link (templates/task.md) — "
                    "a bug fix, or a Feature that skipped Shape, records a note with `story: none` and no `epic:` (playbooks/bugfix.md)")
        return None
    target = vault.link_target(fm.get("epic") or "")
    if not target:
        return None
    if not target.startswith("Epic-"):
        return f"FAIL: G1 prior art: the Task's epic: link {target!r} is not an Epic note"
    return priorart.gate_epic(cfg, project, target[len("Epic-"):])
