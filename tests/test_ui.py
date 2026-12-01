import atexit, shutil
import hashlib, http.client, json, os, signal, socket, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.realpath(os.path.join(HERE, "..", "bin"))
sys.path.insert(0, BIN)
from forgelib import events, uidata, uiroles, uiserver, uispool  # noqa: E402

TMP = tempfile.mkdtemp(prefix="forge-ui-test-")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)  # the suite left about 30 MB behind per run
NOW = 1_800_000_000.0
PROOF_ROLES = os.path.expanduser("~/forge-v2-proof/vault/Forge/ai-agents-compendium/Roles.md")
MARKERS = ["SECRET BODY MARKER", "SECRET_BRIEF", "SECRET_WT", "SECRET_CMD", "SECRET NOTE TEXT", "SECRET REASON TEXT", "SECRET_PROMPT"]


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def task_note(tid, title, status="todo", tier=2, story="Story-S1", blocked_by=(), roles=(), skills=(), verify=(), extra=""):
    q = lambda xs: "[" + ", ".join(f'"{x}"' for x in xs) + "]"  # noqa: E731
    return (f"---\ntype: task\nstatus: {status}\nstage: 4\ntier: {tier}\nstory: \"[[{story}]]\"\nepic: \"[[Epic-E1]]\"\nproject: proj\npr:\n"
            f"blocked_by: [{', '.join(blocked_by)}]\nroles: {q(roles)}\nskills: {q(skills)}\nverify_skills: {q(verify)}\nupdated: 2026-11-14\n"
            f"tokens_total: 1234\ncost_usd: 1.5\nattempts: 2\n{extra}---\n# {tid}: {title}\n\nSECRET BODY MARKER for {tid}\n")


ROLES_MD = """---
type: roles
project: proj
---
# Roles and skills: proj

Written at Stage 2. Keys and labels only.
Labels: EXACT written for this role.

## R1
- **Why this project needs it:** why one
- **Owns:** src/a
- **Covers (Task ids):** C-01, C-02
- **Nearest catalog role:** row 12, Architecture and Engineering, Related published workflows selected (Nearest One)

| Skill key | Repo | Commit | Match | What it does not cover |
|---|---|---|---|---|
| `o/r:skills/k1` | o/r | abc1234 | RELATED | misses x |
| (none) | | | GAP | nothing for y |

## R2
- **Why this project needs it:** why two
- **Owns:** src/b
- **Covers (Task ids):** C-05
- **Nearest catalog role:** row 99, Other, Broad fallback; specialist gap (Nearest Two)

| Skill key | Repo | Commit | Match | What it does not cover |
|---|---|---|---|---|
| (none) | | | GAP | nothing |

## Verifier skill
Every Task: `o/r:skills/v1` (code review lens).

## Pending (notes were busy when this was written)
- C-09: doing. Planned: roles R1.
"""


def rec(typ, name, sid, ts, task, parent=None, attrs=None, trace="a" * 32, **extra):
    return dict({"v": 1, "type": typ, "ts": ts, "trace_id": trace, "span_id": sid, "parent_id": parent, "name": name, "project": "proj", "task": task,
                 "attrs": attrs or {}}, **extra)


def spool(state, task, recs):
    p = os.path.join(state, "events", "proj", task + ".jsonl")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")


def make_store(root):
    store = os.path.join(root, "skillstore")
    entries = {}
    for key, text, tamper in (("o/r:skills/k1", "---\nname: k1\ndescription: d\n---\n# K1\n\nFirst paragraph of k1.\nStill the first.\n\nSecond paragraph.\n", False),
                              ("o/r:skills/v1", "# V1\n\nVerifier guidance.\n", True)):
        rel = "files/" + key.replace("/", "__").replace(":", "__") + "/SKILL.md"
        put(os.path.join(store, rel), text if not tamper else text + "tampered after hashing\n")
        entries[key] = {"name": key.split("/")[-1], "description": "d", "repository": "o/r", "commit": "abc1234", "license": "MIT", "words": 10,
                        "sha256": hashlib.sha256(text.encode()).hexdigest(), "url": "u", "file": rel, "references": []}
    put(os.path.join(store, "index.json"), json.dumps({"skills": entries, "roles": [], "synced_at": "x", "master": "x"}))
    return store


class Fixture:
    def __init__(self):
        self.root = tempfile.mkdtemp(dir=TMP)
        self.state = os.path.join(self.root, "state")
        self.vault = os.path.join(self.root, "vault")
        self.cfg = {"vault": {"path": self.vault, "forge_dir": "Forge"}}
        self.config_file = os.path.join(self.root, "config.toml")
        put(self.config_file, f'[vault]\npath = "{self.vault}"\nforge_dir = "Forge"\n[phoenix]\nport = 6006\n')
        d = os.path.join(self.vault, "Forge", "proj")
        put(os.path.join(d, "Epic-E1.md"), "---\ntype: epic\nstatus: todo\nproject: proj\nshape: skipped\n---\n# Epic E1: Everything\n\nSECRET BODY MARKER\n")
        put(os.path.join(d, "Story-S1.md"), "---\ntype: story\nstatus: todo\nproject: proj\nepic: \"[[Epic-E1]]\"\n---\n# Story: One\n\nSECRET BODY MARKER\n")
        put(os.path.join(d, "Story-S2.md"), "---\ntype: story\nstatus: todo\nproject: proj\nepic: \"[[Epic-E1]]\"\n---\n# Story: Two\n")
        t = lambda *a, **k: put(os.path.join(d, "tasks", f"{a[0]}-x.md"), task_note(*a, **k))  # noqa: E731
        k1, k9 = "o/r:skills/k1", "o/r:skills/k9"
        t("C-01", "First", "done", roles=["R1"], skills=[k1], verify=["o/r:skills/v1"])
        t("C-02", "Second", "doing", blocked_by=["C-01"], roles=["R1"], skills=[k1])
        t("C-03", "Third", "todo", blocked_by=["C-02"])
        t("C-04", "Fourth", "todo", blocked_by=["C-01", "C-03"], roles=["Ghost", "R1"], skills=[k1, k9])
        t("C-05", "Fifth", "todo", story="Story-S2")
        t("C-06", "Sixth", "todo", story="Story-S2", roles=["R1"], skills=[k1, "o/r:skills/a", "o/r:skills/b", "o/r:skills/c"], verify=["o/r:skills/v1", "o/r:skills/v2"])
        t("C-07", "Seventh", "blocked", story="Story-S2", blocked_by=["C-99"], extra='blocked_reason: "HARD: needs you"\nneeds_user: true\n')
        put(os.path.join(d, "Roles.md"), ROLES_MD)
        put(os.path.join(d, "lanes", "_status.md"), "lanes busy: 1/3\nlane2: C-02 (tier 2) running\nrefused: C-08: lane clone missing\n## Needs you\n- C-07: HARD: needs you\n")
        put(os.path.join(d, "escalations", "C-07.md"), "---\ntype: escalation\n---\nSECRET BODY MARKER\n")
        n = NOW
        spool(self.state, "C-01", [
            rec("start", "task", "r1", n - 7200, "C-01", trace="1" * 32),
            rec("start", "node.Build", "n1", n - 7190, "C-01", "r1", {"stage": "Build", "attempt": 1, "fix_round": 0}, "1" * 32),
            rec("start", "step.build", "sb", n - 7100, "C-01", "n1", {"tier": 2}, "1" * 32), rec("end", "step.build", "sb", n - 6500, "C-01", attrs={"outcome": "pass"}, trace="1" * 32),
            rec("start", "model.call", "m1", n - 7090, "C-01", "sb", {"route": "cli:claude", "model": "sonnet", "tier": 2, "attempt": 1, "forge.hb": 1}, "1" * 32),
            rec("start", "tool.Read", "t1", n - 7080, "C-01", "m1", {"tool": "Read", "openinference.span.kind": "TOOL"}, "1" * 32), rec("end", "tool.Read", "t1", n - 7070, "C-01", attrs={"ok": 1}, trace="1" * 32),
            rec("start", "tool.Bash", "t2", n - 7060, "C-01", "m1", {"tool": "Bash", "cmd": "pytest"}, "1" * 32), rec("end", "tool.Bash", "t2", n - 7000, "C-01", attrs={"ok": 0}, trace="1" * 32),
            rec("start", "tool.Edit", "t3", n - 6990, "C-01", "m1", {"tool": "Edit"}, "1" * 32), rec("end", "tool.Edit", "t3", n - 6980, "C-01", attrs={"ok": 1}, trace="1" * 32),
            rec("end", "model.call", "m1", n - 6960, "C-01", attrs={"outcome": "fail", "tokens_in": 100, "tokens_out": 50, "error_class": "rate_limit"}, trace="1" * 32),
            rec("point", "call.failed", "p1", n - 6959, "C-01", "m1", {"error_class": "rate_limit", "route": "cli:claude"}, "1" * 32),
            rec("point", "quota.limit_hit", "p2", n - 6958, "C-01", "m1", {"route": "cli:claude", "model": "sonnet", "reset_at": "later"}, "1" * 32),
            rec("end", "node.Build", "n1", n - 6500, "C-01", attrs={"outcome": "pass"}, trace="1" * 32),
            rec("start", "step.build", "sb2", n - 6000, "C-01", None, {"tier": 2}, "1" * 32), rec("end", "step.build", "sb2", n - 5700, "C-01", attrs={"outcome": "pass"}, trace="1" * 32),
            rec("start", "model.call", "m2", n - 6070, "C-01", "sb2", {"route": "cli:claude", "model": "sonnet", "attempt": 2}, "1" * 32),
            rec("end", "model.call", "m2", n - 5700, "C-01", attrs={"outcome": "pass"}, trace="1" * 32),
            rec("start", "step.fix", "sf", n - 5600, "C-01", None, {}, "1" * 32), rec("end", "step.fix", "sf", n - 5300, "C-01", attrs={"outcome": "pass"}, trace="1" * 32),
            rec("end", "task", "r1", n - 5000, "C-01", attrs={"outcome": "pass"}, trace="1" * 32)])
        spool(self.state, "C-02", [
            rec("start", "task", "r2", n - 1800, "C-02", trace="2" * 32),
            rec("start", "node.Build", "n2", n - 1790, "C-02", "r2", {"stage": "Build", "attempt": 2, "fix_round": 1}, "2" * 32),
            rec("start", "model.call", "m3", n - 1700, "C-02", "n2", {"route": "cli:claude", "model": "sonnet", "forge.hb": 1}, "2" * 32),
            rec("heartbeat", None, "m3", n - 30, "C-02", trace="2" * 32),
            rec("start", "tool.Read", "t4", n - 100, "C-02", "m3", {"tool": "Read"}, "2" * 32), rec("end", "tool.Read", "t4", n - 90, "C-02", attrs={"ok": 1}, trace="2" * 32),
            rec("start", "tool.Edit", "t5", n - 20, "C-02", "m3", {"tool": "Edit"}, "2" * 32)])
        spool(self.state, "C-03", [
            rec("start", "task", "r3", n - 2500, "C-03", trace="3" * 32),
            rec("start", "model.call", "m4", n - 2400, "C-03", "r3", {"route": "cli:opencode", "forge.hb": 1}, "3" * 32),
            rec("heartbeat", None, "m4", n - 900, "C-03", trace="3" * 32)])
        runner = os.path.join(self.state, "runner", "proj", "C-02")
        put(os.path.join(runner, "state.json"), json.dumps({
            "task": "C-02", "project": "proj", "worktree": "/w/SECRET_WT", "base": "main", "base_sha": "abc", "brief": "/x/SECRET_BRIEF.md", "check": "pytest SECRET_CMD",
            "tier": 2, "stage": "Build", "attempt": 1, "fix_round": 1, "reviews": 0, "max_fix": 3, "builder_family": "zai", "verify_notes": ["SECRET NOTE TEXT"],
            "pending_fix": "/x/fix-1.md", "prior_findings": "/x/findings.json", "ready_sha": None, "stop_reason": None,
            "history": [["Preflight", "green", 3.2], ["Build", "pass", 120.0], ["Check", "fail", 10.0], ["Fix", "pass", 60.0]]}))
        ledger = lambda **k: json.dumps(dict({"kind": "call", "project": "proj", "task": "C-01", "ts": "2026-11-14T10:00:00Z"}, **k))  # noqa: E731
        put(os.path.join(self.state, "usage", "proj", "C-01.jsonl"), "\n".join([
            ledger(phase="build", role="builder", model="sonnet", route="cli:claude", **{"in": 1000, "out": 500}, cache_read=10, cache_write=0, attempt=1, outcome="pass", reason="SECRET REASON TEXT"),
            ledger(phase="build", role="builder", model="sonnet", route="cli:claude", **{"in": 10, "out": 5}, attempt=2, outcome="resumed", reason=""),
            ledger(phase="fix", role="builder", model="glm-5.3", route="cli:claude-on-zai", **{"in": 20, "out": 5}, attempt=1, outcome="pass", reason=""),
            ledger(phase="review", role="reviewer:codex", model="gpt", route="cli:codex", **{"in": 7, "out": 3}, attempt=1, outcome="fail", reason=""),
            json.dumps({"kind": "event", "task": "C-01", "phase": "verify", "outcome": "pass", "reason": "SECRET REASON TEXT"})]) + "\n")
        self.store = make_store(self.root)
        os.environ["FORGE_STATE_DIR"] = self.state
        os.environ["FORGE_SKILLS_STORE"] = self.store
        self.ctx = uidata.Ctx(self.cfg, now=NOW, fetch=lambda: {"proj": "UHJvamVjdDox"})

    def purge(self):
        uispool._SPOOL.clear()
        uispool._LEDGER.clear()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = Fixture()
        cls.ctx = cls.f.ctx

    def setUp(self):
        os.environ["FORGE_STATE_DIR"] = self.f.state
        os.environ["FORGE_SKILLS_STORE"] = self.f.store


class Board(Base):
    def test_projects_lists_the_project_with_its_notes_flags(self):
        p = uidata.projects(self.ctx)
        self.assertEqual(p["read_only"], False)
        self.assertEqual(p["projects"], [{"name": "proj", "tasks": 7, "has_roles": True, "has_orchestration": False}])

    def test_tasks_carry_frontmatter_fields_and_titles(self):
        b = uidata.board(self.ctx, "proj")
        by = {t["id"]: t for t in b["tasks"]}
        self.assertEqual(sorted(by), ["C-01", "C-02", "C-03", "C-04", "C-05", "C-06", "C-07"])
        t = by["C-02"]
        self.assertEqual((t["title"], t["status"], t["tier"], t["story"], t["epic"], t["blocked_by"]), ("Second", "doing", 2, "Story-S1", "Epic-E1", ["C-01"]))
        self.assertEqual((t["roles"], t["skills"], t["work_class"]), (["R1"], ["o/r:skills/k1"], "production"))
        self.assertEqual(t["telemetry"], {"tokens_total": 1234, "cost_usd": 1.5, "attempts": 2})
        self.assertEqual(by["C-07"]["blocked_reason"], "HARD: needs you")
        self.assertTrue(by["C-07"]["needs_user"])

    def test_rollups_per_story_and_epic(self):
        b = uidata.board(self.ctx, "proj")
        s1 = next(s for s in b["stories"] if s["id"] == "Story-S1")
        self.assertEqual((s1["counts"]["done"], s1["counts"]["doing"], s1["counts"]["todo"], s1["counts"]["total"], s1["counts"]["pct"]), (1, 1, 2, 4, 25))
        e = b["epics"][0]
        self.assertEqual(e["stories"], ["Story-S1", "Story-S2"])
        self.assertEqual((e["counts"]["total"], e["counts"]["blocked"]), (7, 1))
        self.assertEqual(b["counts"]["done"], 1)

    def test_edges_critical_path_and_missing_blockers(self):
        b = uidata.board(self.ctx, "proj")
        self.assertIn({"from": "C-01", "to": "C-02"}, b["edges"])
        self.assertEqual(b["critical_path"], ["C-01", "C-02", "C-03", "C-04"])
        self.assertEqual(b["critical_remaining"], ["C-02", "C-03", "C-04"])
        self.assertEqual(b["missing_blockers"], {"C-07": ["C-99"]})
        depth = {t["id"]: t["depth"] for t in b["tasks"]}
        self.assertEqual((depth["C-01"], depth["C-02"], depth["C-04"], depth["C-05"]), (0, 1, 3, 0))

    def test_ready_means_todo_with_every_blocker_done(self):
        by = {t["id"]: t for t in uidata.board(self.ctx, "proj")["tasks"]}
        self.assertTrue(by["C-05"]["ready"])
        self.assertFalse(by["C-03"]["ready"])
        self.assertFalse(by["C-07"]["ready"])

    def test_actual_times_come_from_the_spool(self):
        by = {t["id"]: t for t in uidata.board(self.ctx, "proj")["tasks"]}
        self.assertEqual(by["C-01"]["actual"], {"start": NOW - 7200, "end": NOW - 5000})
        self.assertEqual(by["C-02"]["actual"]["end"], None)
        self.assertIsNone(by["C-05"]["actual"])

    def test_a_dependency_cycle_is_reported_not_looped_on(self):
        root = tempfile.mkdtemp(dir=TMP)
        cfg = {"vault": {"path": root, "forge_dir": "Forge"}}
        put(os.path.join(root, "Forge", "cyc", "A-1-a.md"), task_note("A-1", "a", blocked_by=["A-2"]))
        put(os.path.join(root, "Forge", "cyc", "A-2-b.md"), task_note("A-2", "b", blocked_by=["A-1"]))
        b = uidata.board(uidata.Ctx(cfg, now=NOW), "cyc")
        self.assertTrue(b["cycles"])
        self.assertEqual(len(b["tasks"]), 2)

    def test_unknown_or_unsafe_project(self):
        for name in ("nope", "../proj", ".hidden", ""):
            with self.assertRaises(uidata.NotFound):
                uidata.board(self.ctx, name)


class Live(Base):
    def test_running_tasks_with_elapsed_heartbeat_age_and_tools(self):
        lv = uidata.live(self.ctx, "proj")
        by = {t["id"]: t for t in lv["tasks"]}
        self.assertEqual(sorted(by), ["C-02", "C-03"], "a finished Task is not live")
        c2 = by["C-02"]
        self.assertEqual((c2["elapsed_s"], c2["hb_age_s"], c2["stale"], c2["step"], c2["activity"]), (1800, 30, False, "Build", "tool.Edit"))
        self.assertEqual((c2["tool_calls"], c2["retries"], c2["fix_round"], c2["stage"]), (2, 1, 1, "Build"))
        self.assertEqual(c2["runner"]["history"][1], ["Build", "pass", 120.0])
        self.assertEqual(c2["trace_id"], "2" * 32)

    def test_stale_after_ten_minutes_without_a_heartbeat(self):
        lv = uidata.live(self.ctx, "proj")
        c3 = next(t for t in lv["tasks"] if t["id"] == "C-03")
        self.assertEqual((c3["hb_age_s"], c3["stale"]), (900, True))
        self.assertTrue(any(a["kind"] == "stale" and a["task"] == "C-03" and "15 min" in a["text"] for a in lv["alerts"]))
        self.assertEqual(lv["stale_after_s"], 600)

    def test_the_ten_minute_boundary(self):
        for age, stale in ((600, False), (601, True)):
            f = Fixture()
            spool(f.state, "C-03", [rec("start", "task", "r3", NOW - 2500, "C-03"), rec("start", "model.call", "m4", NOW - 2400, "C-03", "r3", {"forge.hb": 1}),
                                    rec("heartbeat", None, "m4", NOW - age, "C-03")])
            os.environ["FORGE_STATE_DIR"] = f.state
            c3 = next(t for t in uidata.live(f.ctx, "proj")["tasks"] if t["id"] == "C-03")
            self.assertEqual(c3["stale"], stale, age)

    def test_a_container_span_without_heartbeats_is_never_stale(self):
        f = Fixture()
        spool(f.state, "C-03", [rec("start", "task", "r3", NOW - 5 * 3600, "C-03")])
        os.environ["FORGE_STATE_DIR"] = f.state
        c3 = next(t for t in uidata.live(f.ctx, "proj")["tasks"] if t["id"] == "C-03")
        self.assertFalse(c3["stale"])

    def test_quota_alert_from_the_spool_point(self):
        lv = uidata.live(self.ctx, "proj")
        q = [a for a in lv["alerts"] if a["kind"] == "quota"]
        self.assertEqual(len(q), 1)
        self.assertEqual((q[0]["task"], q[0]["reset_at"]), ("C-01", "later"))

    def test_gate_and_refusal_alerts_from_status_md(self):
        lv = uidata.live(self.ctx, "proj")
        kinds = {(a["kind"], a["task"]) for a in lv["alerts"]}
        self.assertIn(("gate", "C-07"), kinds)
        self.assertIn(("refused", None), kinds)

    def test_lanes_from_status_md_idle_reason_is_unknown_unless_something_says_why(self):
        lanes = uidata.live(self.ctx, "proj")["lanes"]
        self.assertEqual([(l["lane"], l["state"], l["task"], l["reason"]) for l in lanes], [(1, "idle", None, "unknown"), (2, "busy", "C-02", None), (3, "idle", None, "unknown")])

    def test_stopped_draining_is_a_reason(self):
        f = Fixture()
        put(os.path.join(f.vault, "Forge", "proj", "lanes", "_status.md"), "lanes busy: 0/2\nstopped: draining\n")
        lanes = uidata.live(f.ctx, "proj")["lanes"]
        self.assertEqual([l["reason"] for l in lanes], ["drained", "drained"])

    def test_lane_state_points_win_over_status_md(self):
        f = Fixture()
        spool(f.state, "_lanes", [rec("point", "lane.state", "l1", NOW - 600, "_lanes", attrs={"lane": 1, "status": "idle", "reason": "usage_limit"}),
                                  rec("point", "lane.state", "l2", NOW - 60, "_lanes", attrs={"lane": 1, "status": "busy", "task_id": "C-02"})])
        lanes = uidata.live(f.ctx, "proj")["lanes"]
        self.assertEqual([(l["lane"], l["state"], l["task"], l["source"]) for l in lanes], [(1, "busy", "C-02", "lane.state")])

    def test_runner_idle_over_thirty_minutes_raises_an_alert(self):
        f = Fixture()
        put(os.path.join(f.state, "runner", "proj", "C-04", "state.json"), json.dumps({"task": "C-04", "stage": "Review", "attempt": 1, "history": []}))
        old = NOW - 3600
        os.utime(os.path.join(f.state, "runner", "proj", "C-04", "state.json"), (old, old))
        lv = uidata.live(f.ctx, "proj")
        self.assertTrue(any(a["kind"] == "idle" and a["task"] == "C-04" for a in lv["alerts"]), lv["alerts"])
        c4 = next(t for t in lv["tasks"] if t["id"] == "C-04")
        self.assertEqual(c4["idle_s"], 3600)


class TaskView(Base):
    def test_node_timeline_with_tool_calls_and_nesting(self):
        t = uidata.task(self.ctx, "proj", "C-01")
        names = [r["name"] for r in t["timeline"]]
        self.assertEqual(t["tool_calls"], 3)
        self.assertEqual(names[0], "task")
        self.assertIn("tool.Bash", names)
        bash = next(r for r in t["timeline"] if r["name"] == "tool.Bash")
        self.assertEqual((bash["depth"], bash["dur_s"], bash["attrs"].get("cmd"), bash["attrs"].get("ok")), (4, 60.0, "pytest", 0))  # task > node > step > call > tool
        self.assertEqual([p["name"] for p in t["points"]], ["call.failed", "quota.limit_hit"])
        self.assertEqual(t["controls"], {"enabled": True})
        self.assertEqual(t["task"]["title"], "First")

    def test_phoenix_link_uses_the_project_id_phoenix_gave(self):
        t = uidata.task(self.ctx, "proj", "C-01")
        self.assertEqual(t["traces"], ["1" * 32])
        self.assertEqual(t["phoenix_url"], "http://127.0.0.1:6006/projects/UHJvamVjdDox/spans/" + "1" * 32)

    def test_phoenix_down_gives_no_link_and_no_error(self):
        def boom():
            raise OSError("down")
        t = uidata.task(uidata.Ctx(self.f.cfg, now=NOW, fetch=boom), "proj", "C-01")
        self.assertIsNone(t["phoenix_url"])

    def test_unknown_task(self):
        with self.assertRaises(uidata.NotFound):
            uidata.task(self.ctx, "proj", "C-77")

    def test_runner_state_is_filtered(self):
        t = uidata.task(self.ctx, "proj", "C-02")
        self.assertEqual(sorted(t["runner"]), sorted(set(t["runner"])))
        for k in ("brief", "worktree", "check", "verify_notes", "pending_fix", "prior_findings", "base_sha"):
            self.assertNotIn(k, t["runner"])
        self.assertEqual((t["runner"]["stage"], t["runner"]["fix_round"], t["runner"]["builder_family"]), ("Build", 1, "zai"))


class Orchestration(Base):
    def test_default_levels_validation_and_table(self):
        o = uidata.orchestration(self.ctx, "proj")
        self.assertEqual(o["validation"], [])
        self.assertEqual(o["levels"]["project"], None)
        self.assertIn("| 1 | preflight | Check |", o["table"])
        self.assertNotIn("actual", o)

    def test_planned_versus_actual_for_a_running_task(self):
        o = uidata.orchestration(self.ctx, "proj", "C-02")
        rows = {r["id"]: r for r in o["actual"]}
        self.assertEqual((rows["preflight"]["status"], rows["preflight"]["actual"]["runs"], rows["preflight"]["actual"]["outcome"]), ("done", 1, "green"))
        self.assertEqual((rows["build"]["status"], rows["build"]["actual"]["models"], rows["build"]["actual"]["routes"]), ("running", ["sonnet"], ["cli:claude"]))
        self.assertEqual(rows["check"]["actual"]["outcome"], "fail")
        self.assertEqual(rows["fix"]["actual"]["seconds"], 60.0)
        self.assertEqual(rows["review"]["status"], "pending")
        self.assertEqual(rows["merge"]["status"], "not run by the runner yet")
        self.assertEqual(rows["ralph"]["status"], "not applicable to this task", "a Tier 2 task never takes the Ralph loop")
        self.assertEqual(o["runner_stage"], "Build")

    def test_a_model_that_differs_from_the_plan_is_flagged(self):
        f = Fixture()
        put(os.path.join(f.vault, "Forge", "proj", "Orchestration.md"),
            "---\ntype: orchestration\nproject: proj\napproved_at:\napproved_hash:\n---\n```forge-orchestration\n" + json.dumps({"patch": {"build": {"agent": {"tier": "task", "model": "opus"}}}}) + "\n```\n")
        rows = {r["id"]: r for r in uidata.orchestration(f.ctx, "proj", "C-02")["actual"]}
        self.assertEqual(rows["build"]["differs"], ["planned model opus, ran sonnet"])


class RolesView(Base):
    def setUp(self):
        super().setUp()
        self.r = uidata.roles(self.ctx, "proj")
        self.rules = {}
        for m in self.r["mismatches"]:
            self.rules.setdefault(m["rule"], []).append(m)

    def test_roles_are_parsed_with_every_labelled_field(self):
        self.assertEqual([x["name"] for x in self.r["roles"]], ["R1", "R2"])
        r1 = self.r["roles"][0]
        self.assertEqual((r1["why"], r1["owns"], r1["covers"]), ("why one", "src/a", ["C-01", "C-02"]))
        self.assertEqual(r1["nearest"], {"row": 12, "category": "Architecture and Engineering", "status": "Related published workflows selected", "role": "Nearest One"})
        self.assertEqual([(s["key"], s["match"], s["gap_note"]) for s in r1["skills"]], [("o/r:skills/k1", "RELATED", "misses x"), (None, "GAP", "nothing for y")])
        self.assertEqual(self.r["roles"][1]["nearest"]["status"], "Broad fallback; specialist gap")
        self.assertEqual((self.r["verifier_skills"], len(self.r["pending"]), self.r["unknown_lines"]), (["o/r:skills/v1"], 1, []))

    def test_roles_join_task_status_and_active_marker(self):
        r1 = self.r["roles"][0]
        self.assertEqual([(t["id"], t["status"]) for t in r1["tasks"]], [("C-01", "done"), ("C-02", "doing")])
        self.assertTrue(r1["active"])
        self.assertFalse(self.r["roles"][1]["active"])

    def test_mismatch_rule_1_a_task_role_missing_from_roles_md(self):
        self.assertEqual([(m["task"], m["role"]) for m in self.rules[1]], [("C-04", "Ghost")])

    def test_mismatch_rule_2_a_task_skill_in_none_of_its_roles_tables(self):
        self.assertEqual([(m["task"], m["skill"]) for m in self.rules[2]].count(("C-04", "o/r:skills/k9")), 1)
        self.assertNotIn(("C-02", "o/r:skills/k1"), [(m["task"], m.get("skill")) for m in self.rules[2]])

    def test_mismatch_rule_3_too_many_skills(self):
        self.assertEqual(sorted(m["text"] for m in self.rules[3]), ["C-06 lists 2 verify_skills (at most 1)", "C-06 lists 4 skills (at most 3)"])

    def test_mismatch_rule_4_covers_names_a_task_that_does_not_list_the_role(self):
        self.assertEqual([(m["task"], m["role"]) for m in self.rules[4]], [("C-05", "R2")])

    def test_mismatch_rule_5_gap_role_with_todo_tasks(self):
        self.assertEqual([m["role"] for m in self.rules[5]], ["R2"])
        self.assertIn("C-05", self.rules[5][0]["text"])

    def test_skills_view_joins_roles_tasks_and_the_step_that_receives_them(self):
        by = {s["key"]: s for s in self.r["skills"]}
        k1 = by["o/r:skills/k1"]
        self.assertEqual(k1["matches"], ["RELATED"])
        self.assertEqual(k1["roles"], ["R1"])
        self.assertEqual(k1["tasks"], ["C-01", "C-02", "C-04", "C-06"])
        self.assertEqual(k1["receives"]["build"], ["build", "ralph", "fix"])
        self.assertEqual(k1["paragraph"], "First paragraph of k1. Still the first.")
        self.assertTrue(k1["hash_ok"])
        v1 = by["o/r:skills/v1"]
        self.assertEqual((v1["hash_ok"], v1["receives"]["verify"]), (False, ["verify"]))
        self.assertIn("hash mismatch", v1["store_error"])
        self.assertIsNone(by["o/r:skills/k9"]["hash_ok"])

    def test_matrix_has_tasks_down_roles_across_and_skills_in_the_cells(self):
        m = self.r["matrix"]
        self.assertEqual(m["roles"], ["R1", "R2"])
        row = next(t for t in m["tasks"] if t["id"] == "C-04")
        self.assertEqual(row["cells"], {"R1": ["o/r:skills/k1"]})
        self.assertEqual(next(t for t in m["tasks"] if t["id"] == "C-02")["cells"], {"R1": ["o/r:skills/k1"]})

    def test_skill_endpoint_returns_text_after_hash_check(self):
        s = uidata.skill(self.ctx, "o/r:skills/k1")
        self.assertIn("Second paragraph.", s["text"])
        with self.assertRaises(ValueError):
            uidata.skill(self.ctx, "o/r:skills/v1")
        with self.assertRaises(uidata.NotFound):
            uidata.skill(self.ctx, "o/r:skills/zzz")
        for bad in ("../../etc/passwd", "nokey", None, "a/b:../../x y"):
            with self.assertRaises(uidata.NotFound):
                uidata.skill(self.ctx, bad)

    def test_no_roles_md_is_not_an_error(self):
        f = Fixture()
        os.unlink(os.path.join(f.vault, "Forge", "proj", "Roles.md"))
        r = uidata.roles(f.ctx, "proj")
        self.assertEqual((r["found"], r["roles"], r["mismatches"]), (False, [], []))

    @unittest.skipUnless(os.path.exists(PROOF_ROLES), "needs the proof copy of the compendium Roles.md")
    def test_the_real_compendium_roles_md_parses_with_no_unknown_lines(self):
        with open(PROOF_ROLES) as f:
            p = uiroles.parse(f.read())
        self.assertEqual(p["unknown"], [])
        self.assertEqual(len(p["roles"]), 11)
        self.assertEqual(p["verifier"], ["addyosmani/agent-skills:skills/code-review-and-quality"])
        self.assertEqual(len(p["pending"]), 4)
        gaps = [r["name"] for r in p["roles"] if any(s["match"] == "GAP" for s in r["skills"])]
        self.assertIn("Knowledge-model data engineer", gaps)
        self.assertTrue(all(r["nearest"] for r in p["roles"]))
        self.assertTrue(all(r["why"] and r["owns"] and r["covers"] for r in p["roles"]))

    def test_an_unrecognised_line_is_reported_not_swallowed(self):
        p = uiroles.parse(ROLES_MD.replace("- **Owns:** src/a", "- **Owns:** src/a\n- **Surprise:** nope"))
        self.assertEqual([u[1] for u in p["unknown"]], ["- **Surprise:** nope"])


class History(Base):
    def test_d1_minutes_and_counts_per_task_and_tier(self):
        h = uidata.history(self.ctx, "proj")
        c1 = next(r for r in h["per_task"] if r["task"] == "C-01")
        self.assertEqual((c1["tier"], c1["first_build_min"], c1["reruns_min"], c1["fix_min"]), (2, 10.0, 5.0, 5.0))
        self.assertEqual((c1["build_attempts"], c1["fix_rounds"], c1["resumes"], c1["minutes_from_spool"]), (2, 1, 1, True))
        self.assertEqual(h["by_tier"]["2"]["first_build_min"], 10.0)

    def test_d2_quota_stall(self):
        (s,) = uidata.history(self.ctx, "proj")["quota_stalls"]
        self.assertEqual((s["task"], s["route"], s["model"], s["reset_at"]), ("C-01", "cli:claude", "sonnet", "later"))
        self.assertEqual(s["minutes_until_next_call"], round(((NOW - 6070) - (NOW - 6958)) / 60, 1))

    def test_d3_per_route(self):
        by = {r["route"]: r for r in uidata.history(self.ctx, "proj")["by_route"]}
        self.assertEqual((by["cli:claude"]["calls"], by["cli:claude"]["tokens"], by["cli:claude"]["pass_rate"]), (2, 1525, 0.5))  # (1000+500+10) + (10+5)
        self.assertEqual(by["cli:codex"]["pass_rate"], 0.0)
        self.assertEqual(by["cli:claude"]["minutes"], round(((7090 - 6960) + (6070 - 5700)) / 60, 1))  # m1 130 s + m2 370 s
        self.assertEqual(by["cli:claude"]["timed_calls"], 2)
        self.assertIsNone(by["cli:codex"]["minutes"])

    def test_a_task_with_ledger_rows_but_no_spool_still_shows_counts(self):
        f = Fixture()
        put(os.path.join(f.state, "usage", "proj", "C-04.jsonl"), json.dumps({"kind": "call", "task": "C-04", "phase": "build", "attempt": 1, "route": "cli:claude", "outcome": "pass", "in": 1, "out": 1}) + "\n")
        h = uidata.history(f.ctx, "proj")
        c4 = next(r for r in h["per_task"] if r["task"] == "C-04")
        self.assertEqual((c4["build_attempts"], c4["minutes_from_spool"], c4["first_build_min"]), (1, False, None))


class Privacy(Base):
    def test_no_endpoint_returns_a_note_body_or_runner_or_ledger_text(self):
        calls = [uidata.projects(self.ctx), uidata.board(self.ctx, "proj"), uidata.live(self.ctx, "proj"), uidata.roles(self.ctx, "proj"),
                 uidata.history(self.ctx, "proj"), uidata.orchestration(self.ctx, "proj", "C-02"), uidata.activity(self.ctx)]
        calls += [uidata.task(self.ctx, "proj", t) for t in ("C-01", "C-02", "C-03", "C-07")]
        dump = json.dumps(calls)
        for m in MARKERS:
            self.assertNotIn(m, dump)

    def test_a_doctored_spool_cannot_smuggle_text_through_attributes(self):
        f = Fixture()
        spool(f.state, "C-05", [rec("start", "tool.Bash", "x1", NOW - 10, "C-05", attrs={"cmd": "pytest", "prompt": "SECRET_PROMPT", "tool": "y" * 500}),
                                rec("end", "tool.Bash", "x1", NOW - 5, "C-05", attrs={"diff": "SECRET_PROMPT"})])
        os.environ["FORGE_STATE_DIR"] = f.state
        dump = json.dumps(uidata.task(f.ctx, "proj", "C-05"))
        self.assertNotIn("SECRET_PROMPT", dump)
        self.assertNotIn("y" * 100, dump)
        self.assertIn("pytest", dump)

    def test_ledger_reason_text_never_leaves_uispool(self):
        for r in uispool.ledger_rows("proj"):
            self.assertNotIn("reason", r)

    def test_the_ui_package_reads_the_spool_allow_list_not_its_own(self):
        self.assertTrue(set(uispool.clean_attrs({"tool": "Read", "forge.hb": 1, "nonsense": "x"})) <= set(events.ATTRS))


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = Fixture()
        cls.ui_dir = os.path.join(cls.f.root, "ui")
        put(os.path.join(cls.ui_dir, "index.html"), "<!doctype html><title>x</title>")
        put(os.path.join(cls.ui_dir, "app.js"), "// js")
        put(os.path.join(cls.f.root, "outside.txt"), "OUTSIDE")
        cls.srv = uiserver.make_server(0, cls.f.cfg, cls.ui_dir, now=NOW, fetch=lambda: {"proj": "UHJvamVjdDox"})
        cls.port = cls.srv.server_port
        import threading
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        os.environ["FORGE_STATE_DIR"] = self.f.state

    def req(self, method, path, host=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.putrequest(method, path, skip_host=True)
        c.putheader("Host", host or f"127.0.0.1:{self.port}")
        c.putheader("Content-Length", str(len(body or b"")))
        c.endheaders(body)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, dict(r.getheaders()), data

    def test_binds_to_loopback_only(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")

    def test_json_endpoints(self):
        for path, key in (("/api/projects", "projects"), ("/api/board?project=proj", "tasks"), ("/api/live?project=proj", "lanes"),
                          ("/api/task?project=proj&id=C-01", "timeline"), ("/api/orchestration?project=proj&task=C-02", "actual"),
                          ("/api/roles?project=proj", "roles"), ("/api/skill?key=o/r:skills/k1", "text"), ("/api/history?project=proj", "by_route"),
                          ("/api/activity", "entries")):
            code, hdr, data = self.req("GET", path)
            self.assertEqual(code, 200, path)
            self.assertIn(key, json.loads(data), path)
            self.assertEqual(hdr["Content-Type"], "application/json")
            self.assertEqual(hdr["Cache-Control"], "no-store")

    def test_errors_are_json_with_the_right_status(self):
        self.assertEqual(self.req("GET", "/api/board")[0], 400)
        self.assertEqual(self.req("GET", "/api/board?project=nope")[0], 404)
        self.assertEqual(self.req("GET", "/api/task?project=proj")[0], 400)
        self.assertEqual(self.req("GET", "/api/task?project=proj&id=C-77")[0], 404)
        self.assertEqual(self.req("GET", "/api/nope")[0], 404)
        self.assertEqual(self.req("GET", "/api/skill?key=o/r:skills/v1")[0], 409)
        self.assertIn("error", json.loads(self.req("GET", "/api/nope")[2]))

    def test_every_method_but_get_is_405_except_post_on_the_two_write_endpoints(self):
        for m in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"):
            for path in ("/api/board?project=proj", "/api/command", "/api/task/fields", "/"):
                code, hdr, _ = self.req(m, path, body=b"{}" if m in ("POST", "PUT", "PATCH") else None)
                if m == "POST" and path in ("/api/command", "/api/task/fields"):
                    self.assertEqual(code, 403, f"{m} {path}: a write with no token and no Origin is refused")
                    continue
                self.assertEqual(code, 405, f"{m} {path}")
                self.assertEqual(hdr["Allow"], "GET")

    def test_a_foreign_host_header_is_refused(self):
        self.assertEqual(self.req("GET", "/api/projects", host="evil.example:80")[0], 403)
        self.assertEqual(self.req("GET", "/api/projects", host=f"localhost:{self.port}")[0], 200)

    def test_static_files_and_path_traversal(self):
        code, hdr, data = self.req("GET", "/")
        self.assertEqual((code, hdr["Content-Type"], data[:15]), (200, "text/html; charset=utf-8", b"<!doctype html>"))
        self.assertEqual(self.req("GET", "/app.js")[0], 200)
        for p in ("/../outside.txt", "/%2e%2e/outside.txt", "/..%2foutside.txt", "/nope.html", "/api/../../outside.txt"):
            self.assertEqual(self.req("GET", p)[0], 404, p)

    def test_security_headers(self):
        _, hdr, _ = self.req("GET", "/")
        self.assertIn("default-src 'self'", hdr["Content-Security-Policy"])
        self.assertEqual((hdr["X-Content-Type-Options"], hdr["X-Frame-Options"], hdr["Referrer-Policy"]), ("nosniff", "DENY", "no-referrer"))

    def test_the_server_log_has_methods_paths_and_statuses_only(self):
        self.req("GET", "/api/board?project=proj&secret=SECRET_QUERY_VALUE")
        log = open(uiserver.log_path()).read()
        self.assertIn("GET /api/board 200", log)
        self.assertNotIn("SECRET_QUERY_VALUE", log)
        self.assertNotIn("project=", log)


class Cli(unittest.TestCase):
    def test_bin_ui_serves_logs_start_and_stop_and_exits_on_sigterm(self):
        f = Fixture()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        env = dict(os.environ, FORGE_CONFIG=f.config_file, FORGE_STATE_DIR=f.state)
        p = subprocess.Popen([sys.executable, os.path.join(BIN, "ui"), "--port", str(port)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        body = None
        for _ in range(50):
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                c.request("GET", "/api/projects")
                body = json.loads(c.getresponse().read())
                break
            except OSError:
                time.sleep(0.1)
        self.assertEqual([x["name"] for x in body["projects"]], ["proj"])
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(timeout=10), 0)
        log = [json.loads(l) for l in open(os.path.join(f.state, "ui", "activity.jsonl"))]
        self.assertEqual([l["action"] for l in log], ["server.start", "server.stop"])
        self.assertTrue(all(set(l) == {"ts", "action", "target", "outcome"} for l in log))

    def test_a_busy_port_exits_with_a_message(self):
        f = Fixture()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            r = subprocess.run([sys.executable, os.path.join(BIN, "ui"), "--port", str(s.getsockname()[1])],
                               env=dict(os.environ, FORGE_CONFIG=f.config_file, FORGE_STATE_DIR=f.state), capture_output=True, text=True, timeout=20)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot listen on 127.0.0.1", r.stderr)


class Static(unittest.TestCase):
    def test_activity_log_starts_empty(self):
        f = Fixture()
        self.assertEqual(uidata.activity(f.ctx)["entries"], [])


if __name__ == "__main__":
    unittest.main()
