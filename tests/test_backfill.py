import json, os, subprocess, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.realpath(os.path.join(HERE, "..", "bin"))
sys.path.insert(0, BIN)
from forgelib import backfill, common, events, obs, render, vault  # noqa: E402

TMP = tempfile.mkdtemp(prefix="forge-backfill-test-")
MARKER = "SECRET-REASON-prompt text diff --git a/x b/x"
P = "proj"


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def row(task, phase, attempt, outcome, model="sonnet", route="cli:claude", ts="2026-11-14T10:00:00Z", reason="", **tok):
    d = {"ts": ts, "kind": "call", "project": P, "task": task, "phase": phase, "role": "builder" if phase in ("build", "fix") else "reviewer:codex", "group": "builder",
         "model": model, "route": route, "in": 1000, "out": 500, "cache_read": 10, "cache_write": 0, "exact": True, "cost_usd": 0.5, "attempt": attempt,
         "outcome": outcome, "reason": reason}
    d.update(tok)
    return json.dumps(d)


class Env(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(dir=TMP)
        self.state = os.path.join(self.root, "state")
        self.vault = os.path.join(self.root, "vault")
        self.config = os.path.join(self.root, "config.toml")
        put(self.config, f'[vault]\npath = "{self.vault}"\nforge_dir = "Forge"\n[telemetry]\nspend_warn_usd = 100\n')
        self.old = (os.environ.get("FORGE_STATE_DIR"), os.environ.get("FORGE_CONFIG"), common.CFG)
        os.environ["FORGE_STATE_DIR"], os.environ["FORGE_CONFIG"], common.CFG = self.state, self.config, self.config
        self.addCleanup(self.restore)
        for k in ("FORGE_TRACE_RUN", "FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE"):
            os.environ.pop(k, None)
        self.cfg = common.load_cfg()
        led = os.path.join(self.state, "usage", P)
        put(os.path.join(led, "C-01.jsonl"), "\n".join([
            row("C-01", "build", 1, "pass", reason=MARKER), row("C-01", "build", 2, "resumed", ts="2026-11-14T11:00:00Z"),
            row("C-01", "fix", 1, "pass", model="glm-5.3", route="cli:claude-on-zai", ts="2026-11-14T12:00:00Z"),
            row("C-01", "review", 1, "fail", model="gpt", route="cli:codex", ts="2026-11-14T12:30:00Z", reason="usage limit reached " + MARKER),
            json.dumps({"ts": "2026-11-14T12:40:00Z", "kind": "event", "task": "C-01", "phase": "verify", "outcome": "pass", "reason": MARKER}), "not json"]) + "\n")
        put(os.path.join(led, "C-02.jsonl"), row("C-02", "build", 1, "pass", ts="2026-11-14T09:00:00Z") + "\n")
        self.note = os.path.join(self.vault, "Forge", P, "tasks", "C-01-first.md")
        put(self.note, "---\ntype: task\nstatus: done\ntier: 2\nproject: proj\nroles: []\n---\n# C-01: First\n\nbody stays\n")
        self.spool = events.spool_path(P, "C-01")

    def restore(self):
        for k, v in zip(("FORGE_STATE_DIR", "FORGE_CONFIG"), self.old[:2]):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        common.CFG = self.old[2]

    def spans(self, task="C-01"):
        recs = obs._read_from(events.spool_path(P, task), 0)[0] if os.path.exists(events.spool_path(P, task)) else []
        return recs

    def cli(self, script, *args):
        return subprocess.run([sys.executable, os.path.join(BIN, script), *args], env=dict(os.environ), capture_output=True, text=True, timeout=60)


class ObsBackfill(Env):
    def test_each_ledger_call_row_becomes_one_finished_model_call_span(self):
        r = backfill.obs_backfill(P)
        self.assertEqual(r, {"rows": 5, "new": 5, "present": 0, "skipped": 0, "tasks": 2})
        recs = self.spans()
        self.assertEqual([x["type"] for x in recs], ["start", "end"] * 4)
        start, end = recs[0], recs[1]
        self.assertEqual((start["name"], start["trace_id"], start["project"], start["task"]), ("model.call", events.trace_id_for(P, "C-01"), P, "C-01"))
        self.assertEqual(start["span_id"], end["span_id"])
        import calendar
        want = float(calendar.timegm((2026, 11, 14, 10, 0, 0)))
        self.assertEqual((start["ts"], end["ts"]), (want, want))
        a = start["attrs"]
        self.assertEqual((a["forge.backfill"], a["route"], a["model"], a["stage"], a["attempt"], a["outcome"]), (1, "cli:claude", "sonnet", "build", 1, "pass"))
        self.assertEqual((a["tokens_in"], a["tokens_out"], a["cache_read"], a["llm.token_count.total"]), (1000, 500, 10, 1510))
        self.assertEqual(end["attrs"], {"outcome": "pass"})

    def test_span_ids_come_from_the_rows_and_are_distinct(self):
        backfill.obs_backfill(P)
        ids = [x["span_id"] for x in self.spans() if x["type"] == "start"]
        self.assertEqual(len(set(ids)), 4)
        first = json.loads(open(os.path.join(self.state, "usage", P, "C-01.jsonl")).readline())
        self.assertEqual(ids[0], backfill.span_id_for(first))
        self.assertEqual(backfill.span_id_for(first), backfill.span_id_for(dict(reversed(list(first.items())))), "key order must not matter")

    def test_running_it_twice_changes_nothing(self):
        backfill.obs_backfill(P)
        before = open(self.spool).read()
        r = backfill.obs_backfill(P)
        self.assertEqual((r["new"], r["present"]), (0, 5))
        self.assertEqual(open(self.spool).read(), before)

    def test_new_ledger_rows_are_added_later_and_only_those(self):
        backfill.obs_backfill(P)
        with open(os.path.join(self.state, "usage", P, "C-01.jsonl"), "a") as f:
            f.write(row("C-01", "fix", 2, "pass", ts="2026-11-14T13:00:00Z") + "\n")
        r = backfill.obs_backfill(P)
        self.assertEqual((r["new"], r["present"]), (1, 5))

    def test_dry_run_writes_nothing(self):
        r = backfill.obs_backfill(P, dry=True)
        self.assertEqual((r["new"], r["rows"]), (5, 5))
        self.assertFalse(os.path.exists(os.path.join(self.state, "events")))

    def test_a_row_without_a_usable_timestamp_is_skipped_and_counted(self):
        put(os.path.join(self.state, "usage", P, "C-03.jsonl"), row("C-03", "build", 1, "pass", ts="garbage") + "\n")
        r = backfill.obs_backfill(P)
        self.assertEqual(r["skipped"], 1)
        self.assertEqual(self.spans("C-03"), [])

    def test_no_prompt_or_reason_text_reaches_a_span(self):
        backfill.obs_backfill(P)
        for task in ("C-01", "C-02"):
            self.assertNotIn("SECRET", open(events.spool_path(P, task)).read())
            self.assertNotIn("usage limit", open(events.spool_path(P, task)).read())

    def test_a_project_without_a_ledger_is_fine(self):
        self.assertEqual(backfill.obs_backfill("nothing"), {"rows": 0, "new": 0, "present": 0, "skipped": 0, "tasks": 0})
        self.assertFalse(os.path.exists(os.path.join(self.state, "usage", "nothing")))

    def test_the_shipper_sends_them_as_finished_backfill_spans(self):
        got = []

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                got.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        backfill.obs_backfill(P)
        out = obs.ship(f"http://127.0.0.1:{srv.server_port}/v1/traces", ship_running=False)
        self.assertEqual(out["sent"], 5)
        spans = [s for b in got for rs in b["resourceSpans"] for ss in rs["scopeSpans"] for s in ss["spans"]]
        self.assertEqual({s["name"] for s in spans}, {"model.call"})
        flags = {a["key"]: a["value"] for a in spans[0]["attributes"]}
        self.assertEqual(flags["forge.backfill"], {"intValue": "1"})
        review = [s for s in spans if {a["key"]: a["value"] for a in s["attributes"]}.get("stage") == {"stringValue": "review"}][0]
        self.assertEqual(review["status"]["code"], 2 if {a["key"]: a["value"] for a in review["attributes"]}["outcome"]["stringValue"] in ("fail", "error") else 1)
        self.assertEqual(review["status"]["code"], 2, "a failed call is an ERROR span")

    def test_cli(self):
        r = self.cli("obs", "backfill", "--project", P, "--dry")
        self.assertIn("(dry run): 5 ledger row(s) in 2 Task(s): 5 new span(s) would be written", r.stdout)
        r = self.cli("obs", "backfill", "--project", P)
        self.assertIn("5 new span(s) written, 0 already present", r.stdout)
        self.assertIn("bin/obs ship", r.stdout)
        self.assertIn("0 new span(s) written, 5 already present", self.cli("obs", "backfill", "--project", P).stdout)


class TelemetryBackfill(Env):
    def test_the_task_panel_is_rendered_and_the_body_is_kept(self):
        rep = backfill.telemetry_backfill(self.cfg, P, with_transcript=False)
        text = open(self.note).read()
        self.assertIn(render.BEGIN, text)
        self.assertIn("> [!abstract]- Usage:", text)
        self.assertIn("tokens_total: 6040", text)
        self.assertIn("body stays", text)
        outcomes = dict(rep)
        self.assertEqual(outcomes["proj/tasks/C-01-first.md"], "written")
        self.assertEqual(outcomes["proj/C-02"], "no Task note")
        self.assertEqual(outcomes["proj/History.md"], "created")

    def test_second_run_is_unchanged_everywhere(self):
        backfill.telemetry_backfill(self.cfg, P, with_transcript=False)
        a = open(self.note).read()
        h = open(os.path.join(self.vault, "Forge", P, "History.md")).read()
        rep = backfill.telemetry_backfill(self.cfg, P, with_transcript=False)
        self.assertEqual(dict(rep)["proj/tasks/C-01-first.md"], "unchanged")
        self.assertEqual(dict(rep)["proj/History.md"], "unchanged")
        self.assertEqual((open(self.note).read(), open(os.path.join(self.vault, "Forge", P, "History.md")).read()), (a, h))

    def test_history_md_has_per_task_and_per_route_tables_and_no_ledger_text(self):
        backfill.telemetry_backfill(self.cfg, P, with_transcript=False)
        h = open(os.path.join(self.vault, "Forge", P, "History.md")).read()
        self.assertTrue(h.startswith("---\ntype: history\nproject: proj\n---\n# History: proj"))
        self.assertIn("| C-01 | 2 | 6,040 |", h)
        c1 =[l for l in h.splitlines() if l.startswith("| C-01 |")][0].split("|")
        cells = [c.strip() for c in c1[1:-1]]
        self.assertEqual(cells[0], "C-01")
        self.assertEqual((cells[1], cells[4], cells[5], cells[6], cells[7], cells[8]), ("2", "3", "1", "1", "1", "1"))  # tier, attempts(build x2 + fix), reruns, resumes, fix rounds, stalls
        self.assertIn("| cli:claude | 3 |", h)
        self.assertIn("| cli:codex | 1 |", h)
        self.assertIn("0%", [l for l in h.splitlines() if l.startswith("| cli:codex")][0])
        self.assertNotIn("SECRET", h)
        self.assertNotIn("usage limit", h)

    def test_a_note_edited_in_obsidian_meanwhile_is_skipped_not_overwritten(self):
        real = render.note_update

        def racing(*a, **k):
            u = real(*a, **k)
            if u["note"]:
                with open(u["note"], "a") as f:
                    f.write("\nedited in Obsidian while the backfill ran\n")
            return u
        with mock.patch.object(render, "note_update", racing):
            rep = backfill.telemetry_backfill(self.cfg, P, with_transcript=False)
        self.assertTrue(dict(rep)["proj/tasks/C-01-first.md"].startswith("SKIPPED"))
        self.assertIn("edited in Obsidian", open(self.note).read())
        self.assertNotIn(render.BEGIN, open(self.note).read())
        self.assertEqual(dict(rep)["proj/History.md"], "created", "one conflict does not stop the others")

    def test_dry_run_reports_and_writes_nothing(self):
        before = open(self.note).read()
        rep = backfill.telemetry_backfill(self.cfg, P, dry=True, with_transcript=False)
        self.assertEqual(open(self.note).read(), before)
        self.assertFalse(os.path.exists(os.path.join(self.vault, "Forge", P, "History.md")))
        self.assertEqual(dict(rep)["proj/tasks/C-01-first.md"], "would write")
        self.assertEqual(dict(rep)["proj/History.md"], "would create")

    def test_cli(self):
        r = self.cli("telemetry", "backfill", "--project", P, "--no-transcript")
        self.assertIn("written", r.stdout)
        self.assertIn("telemetry backfill: 3 note(s); 0 skipped", r.stdout)
        r = self.cli("telemetry", "backfill", "--project", P, "--no-transcript", "--dry")
        self.assertIn("unchanged", r.stdout)
        self.assertIn("(dry run)", r.stdout)

    def test_the_vault_fence_holds(self):
        with self.assertRaises(PermissionError):
            vault.vault_write_guarded(self.cfg, "../escape.md", "x", None)


if __name__ == "__main__":
    unittest.main()
