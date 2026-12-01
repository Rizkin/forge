"""The failure budget (C1): count what a Task's builders actually did, compare it with [budget], and stop the Task for a person to decide.

    defaults(cfg, tier)          the limits: DEFAULTS < [budget] < [budget.tierN]; a bad value or an unknown key raises (the check fails closed)
    fingerprint(check_output)    (signature, plain words) of the failing check: test ids + error type + first meaningful line, noise stripped
    measure(calls, events, meta) the counts, from ledger rows (pure; the telemetry note and the refusal both use it)
    refusal(...)                 None, or the plain-words stop for the run that is about to start (gates.refusal calls it)
    halt(project, task, text)    the stop in the Task note: blocked, needs_user, stop_reason po-decision, the escalation block

One attempt is one (phase, attempt number) with a builder row that is not infra: a fall-through chain, a resume and a bin/ralph chain are each one
attempt. An infra fall-through (quota, rate limit, outage: same Task on another route) is counted apart and capped apart. A tier escalation is
an attempt that ran on a stronger tier than the one before it (or the bin/ralph takeover); it counts as an attempt and against its own cap.
The ledger never enters a repo or the vault; this module only reads it. Telemetry is fail-open, but the refusal is not: a config it cannot read
refuses the run."""
import hashlib, math, re
from . import common, ledger

DEFAULTS = {"max_attempts": 3, "max_identical_errors": 2, "max_tier_escalations": 1, "max_infra_fallthroughs": 2,
            "max_wall_minutes": 60, "max_cost_usd": 6.0}
TIER_DEFAULTS = {4: {"max_attempts": 2, "max_cost_usd": 3.0}}
# "UNCALIBRATED" until proposals/budget-calibration.md has 10 or more done Tasks to take p90s from (PO decision 7).
CALIBRATION = "UNCALIBRATED"
TYPES = ("build", "retry", "tier_esc", "infra")
MARK = "BUDGET STOP"  # first words of a budget stop on stderr; the runner greps it, like the fix-round cap's wording
CAUSES = ("ticket too big", "spec ambiguous", "missing dependency or access", "environment", "beyond model capability")
OPTIONS = ("split", "re-scope", "simplify", "defer", "kill")
RECOMMEND = {"ticket too big": "split", "spec ambiguous": "re-scope", "missing dependency or access": "defer", "environment": "defer",
             "beyond model capability": "simplify"}
# stop code -> (what happened in words, likely cause class)
STOPS = {"identical_errors": ("the same error {n} times", "spec ambiguous"),
         "attempts": ("{n} builder attempts, each failing differently", "ticket too big"),
         "tier_escalations": ("{n} tier escalation already spent", "beyond model capability"),
         "infra": ("{n} infra fall-throughs (quota, rate limit or outage)", "environment"),
         "cost": ("${cost:.2f} spent against a ${cap:.2f} ceiling", "ticket too big"),
         "time": ("{n} active minutes against a {cap} minute ceiling", "ticket too big"),
         # C2: the stops that come from the escalation call, not from a count
         "no_change": ("a retry was proposed without saying what changes", "spec ambiguous"),
         "no_stronger_tier": ("the Task is already on the strongest tier, so there is nowhere up to go", "beyond model capability"),
         "unparseable": ("the diagnosis came back without 2-3 ranked hypotheses and a DECISION line", "environment"),
         "decision": ("the diagnosis decided {word}", None),
         "repeat": ("a second failure after the diagnosis had already decided once", "beyond model capability"),
         "runner_died": ("the runner process died repeatedly", "environment"),
         "diagnosis_down": ("the diagnosis call failed three times", "environment"),
         "config": ("the failure budget could not be read, so no stronger tier is tried", "environment")}
DECISION_CAUSE = {"split": "ticket too big", "re-spec": "spec ambiguous", "park": "missing dependency or access"}
DECISION_OPTION = {"split": "split", "re-spec": "re-scope", "park": "defer"}
CHANGE_MARK = "RETRY REFUSED"  # first words of a refused retry on stderr; the runner greps it like MARK


def _num(key, v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
        raise ValueError(f"[budget] {key} must be a number above 0, not {v!r}")
    return v


def defaults(cfg, tier=None):
    """The limits for a run on `tier`: DEFAULTS, then the repo's tier defaults, then [budget] of the config, then [budget.tierN]. Raises
    ValueError for an unknown key or a value that is not a positive number: a typo must not read as "no limit"."""
    sec = (cfg or {}).get("budget") or {}
    if not isinstance(sec, dict):
        raise ValueError("[budget] must be a table")
    out = dict(DEFAULTS)
    out.update(TIER_DEFAULTS.get(tier, {}))
    own = {k: v for k, v in sec.items() if not (isinstance(v, dict) and re.fullmatch(r"tier[1-4]", k))}
    sub = sec.get(f"tier{tier}") if tier else None
    for part in (own, sub or {}):
        for k, v in part.items():
            if k not in DEFAULTS:
                raise ValueError(f"[budget] has no setting {k!r} (settings: {', '.join(DEFAULTS)})")
            out[k] = _num(k, v)
    for k in ("max_attempts", "max_identical_errors", "max_tier_escalations", "max_infra_fallthroughs"):
        out[k] = int(out[k])
    return out


# --- the error signature ---------------------------------------------------------------------------------------------------------------

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_NOISE = re.compile(r"^(?:[=\-_*#~ ]{3,}.*|.*\b\d+ (?:passed|failed|errors?|skipped|warnings?)\b.*|Traceback \(most recent call last\):?|platform .*|rootdir:.*|"
                    r"plugins:.*|collected .*|cachedir:.*|configfile:.*|short test summary info.*|FAILURES|ERRORS|Ran \d+ tests?.*|OK|FAILED \(.*\))$", re.I)
_ETYPE = re.compile(r"\b([A-Za-z_][\w.]*(?:Error|Exception|Failure|Timeout|Panic)|panic|AssertionError)\b")
_WORDS = re.compile(r"\b(?:fail\w*|error|assert\w*|expected|panic|not found|cannot|can't|unable|undefined|refused|denied|timed? ?out)\b", re.I)
_STRIP = [
    (re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:[.,]\d+)?(?:Z|[+-]\d\d:?\d\d)?"), ""),                    # timestamps
    (re.compile(r"\b\d{1,2}:\d\d:\d\d(?:[.,]\d+)?\b"), ""),
    (re.compile(r"\b(?:in|took|after)\s+\d+(?:\.\d+)?\s?(?:ms|s|sec|secs|seconds|m|min)\b", re.I), ""),         # durations
    (re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|µs|us)\b"), ""),
    (re.compile(r"0x[0-9a-fA-F]+"), "<addr>"),                                                                  # addresses
    (re.compile(r"\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b"), "<id>"),                         # uuids
    (re.compile(r"(?<![\w<])(?:[A-Za-z]:)?[\w.@+~\-]*(?:/[\w.@+~\-]+)+/?"), "<path>"),                         # paths
    (re.compile(r"\b(?=[0-9a-f]*\d)[0-9a-f]{7,}\b"), "<id>"),                                                   # hex digests and ids
    (re.compile(r"\b(pid|port|uid|gid|id)\b[ =:#]*\d+", re.I), r"\1 <n>"),
    (re.compile(r"\bline \d+\b", re.I), "line <n>"),
    (re.compile(r"<path>:\d+(?::\d+)?"), "<path>"),
    (re.compile(r"\b\d{5,}\b"), "<n>"),
]


def _norm(line):
    for rx, rep in _STRIP:
        line = rx.sub(rep, line)
    return " ".join(line.split())


def _meaningful(lines):
    for rx in (re.compile(r"^E\s+(\S.*)$"), re.compile(r"^(?:FAILED|ERROR)\s+\S+\s+-\s+(\S.*)$")):
        for l in lines:
            m = rx.match(l)
            if m:
                return m.group(1)
    body = [l for l in lines if l and not _NOISE.match(l) and not re.match(r"^(?:FAILED|ERROR|--- FAIL:|test \S+ \.\.\. FAILED)", l)]
    for rx in (_ETYPE, _WORDS):
        for l in body:
            if rx.search(l):
                return l
    return body[-1] if body else ""


def fingerprint(output):
    """(signature, words) of a failing check's output. signature: sha256[:16] of the sorted failing test ids, the error type and the first
    meaningful message line, with timestamps, durations, paths, addresses and ids stripped, so the same failure on a later run hashes the
    same. words: the same facts as one redacted line of at most 120 characters for a person. ("", "") when there is no output."""
    from . import checks
    text = _ANSI.sub("", str(output or ""))
    if not text.strip():
        return "", ""
    lines = [l.strip() for l in text.splitlines()]
    ids = checks.failing_ids(text)
    line = _norm(_meaningful(lines))
    m = _ETYPE.search(line) or _ETYPE.search(text)
    etype = m.group(1) if m else ""
    if not (ids or etype or line):
        return "", ""
    sig = hashlib.sha256("\n".join(["|".join(ids), etype, line]).encode()).hexdigest()[:16]
    words = " · ".join(x for x in (ids[0] if ids else "", f"{etype}: {line}" if etype and etype not in line else line) if x)
    return sig, common.redact(words, 120)


def signature(output):
    return fingerprint(output)[0]


# --- the counts --------------------------------------------------------------------------------------------------------------------------

def kind_of(row):
    """A ledger row's attempt type. Rows from before C1 have none: a fall-through is infra, anything else a build."""
    t = row.get("att_type")
    return t if t in TYPES else ("infra" if row.get("outcome") == "fallthrough" else "build")


def _tier_of(row):
    m = re.match(r"builder:tier(\d)", str(row.get("role", "")))
    return int(m.group(1)) if m else None


def _attempts(calls, skip=None):
    """({(phase, attempt): {type, sig, err, tier, changed, ts}}, set of infra rows) from a Task's ledger calls; `skip` is one (phase, attempt)."""
    builder = [c for c in calls if str(c.get("role", "")).startswith("builder")]
    att, infra = {}, set()
    for c in sorted(builder, key=lambda r: r.get("ts") or ""):
        key = (c.get("phase"), c.get("attempt"))
        t = kind_of(c)
        if t == "infra":  # counted even for the running attempt: a fall-through chain shares one attempt, and its cap is on the chain
            infra.add((c.get("ts"), c.get("phase"), c.get("attempt"), c.get("role"), c.get("outcome"), c.get("reason")))
            continue
        if key == skip:
            continue
        e = att.setdefault(key, {"type": t, "sig": "", "err": "", "tier": _tier_of(c), "changed": "", "ts": c.get("ts")})
        if _tier_of(c):
            e["tier"] = _tier_of(c)  # the latest row's tier: a bin/ralph takeover ends the attempt on a different tier than it began
        if t == "tier_esc":
            e["type"] = "tier_esc"
        for f in ("sig", "err", "changed"):
            if c.get(f):
                e[f] = c[f]
    return att, infra


def measure(calls, events=(), meta=None, skip=None):
    """The counts for a Task from its ledger rows. `skip` is one (phase, attempt) left out: the attempt that is running now, whose own rows
    must not count against the run that is writing them (a fall-through or bin/ralph chain shares its attempt)."""
    meta = meta or {}
    att, infra = _attempts(calls, skip)
    sigs = {}
    for e in att.values():
        if e["sig"]:
            sigs[e["sig"]] = sigs.get(e["sig"], 0) + 1
    worst = max(sigs.items(), key=lambda kv: kv[1]) if sigs else ("", 0)
    last = max((e for e in att.values() if e["sig"]), key=lambda e: e["ts"] or "", default=None)
    cost = sum(c.get("cost_usd") or 0 for c in calls)
    return {"attempts": len(att), "tier_escalations": sum(1 for e in att.values() if e["type"] == "tier_esc"), "infra": len(infra),
            "identical": worst[1], "identical_sig": worst[0], "last_sig": last["sig"] if last else "", "last_err": last["err"] if last else "",
            "cost": round(cost, 4), "minutes": active_minutes(calls, events, meta.get("started")),
            "types": [e["type"] for e in sorted(att.values(), key=lambda e: e["ts"] or "")],
            "last_tier": next((e["tier"] for e in sorted(att.values(), key=lambda e: e["ts"] or "", reverse=True) if e["tier"]), None)}


def active_minutes(calls, events, started=None):
    """Minutes somebody was working: the span from the Task's start to its last ledger row, minus the idle gaps (render.idle_minutes: a gap
    of more than 20 minutes between rows counts as nobody working). Wall clock would count nights and pauses."""
    from . import render
    stamps = [t for t in (common.parse_iso(r.get("ts")) for r in [*calls, *events] if r.get("ts")) if t]
    if not stamps:
        return 0
    start = common.parse_iso(started) if started else None
    if start and start.tzinfo is None:
        start = start.replace(tzinfo=stamps[0].tzinfo)
    first = min([*stamps, start] if start else stamps)
    span = (max(stamps) - first).total_seconds() / 60
    marker = [{"ts": started}] if start else []
    return max(0, round(span - render.idle_minutes([*calls, *marker], events)))


def used_text(m, lim):
    """The Task note's budget_used: "2/3 attempts, 31/60 min, $2.10/$6.00", plus the counts that are not zero."""
    out = [f"{m['attempts']}/{lim['max_attempts']} attempts", f"{m['minutes']}/{lim['max_wall_minutes']:g} min",
           f"${m['cost']:.2f}/${lim['max_cost_usd']:.2f}"]
    if m["identical"] > 1:
        out.append(f"{m['identical']}/{lim['max_identical_errors']} same error")
    if m["tier_escalations"]:
        out.append(f"{m['tier_escalations']}/{lim['max_tier_escalations']} tier escalations")
    if m["infra"]:
        out.append(f"{m['infra']}/{lim['max_infra_fallthroughs']} infra fall-throughs")
    return ", ".join(out)


def attempt_type(project, task, phase, attempt, tier):
    """build for the first attempt; tier_esc when this run asks for a stronger tier (a lower number) than the previous attempt used; else retry.
    Fail-open: anything unreadable is a plain build."""
    try:
        m = measure([c for c in ledger.read(project, task) if c.get("kind", "call") == "call"], skip=(phase, attempt))
        if not m["attempts"]:
            return "build"
        return "tier_esc" if m["last_tier"] and tier and tier < m["last_tier"] else "retry"
    except Exception as ex:
        common.log_error("budget.attempt_type", ex)
        return "build"


# --- the stop ----------------------------------------------------------------------------------------------------------------------------

def exhausted(m, lim, att_type=None):
    """(code, filled words) of the first limit this Task has reached, or None. Counts exclude the attempt that is running."""
    if m["identical"] >= lim["max_identical_errors"]:
        return "identical_errors", m["identical"]
    if m["attempts"] >= lim["max_attempts"]:
        return "attempts", m["attempts"]
    if att_type == "tier_esc" and m["tier_escalations"] >= lim["max_tier_escalations"]:
        return "tier_escalations", m["tier_escalations"]
    if m["infra"] >= lim["max_infra_fallthroughs"]:
        return "infra", m["infra"]
    if m["cost"] >= lim["max_cost_usd"]:
        return "cost", m["cost"]
    if m["minutes"] >= lim["max_wall_minutes"]:
        return "time", m["minutes"]
    return None


def escalation_block(project, task, code, m, lim, cause=None, why="", recommend=None, diagnosis="", word=""):
    """The stop as at most 10 plain lines: what was attempted, the failing signature in words, the top hypothesis (when there is a diagnosis),
    a likely cause class from the fixed five with its one justifying line, the five options with a recommendation. `cause` (one of CAUSES)
    and `why` come from the escalation call (C2); an unknown cause falls back to the stop's own default. `recommend` is one of OPTIONS."""
    what, dflt = STOPS[code]
    cause = cause if cause in CAUSES else (dflt or DECISION_CAUSE.get(word, "beyond model capability"))
    n = {"identical_errors": m["identical"], "infra": m["infra"], "tier_escalations": m["tier_escalations"], "time": m["minutes"]}.get(code, m["attempts"])
    said = what.format(n=n, cost=m["cost"], cap=lim["max_cost_usd"] if code == "cost" else lim["max_wall_minutes"], word=word or "something else")
    kinds = ", ".join(t.replace("tier_esc", "tier escalation") for t in m["types"]) or "none"
    rec = recommend if recommend in OPTIONS else DECISION_OPTION.get(word) or RECOMMEND[cause]
    lines = [f"{MARK} ({said}): {project}/{task} needs your decision. Nothing more will run on it.",
             f"Tried: {m['attempts']} builder attempt(s) ({kinds}); {m['tier_escalations']} tier escalation(s); {m['infra']} infra fall-through(s).",
             f"Failing: {m['last_err'] or 'no check output was recorded'}" + (f" (signature {m['last_sig']})" if m["last_sig"] else "")]
    if diagnosis:
        lines.append(f"Diagnosis, top hypothesis: {common.redact(' '.join(str(diagnosis).split()), 160)}")
    lines += [f"Used: {used_text(m, lim)}.",
              f"Likely cause: {cause}" + (f" ({common.redact(' '.join(str(why).split()), 160)})" if why else "") + ".",
              "Options: " + "; ".join(f"{i} {o}" for i, o in enumerate(OPTIONS, 1)) + ".",
              f"Recommend: {rec}. A repeating failure means the approved ticket may be wrong, so change it before building again.",
              "Your reply is the next action (a number or a word); the decision is recorded in the Task note."]
    return "\n".join(lines)


def _facts(project, task, skip=None):
    """measure() for a Task from its ledger and meta.json (the same inputs the refusal and the escalation use)."""
    rows = ledger.read(project, task)
    return measure([c for c in rows if c.get("kind", "call") == "call"], [c for c in rows if c.get("kind") == "event"],
                   common.read_json(_meta(project, task), {}), skip=skip)


def stop_block(project, task, code, tier=None, cfg=None, **kw):
    """escalation_block for a Task, with the counts read from its ledger. Fail-open on the counts: a ledger or config that cannot be read
    still gives a block (zero counts, default limits), because the stop itself has already been decided by the caller."""
    try:
        m, lim = _facts(project, task), defaults(common.load_cfg() if cfg is None else cfg, tier)
    except Exception as ex:
        common.log_error("budget.stop_block", ex)
        m, lim = measure([]), dict(DEFAULTS)
    return escalation_block(project, task, code, m, lim, **kw)


def refusal(project, task, phase, attempt, tier=None, att_type=None):
    """None, or the stop for the builder run that is about to start (attempt `attempt` of `phase`). Fail closed: a config that cannot be read
    or holds a bad [budget] refuses. A Task with no ledger yet is a normal first attempt."""
    try:
        cfg = common.load_cfg()
        lim = defaults(cfg, tier)
    except Exception as ex:
        return (f"FAIL: budget: cannot read the failure budget ({type(ex).__name__}: {common.redact(str(ex), 200)}). "
                "The budget check fails closed; fix [budget] in the forge config and run again")
    m = _facts(project, task, skip=(phase, attempt))
    hit = exhausted(m, lim, att_type)
    return escalation_block(project, task, hit[0], m, lim) if hit else None


# --- C2: change before retry, escalate up ------------------------------------------------------------------------------------------------

_NO_CHANGE = re.compile(r"(?:none|n/?a|nothing|no changes?|unchanged|same|same as before|tbd|todo|-+|\.+|(?:re-?try|try|run|rerun)(?: it)?(?: again)?|again)", re.I)


def stated(text):
    """The stated change, cleaned to one redacted line of at most 120 characters; "" when it says nothing (empty, a placeholder like "none" or
    "same", or too short to name anything)."""
    t = common.redact(" ".join(str(text or "").split()), 120)
    return "" if _NO_CHANGE.fullmatch(t.strip(" .!;:")) or len(re.findall(r"\w", t)) < 6 else t


def needs_change(phase, att_type):
    """True for a run that retries: a fix round, or any attempt after the first (a retry or a tier escalation)."""
    return phase == "fix" or att_type in ("retry", "tier_esc")


def _same(a, b):
    return re.sub(r"\W+", " ", str(a).lower()).strip() == re.sub(r"\W+", " ", str(b).lower()).strip()


def change_problem(project, task, phase, attempt, att_type, changed):
    """None, or the plain-words refusal of a retry whose record states no change: a retry is allowed only when it says what is different this
    time (new diagnostic evidence, a narrowed scope, a different approach, or added context), and the same statement twice is no change.
    Ad-hoc runs and first attempts are exempt. The attempt that is running is left out of the comparison (a fall-through chain shares it)."""
    from . import gates
    if gates.adhoc(project, task) or not needs_change(phase, att_type):
        return None
    text = stated(changed)
    if not text:
        return (f"FAIL: {CHANGE_MARK}: {project}/{task} {phase} attempt {attempt} is a retry and states no change. Pass --changed \"<what is "
                "different this time: new diagnostic evidence, a narrowed scope, a different approach, or added context>\". The same ticket "
                "run again unchanged is how a Task loops.")
    try:
        att, _ = _attempts([c for c in ledger.read(project, task) if c.get("kind", "call") == "call"], skip=(phase, attempt))
    except Exception as ex:
        common.log_error("budget.change_problem", ex)
        return None
    if any(e["changed"] and _same(e["changed"], text) for e in att.values()):
        return (f"FAIL: {CHANGE_MARK}: {project}/{task} {phase} attempt {attempt} repeats the change an earlier attempt already stated "
                f"({text!r}). Say what is different this time, or the Task goes to the product owner.")
    return None


def history(calls, limit=6):
    """The last attempts as plain lines for the escalation call: type, tier, what changed, how it failed."""
    att, _ = _attempts(calls)
    out = []
    for i, e in enumerate(sorted(att.values(), key=lambda e: e["ts"] or ""), 1):
        out.append(f"attempt {i} ({e['type'].replace('tier_esc', 'tier escalation')}, tier {e['tier'] or '?'}): "
                   + (f"changed: {e['changed']}; " if e["changed"] else "no change stated; ")
                   + (f"failed: {e['err']}" if e["err"] else "no check output recorded"))
    return out[-limit:]


def task_history(project, task):
    """history() for a Task, from its ledger. Fail-open: [] when it cannot be read."""
    try:
        return history([c for c in ledger.read(project, task) if c.get("kind", "call") == "call"])
    except Exception as ex:
        common.log_error("budget.task_history", ex)
        return []


def tier_up(project, task, tier, cfg=None):
    """(new_tier, None) for one step to a strictly stronger tier (1 is strongest, 4 weakest), or (None, stop code) when there is none or the
    escalation is not allowed: the stronger tier's own [budget] caps (max_tier_escalations, attempts, cost, minutes, same error) decide, and a
    budget that cannot be read stops (fail closed). cmd_tier, a person's choice, does not come through here."""
    try:
        t = int(tier)
    except (TypeError, ValueError):
        return None, "no_stronger_tier"
    if t <= 1:
        return None, "no_stronger_tier"
    try:
        lim = defaults(common.load_cfg() if cfg is None else cfg, t - 1)
        hit = exhausted(_facts(project, task), lim, "tier_esc")
    except Exception as ex:
        common.log_error("budget.tier_up", ex)
        return None, "config"
    return (None, hit[0]) if hit else (t - 1, None)


def _meta(project, task):
    from . import render
    return render.meta_path(project, task)


def line(project, task, phase, attempt, tier=None):
    """One budget line for the terminal after an attempt ("budget: 2/3 attempts, ..."), or "" when it cannot be made. Fail-open."""
    try:
        rows = ledger.read(project, task)
        m = measure([c for c in rows if c.get("kind", "call") == "call"], [c for c in rows if c.get("kind") == "event"],
                    common.read_json(_meta(project, task), {}))
        return f"budget: {used_text(m, defaults(common.load_cfg(), tier))}"
    except Exception as ex:
        common.log_error("budget.line", ex)
        return ""


# --- C3: the standup line ----------------------------------------------------------------------------------------------------------------

LEVELS = (50, 100)  # the percentages of a budget at which the line is printed
STANDUP = "standup: "  # first words of the line on stderr; the runner copies it to the lane log, like MARK
_OUTCOME = {"pass": "passed", "fail": "failed", "error": "errored", "resumed": "resumed",
            "fallthrough": "moved to another route (quota, rate limit or outage)"}


def _dims(m, lim):
    """(name, used, cap) for every budget. One same-error occurrence is not "used" (a repeat is what the limit counts, as in used_text)."""
    return [("attempts", m["attempts"], lim["max_attempts"]),
            ("same error", m["identical"] if m["identical"] > 1 else 0, lim["max_identical_errors"]),
            ("tier escalations", m["tier_escalations"], lim["max_tier_escalations"]),
            ("infra fall-throughs", m["infra"], lim["max_infra_fallthroughs"]),
            ("minutes", m["minutes"], lim["max_wall_minutes"]),
            ("cost", m["cost"], lim["max_cost_usd"])]


def crossings(before, after, lim):
    """[(budget name, 50 or 100)] for each budget that went from under a line (before) to at or over it (after), the highest line only: a
    jump past both says 100 once. Pure: the caller decides what "before" is, so the same crossing is never printed twice."""
    out = []
    for (name, b, cap), (_, a, _) in zip(_dims(before, lim), _dims(after, lim)):
        hit = [lv for lv in LEVELS if b * 100 < lv * cap <= a * 100]
        if hit:
            out.append((name, max(hit)))
    return out


def latest(rows):
    """The newest ledger row. Stamps have one-second resolution, so a tie goes to the row written later (file order)."""
    return max(((r.get("ts"), i, r) for i, r in enumerate(rows) if r.get("ts")), key=lambda x: (x[0], x[1]), default=(None, 0, None))[2]


def plain_event(row):
    """A ledger row in plain words for the last-event slot: "build attempt 2 failed: test_x · AssertionError: boom". Redacted, at most 140 chars."""
    if not row:
        return ""
    if row.get("kind") == "event":
        text = f"{row.get('role') or row.get('phase') or 'event'}: {row.get('reason') or row.get('outcome') or ''}"
    else:
        out = str(row.get("outcome") or "")
        text = f"{row.get('phase') or '?'} attempt {row.get('attempt') or 1} {_OUTCOME.get(out, out)}"
        tail = row.get("err") or row.get("reason") or ""
        text += f": {tail}" if tail else ""
    return common.redact(" ".join(text.split()), 140)


def standup(task, stage, m, lim, last="", needs_user=False, crossed=()):
    """The one-line standup for a Task: id, stage, budget used, elapsed time, last event, BLOCKED when it waits for the PO, and which lines it
    just crossed. Plain words, no newline."""
    st = f"stage {stage}" if str(stage).isdigit() else str(stage or "?")
    parts = [str(task), st, used_text(m, lim), f"{m['minutes']} min elapsed"]
    if last:
        parts.append("last: " + last)
    if needs_user:
        parts.append("BLOCKED: needs your decision")
    if crossed:
        parts.append("crossed " + ", ".join(f"{p}% of {n}" for n, p in crossed))
    return " · ".join(parts)


def now_line(project, task, cfg=None, tier=None, stage=None, needs_user=False, crossed=()):
    """standup() for a Task from its ledger and meta.json; "" when it cannot be made (fail-open: telemetry never stops work)."""
    try:
        rows = ledger.read(project, task)
        calls, events = [c for c in rows if c.get("kind", "call") == "call"], [c for c in rows if c.get("kind") == "event"]
        m = measure(calls, events, common.read_json(_meta(project, task), {}))
        lim = defaults(common.load_cfg() if cfg is None else cfg, tier)
        return standup(task, stage, m, lim, plain_event(latest(rows)), needs_user, crossed)
    except Exception as ex:
        common.log_error("budget.now_line", ex)
        return ""


def crossed_line(project, task, phase, attempt, tier=None):
    """The standup line for the attempt that has just ended, when it crossed 50% or 100% of a budget (else ""). "Before" is the Task without
    this attempt's rows (measure's skip), so a fall-through chain or a ralph chain crosses a line once. Fail-open."""
    try:
        rows = ledger.read(project, task)
        calls, events = [c for c in rows if c.get("kind", "call") == "call"], [c for c in rows if c.get("kind") == "event"]
        meta = common.read_json(_meta(project, task), {})
        lim = defaults(common.load_cfg(), tier)
        # "Before" is the ledger prefix without this attempt's builder rows (cost and minutes too, not only the attempt counters), and without
        # the events written since it began.
        mine = [c for c in calls if str(c.get("role", "")).startswith("builder") and (c.get("phase"), c.get("attempt")) == (phase, attempt)]
        began = min((c.get("ts") or "" for c in mine), default=None)
        prior_calls = [c for c in calls if not any(c is m for m in mine)]
        prior_events = [e for e in events if began is None or (e.get("ts") or "") < began]
        hit = crossings(measure(prior_calls, prior_events, meta, skip=(phase, attempt)), measure(calls, events, meta), lim)
        return now_line(project, task, tier=tier, stage=note_stage(project, task, phase), crossed=hit) if hit else ""
    except Exception as ex:
        common.log_error("budget.crossed_line", ex)
        return ""


def note_stage(project, task, default=None):
    """The Task note's `stage` (what the board shows), else `default`. Fail-open."""
    try:
        from . import render, vault
        cfg = common.load_cfg()
        path = render.note_path(cfg, project, task)
        stage = vault.read_note(path)[0].get("stage") if path else None
        return stage if stage not in (None, "") else default
    except Exception as ex:
        common.log_error("budget.note_stage", ex)
        return default


def halt(project, task, text):
    """Put a budget stop in the Task note: status blocked, needs_user true (the scheduler stops that Task only), stop_reason po-decision, the
    block under `## Escalation`, and a loop event for the Failures section. Fail-open: a vault that is down does not turn a stop into a run."""
    try:
        from . import tasknote
        cfg = common.load_cfg()
        first = text.splitlines()[0] if text else MARK
        tasknote.update(cfg, project, task, {"status": "blocked", "needs_user": True, "stop_reason": "po-decision",
                                             "blocked_reason": "HARD: " + first[:200]}, "## Escalation", text.splitlines())
        ledger.event("build", "budget", "fail", first[:160], project, task)
    except Exception as ex:
        common.log_error("budget.halt", ex)


def _pct(vals, p):
    """Nearest-rank percentile (p in 0-100) of a non-empty list."""
    s = sorted(vals)
    return s[max(0, math.ceil(p / 100 * len(s)) - 1)]


def calibrate(root):
    """Per-Task and per-tier numbers from a usage ledger tree (`<root>/<project>/<task>.jsonl` + `.meta.json`), for proposals/budget-calibration.md.
    A Task counts when it has a builder row; its tier is the tier of its last builder row. `done` is a proxy, because the Task note's status is
    not in the ledger: meta.json has `ended` and the last builder row passed. Returns {"tasks": [...], "tiers": {tier: {...}}, "skipped": n}."""
    import json, os
    tasks, skipped = [], 0
    for proj in sorted(os.listdir(root)):
        d = os.path.join(root, proj)
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if not fn.endswith(".jsonl"):
                continue
            task = fn[:-len(".jsonl")]
            rows = []
            for line in open(os.path.join(d, fn)):
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
            calls = [r for r in rows if r.get("kind", "call") == "call"]
            events = [r for r in rows if r.get("kind") == "event"]
            builder = sorted((r for r in calls if str(r.get("role", "")).startswith("builder")), key=lambda r: r.get("ts") or "")
            if not builder:
                skipped += 1
                continue
            meta = common.read_json(os.path.join(d, task + ".meta.json"), {})
            m = measure(calls, events, meta)
            tasks.append({"project": proj, "task": task, "tier": _tier_of(builder[-1]), "done": bool(meta.get("ended")) and builder[-1].get("outcome") == "pass",
                          "attempts": m["attempts"], "fallthroughs": m["infra"], "minutes": m["minutes"], "cost": m["cost"]})
    tiers = {}
    for t in sorted({x["tier"] for x in tasks if x["tier"]}):
        mine = [x for x in tasks if x["tier"] == t]
        done = [x for x in mine if x["done"]]
        row = {"tasks": len(mine), "done": len(done), "not_done": len(mine) - len(done)}
        for key in ("attempts", "fallthroughs", "minutes", "cost"):
            row[key] = {"median": _pct([x[key] for x in done], 50), "p90": _pct([x[key] for x in done], 90)} if done else None
        tiers[t] = row
    return {"tasks": tasks, "tiers": tiers, "skipped": skipped}


def from_stderr(err):
    """The stop block a bin/build run printed, or "" (the runner reads it from the log)."""
    i = str(err).find(MARK)
    return str(err)[i:].strip() if i >= 0 else ""
