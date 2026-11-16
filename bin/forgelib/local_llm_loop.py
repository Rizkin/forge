"""The improvement loop for the local chores (requirement E10, design 4.9). Standard library only.

    Loop().tick()        what `bin/llm-loop tick` runs: fill truth, auto-rollback, advance shadow runs, start the reviews that are due
    Loop().review_fast() Haiku 5.5 reads the last 25 decisions; per chore at most one prompt patch and 1 to 2 examples
    Loop().review_deep() Opus 5.5 overhauls the prompts (every 1000 decisions, on demand, or early at a 20% check-failure rate)
    Loop().rollback(...) one chore back to its previous version, or to a named one

A candidate version goes live only if, on the chore's test set, it scores at least what the active version scores and passes every
case the active version passes (local_llm_evals.promotable). A deep candidate then also runs in shadow on the chore's next 50 decisions
and is promoted only if its check-pass rate is not lower than the active one's. A promoted version whose live check-pass rate over its
first 50 decisions is more than 10 points below its predecessor's is rolled back at once. Nobody is asked anything.

Everything lives under $FORGE_STATE_DIR (local_llm/, proposals/); no Forge file is ever written. Harness recommendations from Opus go to
$FORGE_STATE_DIR/proposals/local-llm-<ts>.md and wait for a normal Forge change. The pool of test cases takes truth from code or Opus
only: nothing Haiku says can enter it. When `claude` fails or the quota is out, the review is marked pending (one per kind) and retried
after 900 s, then every 3600 s; the chores keep running on the active version meanwhile.
"""
import contextlib, fcntl, json, os, time
from datetime import datetime, timezone

from . import common, events, ledger, local_llm, local_llm_evals as ev, local_llm_versions as ver

CHORES = ("error_label", "quota_reset", "status_line", "lessons_draft")   # the wired chores; task_note_status was dropped (D18)
FAST_EVERY, DEEP_EVERY = 25, 1000
EARLY_RATE, EARLY_WINDOW = 0.20, 100
SHADOW_N, ROLLBACK_N, ROLLBACK_DROP = 50, 50, 0.10
BACKOFF = (900, 3600)
PATCH_LINES, SYSTEM_MAX = 10, 4000
SHOW = {"input": 700, "output": 500}
HISTORY_KEPT = 20


def state_dir():
    d = os.path.join(local_llm._state_root(), "local_llm", "loop")
    if common.in_git_worktree(d):
        raise PermissionError("the loop refuses to write inside a git worktree")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def reviews_path():
    return os.path.join(local_llm._state_root(), "local_llm", "reviews.jsonl")


def proposals_dir():
    return os.path.join(local_llm._state_root(), "proposals")


def _read_json(path, default):
    try:
        with open(path) as f:
            obj = json.load(f)
        return obj if isinstance(obj, type(default)) else default
    except (OSError, ValueError):
        return default


def _write_json(path, obj):
    local_llm._write_private(path, json.dumps(obj, indent=1))


def claude_ask(model, prompt, timeout):
    """`claude -p --model <model> --output-format json --tools ""` on the subscription, the prompt on stdin. (exit code, text)."""
    rc, out, err = common.sh(["claude", "-p", "--model", model, "--output-format", "json", "--tools", ""], timeout=timeout,
                             env=common.tier1_env(), input=prompt)
    text = ledger.text_of("cli:claude", out) if rc == 0 else ""
    return (rc, text) if text and text.strip() else (rc or 1, "")


def pass_rate(rows):
    return sum(1 for r in rows if (r.get("check") or {}).get("result") == "pass") / len(rows) if rows else None


# ---- validation of what Haiku and Opus send back

def _lines(s):
    return len([l for l in s.splitlines() if l.strip()])


def clean_patch(system, patch):
    """(new system text, None) or (None, why not). A patch is {"append": text, "replace": [{"old", "new"}]}: at most 10 changed lines."""
    if not isinstance(patch, dict) or not patch:
        return None, "no patch"
    append, repl = patch.get("append") or "", patch.get("replace") or []
    if not isinstance(append, str) or not isinstance(repl, list):
        return None, "patch has the wrong shape"
    changed, text = _lines(append), system
    for r in repl:
        if not isinstance(r, dict) or not isinstance(r.get("old"), str) or not isinstance(r.get("new"), str) or not r["old"].strip():
            return None, "a replacement has the wrong shape"
        if text.count(r["old"]) != 1:
            return None, "a replacement's old text is not in the prompt exactly once"
        changed += _lines(r["old"]) + _lines(r["new"])
        text = text.replace(r["old"], r["new"])
    if append.strip():
        text = text.rstrip() + "\n" + append.strip()
    if changed > PATCH_LINES:
        return None, f"patch is {changed} lines, the limit is {PATCH_LINES}"
    if text == system:
        return None, "patch changes nothing"
    if len(text) > SYSTEM_MAX:
        return None, "the prompt would be too long"
    return text, None


def clean_examples(chore, items, limit):
    """The valid few-shot examples (input and output text, the output accepted by the chore's own check), at most `limit`."""
    out = []
    for e in items if isinstance(items, list) else []:
        if (isinstance(e, dict) and isinstance(e.get("input"), str) and isinstance(e.get("output"), str) and e["input"].strip()
                and len(e["input"]) <= 1500 and len(e["output"]) <= 800 and ev.check_ok(chore, e["input"], e["output"])):
            out.append({"input": e["input"], "output": e["output"]})
    return out[:limit]


def schema_compatible(base, new):
    """A redesigned schema may reword, but the callers read fixed keys: the same properties and required list, or it is ignored."""
    if base is None or new is None:
        return base is None and new is None
    if not isinstance(base, dict) or not isinstance(new, dict):
        return False
    return (set((base.get("properties") or {})) == set((new.get("properties") or {}))
            and set(base.get("required") or []) == set(new.get("required") or []) and base.get("type") == new.get("type"))


def verdict_case(chore, expect):
    """(expect, match) for an Opus verdict that can become a test case, or None. Only chores with a single right answer qualify."""
    if chore == "error_label" and expect in events.ERROR_CLASSES:
        return expect, "enum"
    if chore == "quota_reset" and (expect is None or (isinstance(expect, str) and local_llm.HH_MM.match(expect))):
        return {"reset": expect}, "parse"
    return None


class Loop:
    def __init__(self, cfg=None, claude=None, ask=None, now=None):
        self.cfg = cfg
        self.s = local_llm.settings(cfg)
        self.claude = claude or claude_ask
        self._ask = ask
        self.now = now or time.time

    # ---- plumbing

    def iso(self):
        return common.iso(datetime.fromtimestamp(self.now(), timezone.utc))

    def ask(self, rec, text):
        """The raw answer of version `rec` to `text`, or None when the local model did not answer."""
        if self._ask:
            return self._ask(rec, text)
        stored = {"system": rec["system"], "examples": rec.get("examples") or [], "schema": rec.get("schema"), "version": rec["version"]}
        for _ in range(2):  # one slow free-text answer can hit the call timeout; a second try keeps a whole evaluation from being thrown away
            out = local_llm._ask_local(self.s, text, rec.get("schema"), None, stored)
            if out.reached:
                return out.raw
        return None

    @contextlib.contextmanager
    def lock(self, wait=False):
        """Only one loop process works at a time; a second one that cannot get the lock does nothing."""
        fd = os.open(os.path.join(state_dir(), "loop.lock"), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except OSError:
                yield False
                return
            yield True
        finally:
            os.close(fd)

    def cursor(self):
        c = _read_json(os.path.join(state_dir(), "cursor.json"), {})
        return {"fast_at": int(c.get("fast_at", 0) or 0), "deep_at": int(c.get("deep_at", 0) or 0)}

    def set_cursor(self, **kw):
        c = self.cursor()
        c.update(kw)
        _write_json(os.path.join(state_dir(), "cursor.json"), c)

    def pending(self, kind):
        return _read_json(os.path.join(state_dir(), f"pending-{kind}.json"), {}) or None

    def clear_pending(self, kind):
        with contextlib.suppress(OSError):
            os.remove(os.path.join(state_dir(), f"pending-{kind}.json"))

    def shadow_path(self, chore):
        return os.path.join(state_dir(), f"shadow-{chore}.json")

    def shadows(self):
        return {c: s for c in CHORES for s in [_read_json(self.shadow_path(c), {})] if s}

    def record(self, row):
        row = {"ts": self.iso(), **row}
        lock = local_llm._locked()
        try:
            fd = os.open(reviews_path(), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a") as f:
                f.write(json.dumps(row, separators=(",", ":")) + "\n")
            os.chmod(reviews_path(), 0o600)
        finally:
            os.close(lock)
        return row

    def reviews(self, limit=HISTORY_KEPT):
        rows = []
        try:
            with open(reviews_path()) as f:
                for line in f:
                    with contextlib.suppress(ValueError):
                        rows.append(json.loads(line))
        except OSError:
            pass
        return rows[-limit:]

    # ---- truth and the test pool

    def truth_pass(self):
        """Fill `truth` where code can know the answer (a status line must name its Task and stage, read from the logged input), then
        feed the pool from every row whose truth came from code or Opus. Haiku's scores never reach either."""
        def fill(rows):
            n = 0
            for r in rows:
                if r.get("truth") is None and r.get("chore") == "status_line" and isinstance(r.get("input"), str):
                    ctx = ev.derive_ctx("status_line", r["input"])
                    if len(ctx) == 2:
                        r["truth"] = {"source": "code", "match": "rule", "expect": ctx}
                        n += 1
            return n
        if any(r.get("truth") is None and r.get("chore") == "status_line" for r in local_llm.read_decisions()):
            local_llm.update_decisions(fill)
        added = 0
        for r in local_llm.read_decisions():
            t = r.get("truth")
            if isinstance(t, dict) and t.get("source") in ev.POOL_SOURCES and r.get("chore") in CHORES and isinstance(r.get("input"), str):
                with contextlib.suppress(ValueError):
                    added += bool(ev.add_pool(r["chore"], r["input"], t.get("expect"), t.get("match"), t["source"]))
        return added

    # ---- scoring a version

    def evaluate(self, chore, cand_n, active_n):
        """(promotable, why, candidate score, active score). Raises ev.Unreached when the local model does not answer."""
        cases = ev.cases(chore)
        if not cases:
            return False, "no test cases", None, None
        cand, act = ver.read(chore, cand_n), ver.read_or_seed(chore, active_n)
        s_act = ev.score(chore, lambda t: self.ask(act, t), cases)
        s_cand = ev.score(chore, lambda t: self.ask(cand, t), cases)
        ok, why = ev.promotable(s_cand, s_act)
        return ok, why, s_cand, s_act

    def _scores(self, s_cand, s_act):
        return {"passed": s_cand["passed"], "total": s_cand["total"], "active_passed": s_act["passed"], "at": self.iso()}

    def try_candidate(self, chore, cand_n, shadow):
        """Test-set rule, then promote (fast) or start a shadow run (deep). The outcome for the review record."""
        active_n = ver.active(chore)["version"]
        try:
            ok, why, s_cand, s_act = self.evaluate(chore, cand_n, active_n)
        except ev.Unreached:
            ver.set_status(chore, cand_n, "discarded", reason="local model unreachable")
            return {"candidate": cand_n, "outcome": "error", "reason": "local model unreachable"}
        out = {"candidate": cand_n, "reason": why}
        if s_cand:
            out.update({"cand": f"{s_cand['passed']}/{s_cand['total']}", "active": f"{s_act['passed']}/{s_act['total']}"})
        scores = self._scores(s_cand, s_act) if s_cand else None
        if not ok:
            ver.set_status(chore, cand_n, "discarded", reason=why, scores=scores)
            out["outcome"] = "discarded"
        elif shadow:
            ver.set_status(chore, cand_n, "shadow", scores=scores)
            _write_json(self.shadow_path(chore), {"candidate": cand_n, "base": active_n, "last_seq": local_llm.counter(), "seen": 0,
                                                  "cand_pass": 0, "active_pass": 0, "target": SHADOW_N, "started": self.iso()})
            out["outcome"] = "shadow"
        else:
            ver.promote(chore, cand_n, seq=local_llm.counter(), scores=scores)
            out["outcome"] = "promoted"
        return out

    # ---- fast review (Haiku)

    def fast_prompt(self, rows):
        parts = ["You review the answers a small local model gave to small text chores. Be concrete and short. Reply with JSON only.\n"]
        for c in sorted({r.get("chore") for r in rows} & set(CHORES)):
            rec = ver.read_or_seed(c, ver.active(c)["version"])
            parts.append(f"CHORE {c} (active prompt v{rec['version']}):\n{rec['system']}\nExamples in the prompt: {len(rec.get('examples') or [])}\n")
        parts.append("DECISIONS (seq, chore, prompt version, check result, input, output):")
        for r in rows:
            chk = r.get("check") or {}
            parts.append(f"#{r.get('seq')} {r.get('chore')} {r.get('prompt_version')} check={chk.get('result')}/{chk.get('rule')}\n"
                         f"input: {str(r.get('input'))[:SHOW['input']]}\noutput: {str(r.get('output'))[:SHOW['output']]}")
        parts.append(
            'Answer with one JSON object: {"scores": [{"seq": <int>, "score": <0 wrong to 5 perfect>}], "fixes": ["<short concrete fix>"], '
            '"chores": {"<chore>": {"examples": [{"input": "<as in the decisions>", "output": "<the right answer, in the chore\'s own format>"}], '
            '"patch": {"append": "<at most a few lines to add to the prompt>", "replace": [{"old": "<text that occurs once>", "new": "<text>"}]}}}}. '
            f"Give at most 2 examples and one patch per chore, a patch changes at most {PATCH_LINES} lines, and leave a chore out when nothing needs changing.")
        return "\n".join(parts)

    def review_fast(self, trigger="manual"):
        rows = local_llm.read_decisions()[-FAST_EVERY:]
        n = local_llm.counter()
        if not rows:
            return self.record({"kind": "fast", "trigger": trigger, "status": "skipped", "n": n, "reason": "no decisions yet"})
        rc, text = self.claude("haiku", self.fast_prompt(rows), 300)
        if rc != 0 or not text:
            return self.defer("fast", trigger, n, f"claude failed (exit {rc})")
        self.clear_pending("fast")
        self.set_cursor(fast_at=n)
        obj = local_llm._json_in(text)
        base = {"kind": "fast", "trigger": trigger, "n": n, "range": [rows[0].get("seq"), rows[-1].get("seq")], "model": "haiku"}
        if not isinstance(obj, dict):
            return self.record({**base, "status": "invalid", "reason": "the reply was not a JSON object"})
        scores = [s["score"] for s in obj.get("scores") or [] if isinstance(s, dict) and isinstance(s.get("score"), (int, float))
                  and not isinstance(s["score"], bool) and 0 <= s["score"] <= 5]
        fixes = [common.redact(f, 200) for f in (obj.get("fixes") or [])[:8] if isinstance(f, str)]
        chores = {}
        for chore, want in (obj.get("chores") or {}).items() if isinstance(obj.get("chores"), dict) else []:
            if chore not in CHORES or not isinstance(want, dict):
                continue
            chores[chore] = self.fast_chore(chore, want)
        return self.record({**base, "status": "done", "mean_score": round(sum(scores) / len(scores), 2) if scores else None, "fixes": fixes,
                            "chores": chores})

    def fast_chore(self, chore, want):
        if os.path.exists(self.shadow_path(chore)):
            return {"outcome": "held", "reason": "a deep candidate is running in shadow"}
        base = ver.read_or_seed(chore, ver.active(chore)["version"])
        system, why = clean_patch(base["system"], want.get("patch")) if want.get("patch") else (None, None)
        examples = clean_examples(chore, want.get("examples"), 2)
        if system is None and not examples:
            return {"outcome": "none", "reason": why or "nothing to try"}
        n = ver.create(chore, base["version"], system=system, examples=(base.get("examples") or []) + examples if examples else None,
                       schema=None, source="fast", note="; ".join(filter(None, [why and f"patch refused: {why}", f"{len(examples)} example(s)"])))
        return self.try_candidate(chore, n, shadow=False)

    # ---- deep overhaul (Opus)

    def deep_prompt(self, rows):
        failed = [r for r in rows if (r.get("check") or {}).get("result") != "pass"]
        sample = (failed + [r for r in rows if r not in failed])[:200]
        parts = ["You overhaul the prompts of a small local model that does small text chores. Find root causes, not symptoms. Reply with JSON only.\n"]
        for c in CHORES:
            rec = ver.read_or_seed(c, ver.active(c)["version"])
            parts.append(f"CHORE {c} (active v{rec['version']})\nSYSTEM:\n{rec['system']}\nSCHEMA: {json.dumps(rec.get('schema'))}\n"
                         f"EXAMPLES: {json.dumps(rec.get('examples') or [])[:1500]}\n"
                         f"TEST SET: {len(ev.cases(c))} cases (the candidate must pass every case the active version passes)\n")
        parts.append("RECENT REVIEWS:\n" + json.dumps([{k: r.get(k) for k in ("kind", "status", "fixes", "chores")} for r in self.reviews(10)])[:4000])
        parts.append("\nDECISIONS (failures first): seq, chore, version, check, input, output")
        for r in sample:
            chk = r.get("check") or {}
            parts.append(f"#{r.get('seq')} {r.get('chore')} {r.get('prompt_version')} check={chk.get('result')}/{chk.get('rule')}\n"
                         f"input: {str(r.get('input'))[:SHOW['input']]}\noutput: {str(r.get('output'))[:SHOW['output']]}")
        parts.append(
            'Answer with one JSON object: {"root_cause": "<short>", "chores": {"<chore>": {"system": "<the full redesigned prompt>", "schema": <same '
            'properties and required keys as before, or null for a text chore>, "examples": [{"input": "...", "output": "..."}]}}, '
            '"verdicts": [{"seq": <int>, "expect": "<the right answer: an error class for error_label, HH:MM or null for quota_reset>"}], '
            '"recommendations": ["<a change to Forge code, wiring, chores or the model, for a human to decide>"]}. '
            "Leave a chore out when its prompt is fine. At most 6 examples per chore.")
        return "\n".join(parts)

    def review_deep(self, trigger="manual"):
        rows = local_llm.read_decisions()
        n = local_llm.counter()
        if not rows:
            return self.record({"kind": "deep", "trigger": trigger, "status": "skipped", "n": n, "reason": "no decisions yet"})
        rc, text = self.claude("opus", self.deep_prompt(rows), 1800)
        if rc != 0 or not text:
            return self.defer("deep", trigger, n, f"claude failed (exit {rc})")
        self.clear_pending("deep")
        self.set_cursor(deep_at=n)
        obj = local_llm._json_in(text)
        base = {"kind": "deep", "trigger": trigger, "n": n, "model": "opus"}
        if not isinstance(obj, dict):
            return self.record({**base, "status": "invalid", "reason": "the reply was not a JSON object"})
        verdicts = self.take_verdicts(obj.get("verdicts"))
        chores = {}
        for chore, want in obj.get("chores").items() if isinstance(obj.get("chores"), dict) else []:
            if chore in CHORES and isinstance(want, dict):
                chores[chore] = self.deep_chore(chore, want)
        proposal = self.write_proposal(obj)
        return self.record({**base, "status": "done", "root_cause": common.redact(str(obj.get("root_cause") or ""), 400), "verdicts": verdicts,
                            "chores": chores, "proposal": proposal})

    def take_verdicts(self, items):
        """Opus verdicts become truth on the logged rows and cases in the pool. Returns how many were taken."""
        by_seq = {r.get("seq"): r for r in local_llm.read_decisions()}
        taken = {}
        for v in items if isinstance(items, list) else []:
            if not isinstance(v, dict) or v.get("seq") not in by_seq:
                continue
            row = by_seq[v["seq"]]
            vc = verdict_case(row.get("chore"), v.get("expect"))
            if vc and isinstance(row.get("input"), str):
                taken[v["seq"]] = (row["chore"], row["input"], vc)
        if taken:
            def fill(rows):
                n = 0
                for r in rows:
                    if r.get("seq") in taken and r.get("truth") is None:
                        r["truth"] = {"source": "opus", "expect": taken[r["seq"]][2][0], "match": taken[r["seq"]][2][1]}
                        n += 1
                return n
            local_llm.update_decisions(fill)
            for chore, text, (expect, match) in taken.values():
                with contextlib.suppress(ValueError):
                    ev.add_pool(chore, text, expect, match, "opus")
        return len(taken)

    def deep_chore(self, chore, want):
        if os.path.exists(self.shadow_path(chore)):
            return {"outcome": "held", "reason": "a candidate is already running in shadow"}
        base = ver.read_or_seed(chore, ver.active(chore)["version"])
        system = want.get("system") if isinstance(want.get("system"), str) and want["system"].strip() and len(want["system"]) <= SYSTEM_MAX else None
        schema = want.get("schema") if schema_compatible(base.get("schema"), want.get("schema")) else None
        examples = clean_examples(chore, want.get("examples"), local_llm.MAX_EXAMPLES) if want.get("examples") else None
        if system is None and not examples and schema is None:
            return {"outcome": "none", "reason": "nothing usable in the redesign"}
        n = ver.create(chore, base["version"], system=system, examples=examples or None, schema=schema, source="deep", note="Opus overhaul")
        return self.try_candidate(chore, n, shadow=True)

    def write_proposal(self, obj):
        recs = [common.redact(r, 500) for r in (obj.get("recommendations") or [])[:12] if isinstance(r, str) and r.strip()]
        if not recs:
            return None
        d = proposals_dir()
        if common.in_git_worktree(d):
            raise PermissionError("proposals refuse to be written inside a git worktree")
        os.makedirs(d, mode=0o700, exist_ok=True)
        stamp = datetime.fromtimestamp(self.now(), timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        name, i = f"local-llm-{stamp}.md", 1
        while os.path.exists(os.path.join(d, name)):
            i += 1
            name = f"local-llm-{stamp}-{i}.md"
        body = ("# Local model: harness recommendations\n\nFrom the Opus deep review of " + stamp + ". Nothing here was applied; each line is a "
                "change to Forge code or wiring for a normal Forge change.\n\n## Root cause\n\n" + common.redact(str(obj.get("root_cause") or "not given"), 800)
                + "\n\n## Recommendations\n\n" + "\n".join(f"- {r}" for r in recs) + "\n")
        local_llm._write_private(os.path.join(d, name), body)
        return name

    # ---- deferral

    def defer(self, kind, trigger, n, reason):
        p = self.pending(kind) or {"since": self.iso(), "tries": 0}
        p["tries"] += 1
        delay = BACKOFF[0] if p["tries"] == 1 else BACKOFF[1]
        p.update({"next_at": self.now() + delay, "reason": reason, "kind": kind})
        _write_json(os.path.join(state_dir(), f"pending-{kind}.json"), p)
        return self.record({"kind": kind, "trigger": trigger, "status": "deferred", "n": n, "reason": reason, "retry_in_s": delay, "tries": p["tries"]})

    # ---- shadow runs

    def advance_shadows(self):
        done = []
        rows = local_llm.read_decisions()
        for chore, sh in self.shadows().items():
            cand = ver.read(chore, sh["candidate"])
            if cand is None or ver.active(chore)["version"] != sh["base"]:
                self.end_shadow(chore, sh, "discarded", "the active version changed, so the comparison is void")
                done.append(chore)
                continue
            for r in rows:
                if sh["seen"] >= sh["target"]:
                    break
                if r.get("chore") != chore or not isinstance(r.get("seq"), int) or r["seq"] <= sh["last_seq"]:
                    continue
                if r.get("prompt_version") != f"v{sh['base']}" or not isinstance(r.get("input"), str):
                    sh["last_seq"] = r["seq"]
                    continue
                raw = self.ask(cand, r["input"])
                if raw is None:
                    break  # the local model is down: try again on a later tick
                sh["last_seq"] = r["seq"]
                sh["seen"] += 1
                sh["active_pass"] += (r.get("check") or {}).get("result") == "pass"
                sh["cand_pass"] += bool(ev.check_ok(chore, r["input"], raw))
            if sh["seen"] >= sh["target"]:
                self.finish_shadow(chore, sh)
                done.append(chore)
            else:
                _write_json(self.shadow_path(chore), sh)
        return done

    def finish_shadow(self, chore, sh):
        a, c = sh["active_pass"] / sh["seen"], sh["cand_pass"] / sh["seen"]
        detail = f"candidate {sh['cand_pass']}/{sh['seen']}, active {sh['active_pass']}/{sh['seen']}"
        if c >= a:
            ver.promote(chore, sh["candidate"], seq=local_llm.counter(), scores={"shadow": detail, "at": self.iso()}, note="promoted after shadow")
            self.end_shadow(chore, sh, "promoted", detail)
        else:
            ver.set_status(chore, sh["candidate"], "discarded", reason="lower check-pass rate in shadow: " + detail)
            self.end_shadow(chore, sh, "discarded", "lower check-pass rate in shadow: " + detail)

    def end_shadow(self, chore, sh, outcome, reason):
        with contextlib.suppress(OSError):
            os.remove(self.shadow_path(chore))
        if outcome == "discarded" and ver.read(chore, sh["candidate"]) and ver.read(chore, sh["candidate"]).get("status") == "shadow":
            ver.set_status(chore, sh["candidate"], "discarded", reason=reason)
        self.record({"kind": "shadow", "status": "done", "chores": {chore: {"candidate": sh["candidate"], "outcome": outcome, "reason": reason}}})

    # ---- rollback

    def check_rollback(self):
        """A promoted version whose first 50 live decisions pass more than 10 points less often than its predecessor's last 50 is undone."""
        rows, out = local_llm.read_decisions(), []
        for chore in CHORES:
            a = ver.active(chore)
            if a.get("rb_checked") or not isinstance(a.get("previous"), int):
                continue
            mine = [r for r in rows if r.get("chore") == chore and r.get("prompt_version") == f"v{a['version']}"]
            if len(mine) < ROLLBACK_N:
                continue
            before = [r for r in rows if r.get("chore") == chore and r.get("prompt_version") == f"v{a['previous']}"][-ROLLBACK_N:]
            cur, prev = pass_rate(mine[:ROLLBACK_N]), pass_rate(before)
            if prev is None or (prev - cur) * 100 <= ROLLBACK_DROP * 100 + 1e-9:
                ver.mark_checked(chore)
                continue
            frm, to = ver.rollback(chore)
            self.drop_shadow(chore, "rolled back")
            out.append(chore)
            self.record({"kind": "rollback", "by": "auto", "status": "done",
                         "chores": {chore: {"from": frm, "to": to, "reason": f"check-pass {cur:.0%} over its first {ROLLBACK_N} decisions vs {prev:.0%} before"}}})
        return out

    def drop_shadow(self, chore, why):
        sh = _read_json(self.shadow_path(chore), {})
        if sh:
            self.end_shadow(chore, sh, "discarded", f"{why}; the comparison is void")

    def rollback(self, chore, to=None, by="cli"):
        if chore not in CHORES:
            raise ValueError(f"unknown chore {chore!r}")
        frm, target = ver.rollback(chore, to)
        self.drop_shadow(chore, "version rolled back")
        self.record({"kind": "rollback", "by": by, "status": "done", "chores": {chore: {"from": frm, "to": target, "reason": f"by {by}"}}})
        return frm, target

    # ---- what is due

    def early_trigger(self, rows=None):
        """The chore whose last 100 decisions failed their check more than 20% of the time, if any."""
        rows = local_llm.read_decisions() if rows is None else rows
        for chore in CHORES:
            last = [r for r in rows if r.get("chore") == chore][-EARLY_WINDOW:]
            if len(last) >= EARLY_WINDOW and 1 - pass_rate(last) > EARLY_RATE + 1e-9:
                return chore
        return None

    def due(self, kind):
        """The trigger name when a review of this kind should start now, else None."""
        n, c = local_llm.counter(), self.cursor()
        if kind == "fast":
            return "counter" if n // FAST_EVERY > c["fast_at"] // FAST_EVERY else None
        if n // DEEP_EVERY > c["deep_at"] // DEEP_EVERY:
            return "counter"
        if n - c["deep_at"] >= EARLY_WINDOW and self.early_trigger():
            return "early"
        return None

    def tick(self):
        """One pass. Returns what it did (names only). Safe to start often: a second process while one works does nothing."""
        did = {"ran": []}
        if not self.s.get("enabled"):
            return {"skipped": "the local route is off"}
        with self.lock() as got:
            if not got:
                return {"skipped": "another loop pass is running"}
            for name, step in (("truth", self.truth_pass), ("rollback", self.check_rollback), ("shadow", self.advance_shadows)):
                try:
                    r = step()
                    if r:
                        did[name] = r
                except Exception as ex:
                    common.log_error(f"llm-loop {name}", ex)
            for kind in ("deep", "fast"):
                try:
                    p = self.pending(kind)
                    trigger = ("retry" if self.now() >= p.get("next_at", 0) else None) if p else self.due(kind)
                    if trigger:
                        res = self.review_deep(trigger) if kind == "deep" else self.review_fast(trigger)
                        did["ran"].append({"kind": kind, "trigger": trigger, "status": res.get("status")})
                except Exception as ex:
                    common.log_error(f"llm-loop {kind}", ex)
        return did

    # ---- status, for `llm-loop status` and the panel

    def route_state(self):
        """on: the server answers and the model is pulled. fallback: enabled, but chores fall back to Haiku. off: [local_llm] is off."""
        if not self.s.get("enabled"):
            return {"state": "off", "detail": "[local_llm] is off or missing"}
        try:
            tags = local_llm._get_json(self.s["url"] + "/api/tags", 1.5)
            names = {m.get("name") for m in tags.get("models", []) if isinstance(m, dict)}
        except Exception:
            return {"state": "fallback", "detail": "the local server does not answer; chores use Haiku"}
        if self.s["model"] not in names and self.s["model"] + ":latest" not in names:
            return {"state": "fallback", "detail": f"model {self.s['model']} is not pulled"}
        return {"state": "on", "detail": f"{self.s['model']} answers"}

    def status(self, probe=True):
        rows = local_llm.read_decisions()
        n, c = local_llm.counter(), self.cursor()
        chores = {}
        for chore in CHORES:
            act = ver.active(chore)
            versions = []
            for rec in ver.listing(chore):
                mine = [r for r in rows if r.get("chore") == chore and r.get("prompt_version") == f"v{rec['version']}"]
                versions.append({"version": rec["version"], "status": "active" if rec["version"] == act["version"] else rec.get("status"),
                                 "source": rec.get("source"), "parent": rec.get("parent"), "reason": rec.get("reason"), "created": rec.get("created"),
                                 "decisions": len(mine), "pass_rate": pass_rate(mine), "scores": rec.get("scores")})
            last = [r for r in rows if r.get("chore") == chore][-EARLY_WINDOW:]
            chores[chore] = {"active": act["version"], "previous": act.get("previous"), "versions": versions, "decisions": len([r for r in rows if r.get("chore") == chore]),
                             "recent_pass_rate": pass_rate(last), "cases": len(ev.cases(chore))}
        proposals = []
        with contextlib.suppress(OSError):
            for name in sorted(os.listdir(proposals_dir()), reverse=True):
                if name.startswith("local-llm-") and name.endswith(".md"):
                    with open(os.path.join(proposals_dir(), name)) as f:
                        proposals.append({"name": name, "summary": f.read(700)})
        return {"route": self.route_state() if probe else None, "decisions": n, "since_fast": n - c["fast_at"],
                "next_fast_at": (n // FAST_EVERY + 1) * FAST_EVERY, "next_deep_at": (n // DEEP_EVERY + 1) * DEEP_EVERY,
                "pending": {k: self.pending(k) for k in ("fast", "deep") if self.pending(k)}, "chores": chores, "reviews": list(reversed(self.reviews())),
                "shadows": self.shadows(), "proposals": proposals[:10]}
