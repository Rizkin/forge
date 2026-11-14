"""What every builder run must satisfy before it starts: the fix-round cap and the pushed Task doc."""
import os, subprocess

MAX_FIX_ROUNDS = 3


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
    if phase == "fix" and attempt > MAX_FIX_ROUNDS:
        return (f"FAIL: fix-round cap: {project}/{task} has used {attempt - 1} fix rounds (cap {MAX_FIX_ROUNDS}). Rebuild nothing. "
                "Run the verifier on the current head (stages/5-validate.md). PASS or PASS+NOTES with green CI: merge and "
                "list the leftover findings under '## Follow-ups' in the Task note. Verifier FAIL or a real CI failure: "
                "hard stop. Set status: blocked, blocked_reason: \"HARD: <one line>\", report to the user.")
    doc = task_doc(task)
    if subprocess.run(["git", "-C", wt, "cat-file", "-e", f"@{{u}}:{doc}"], capture_output=True).returncode:
        return (f"FAIL: {doc} is not on the pushed Task branch. Before any build, Opus writes it from "
                "templates/task-doc.md (architecture and process, human readable); commit it and "
                "git push -u origin <branch> (stages/4-build.md step 4).")
    return None
