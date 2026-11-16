"""Which commands a model run that is not a builder may and may not use. Standard library only.

A builder must never start another agent: it would run outside the lane caps, the usage ledger and review. `bin/build` keeps its own
copy of AGENT_CLIS, LAUNCHERS and NO_AGENTS (tests/test_agentguard.py fails if the two ever differ). The verifier and the other runner
model calls use the allow-list model: `claude -p --permission-mode dontAsk` refuses anything not on the allow list, so `bash -c '<cli>'`
is refused too. The deny rules below are a second line, not a security boundary (Claude Code says so itself).
"""
import shlex

AGENT_CLIS = ["opencode", "cmd", "command-code", "codex", "claude", "claude-zai", "kimi", "pi"]
LAUNCHERS = ["", "uv run ", "npx ", "bunx ", "bun x ", "uvx "]
NO_AGENTS = [f"Bash({l}{c}:*)" for c in AGENT_CLIS for l in LAUNCHERS] + [f"Bash(*/{c}{s})" for c in AGENT_CLIS for s in (":*", "")]

# What a verifier may run: look at the repo, run the project's tests. No edits, no network tools, no pushes.
VERIFY_TOOLS = "Read,Glob,Grep,Bash"
VERIFY_ALLOWED = ["Read", "Glob", "Grep", "Bash(git diff:*)", "Bash(git log:*)", "Bash(git status:*)", "Bash(git show:*)", "Bash(ls:*)",
                  "Bash(npm:*)", "Bash(pnpm:*)", "Bash(bun:*)", "Bash(node:*)", "Bash(pytest:*)", "Bash(python3:*)", "Bash(python:*)",
                  "Bash(uv run:*)", "Bash(cargo test:*)", "Bash(go test:*)", "Bash(npx jest:*)", "Bash(npx vitest:*)", "Bash(make:*)",
                  "Bash(git rev-parse:*)", "Bash(git ls-files:*)", "Bash(ruff:*)", "Bash(mypy:*)", "Bash(pyright:*)", "Bash(tsc:*)",
                  "Bash(npx tsc:*)", "Bash(npx eslint:*)", "Bash(cargo clippy:*)", "Bash(go vet:*)"]
VERIFY_DENIED = ["Read(**/.env)", "Read(**/.env.*)", "Bash(git push:*)", "Bash(rm -rf:*)", "Bash(gh:*)", *NO_AGENTS]


def check_rule(check):
    """The Bash allow rule for the Task's own check command (`uv run pytest -q` -> `Bash(uv run:*)`), or None."""
    try:
        t = shlex.split(check or "")
    except ValueError:
        return None
    if not t or t[0] in ("bash", "sh", "env", "sudo"):
        return None
    return f"Bash({' '.join(t[:2]) if t[0] in ('uv', 'cargo', 'go', 'npx') and len(t) > 1 else t[0]}:*)"


def verify_allowed(check):
    rule = check_rule(check)
    return VERIFY_ALLOWED + ([rule] if rule and rule not in VERIFY_ALLOWED else [])
