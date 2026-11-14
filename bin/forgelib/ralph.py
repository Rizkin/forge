"""Tier 4 Ralph loop: fresh-context runs of one brief, a judge verdict per loop, learnings carried forward."""
import json, re
from dataclasses import dataclass, field
from . import common

ITERATIONS, LOOPS = 3, 2
JUDGE_MODEL = "glm-5.3"
MODEL_VARS = ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL")

JUDGE = """You judge one builder's work on a Task. Answer PASS only if the diff meets every acceptance criterion in
the brief and the check command passed. Reply with JSON only:
{{"verdict": "PASS" or "FAIL", "reason": "<one line>", "learnings": ["<instruction for the next builder>"]}}
At most 5 learnings. Each names the file, function or failing case and says what to do differently.
Learnings already given: {given}

BRIEF:
{brief}

CHECK `{check}`: {status}
{check_out}

DIFF:
{diff}
"""


@dataclass
class Verdict:
    passed: bool
    learnings: list = field(default_factory=list)
    reason: str = ""


@dataclass
class Outcome:
    passed: bool
    loops: int
    iterations: int
    learnings: list
    verdicts: list


def protect_note(doc):
    return (f"\n\n## Forge-owned file\n`{doc}` is Forge's architecture and process doc for this Task. It is not part of the "
            "change being judged: never edit, move or delete it, and do not count it against the Task's file scope.")


def learnings_block(learnings):
    if not learnings:
        return ""
    return "\n\n## Learnings from judged attempts (apply every one)\n" + "\n".join(f"- {l}" for l in learnings)


def iteration_note(loop, it, learnings, iterations=ITERATIONS, loops=LOOPS):
    return (f"\n\n## Ralph loop {loop}/{loops}, iteration {it}/{iterations}\n"
            "You start with no memory of earlier iterations. Read `.forge-ralph/progress.md` first if it exists. "
            "Work toward the acceptance criteria and commit. Before you stop, rewrite `.forge-ralph/progress.md`: "
            "what is done, what failed, what the next iteration should do." + learnings_block(learnings))


def run(build, check, judge, iterations=ITERATIONS, loops=LOOPS):
    """build(note) runs one fresh builder iteration; check() -> (ok, output); judge(ok, output, learnings) -> Verdict."""
    learnings, verdicts, n = [], [], 0
    for loop in range(1, loops + 1):
        for it in range(1, iterations + 1):
            n += 1
            build(iteration_note(loop, it, learnings, iterations, loops))
            ok, out = check()
            if ok:
                break
        v = judge(ok, out, list(learnings))
        v = Verdict(v.passed and ok, v.learnings, v.reason)
        verdicts.append(v)
        learnings += [l for l in v.learnings if l not in learnings]
        if v.passed:
            return Outcome(True, loop, n, learnings, verdicts)
    return Outcome(False, loops, n, learnings, verdicts)


def escalation_brief(brief, outcome):
    return (brief + f"\n\n## Tier 4 did not pass ({outcome.loops} judged loops, {outcome.iterations} iterations)\n"
            "You take over. The worktree holds Tier 4's commits and `.forge-ralph/progress.md`; keep what works."
            + learnings_block(outcome.learnings))


def judge_model(cfg):
    return cfg["roles"]["build"].get("tier4", {}).get("judge_model", JUDGE_MODEL)


def judge_env(cfg, secrets):
    """The Tier 2 Z.ai route (subscription) pinned to the judge model; no Anthropic or pay-per-use keys."""
    env = common.zai_claude_env(cfg, secrets)
    for k in ("OPENAI_API_KEY", "OPENROUTER_API_KEY"):
        env.pop(k, None)
    env.update({k: judge_model(cfg) for k in MODEL_VARS})
    return env


def parse_verdict(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except ValueError:
        d = {}
    learned = [str(x).strip() for x in d.get("learnings") or [] if str(x).strip()][:5]
    reason = str(d.get("reason", ""))[:200] if d else "unparseable judge reply"
    return Verdict(str(d.get("verdict", "")).upper() == "PASS", learned, reason)
