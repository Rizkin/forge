import json, os, subprocess, sys, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
TMP = tempfile.mkdtemp(prefix="forge-obs-test-")
sys.path.insert(0, BIN)
from forgelib import common, events, obs  # noqa: E402

MARKER = "SECRETMARKER-prompt text diff --git a/x b/x"


class Receiver:
    """A fake OTLP/HTTP receiver: records every POST body."""
    def __init__(self, status=200):
        self.bodies, self.paths, self.status = [], [], status
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("content-length") or 0)
                outer.bodies.append(json.loads(self.rfile.read(n) or b"{}"))
                outer.paths.append((self.path, self.headers.get("content-type")))
                self.send_response(outer.status)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}/v1/traces"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def spans(self):
        out = []
        for b in self.bodies:
            for rs in b["resourceSpans"]:
                res = {a["key"]: list(a["value"].values())[0] for a in rs["resource"]["attributes"]}
                for ss in rs["scopeSpans"]:
                    for s in ss["spans"]:
                        s = dict(s, resource=res, attrs={a["key"]: list(a["value"].values())[0] for a in s["attributes"]})
                        out.append(s)
        return out

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def fresh_state():
    d = tempfile.mkdtemp(dir=TMP)
    os.environ["FORGE_STATE_DIR"] = d
    for k in ("FORGE_PARENT_SPAN", "FORGE_TRACE_RUN", "FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE"):
        os.environ.pop(k, None)
    return d


def rec(typ, name, sid, ts, project="p1", task="T-1", parent=None, attrs=None, trace="a" * 32, **extra):
    return dict({"v": 1, "type": typ, "ts": ts, "trace_id": trace, "span_id": sid, "parent_id": parent, "name": name,
                 "project": project, "task": task, "attrs": attrs or {}}, **extra)


def write_spool(state, recs, project="p1", task="T-1", partial=""):
    p = os.path.join(state, "events", project, task + ".jsonl")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "a") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")
        f.write(partial)
    return p


class Ship(unittest.TestCase):
    def setUp(self):
        self.state = fresh_state()
        self.rx = Receiver()
        self.addCleanup(self.rx.close)

    def test_pairs_start_and_end_into_one_finished_span(self):
        write_spool(self.state, [rec("start", "step.build", "1" * 16, 100.0, parent="9" * 16, attrs={"tier": 2}),
                                 rec("end", "step.build", "1" * 16, 160.5, attrs={"outcome": "pass", "exit_code": 0})])
        out = obs.ship(self.rx.url, now=200)
        self.assertEqual(out["sent"], 1)
        (s,) = self.rx.spans()
        self.assertEqual((s["name"], s["traceId"], s["spanId"], s["parentSpanId"]), ("step.build", "a" * 32, "1" * 16, "9" * 16))
        self.assertEqual((s["startTimeUnixNano"], s["endTimeUnixNano"]), ("100000000000", "160500000000"))
        self.assertEqual(s["attrs"]["tier"], "2")
        self.assertEqual(s["attrs"]["outcome"], "pass")
        self.assertNotIn("forge.running", s["attrs"])
        self.assertEqual(s["status"]["code"], 1)
        self.assertEqual(self.rx.paths[0][1], "application/json")

    def test_failed_outcome_is_an_error_status(self):
        write_spool(self.state, [rec("start", "model.call", "2" * 16, 1), rec("end", "model.call", "2" * 16, 2, attrs={"outcome": "fail"})])
        obs.ship(self.rx.url, now=10)
        self.assertEqual(self.rx.spans()[0]["status"]["code"], 2)

    def test_resource_carries_the_forge_project_name(self):
        write_spool(self.state, [rec("point", "quota.limit_hit", "3" * 16, 5, project="alpha", task="T-9")], project="alpha", task="T-9")
        write_spool(self.state, [rec("point", "quota.limit_hit", "4" * 16, 6, project="beta", task="T-1")], project="beta", task="T-1")
        obs.ship(self.rx.url, now=10)
        res = {s["resource"]["openinference.project.name"]["stringValue"] if isinstance(s["resource"]["openinference.project.name"], dict)
               else s["resource"]["openinference.project.name"] for s in self.rx.spans()}
        self.assertEqual(res, {"alpha", "beta"})
        self.assertEqual(self.rx.spans()[0]["resource"]["service.name"], "forge")

    def test_typed_attribute_values(self):
        write_spool(self.state, [rec("start", "x", "5" * 16, 1, attrs={"ok": True, "seconds": 2.5, "turns": 7, "route": "cli:claude"}),
                                 rec("end", "x", "5" * 16, 2)])
        obs.ship(self.rx.url, now=10)
        raw = {a["key"]: a["value"] for rs in self.rx.bodies[0]["resourceSpans"] for ss in rs["scopeSpans"] for s in ss["spans"] for a in s["attributes"]}
        self.assertEqual(raw["ok"], {"boolValue": True})
        self.assertEqual(raw["seconds"], {"doubleValue": 2.5})
        self.assertEqual(raw["turns"], {"intValue": "7"})
        self.assertEqual(raw["route"], {"stringValue": "cli:claude"})

    def test_a_point_is_a_zero_length_span(self):
        write_spool(self.state, [rec("point", "call.failed", "6" * 16, 50.25, attrs={"error_class": "rate_limit"})])
        obs.ship(self.rx.url, now=60)
        (s,) = self.rx.spans()
        self.assertEqual((s["name"], s["startTimeUnixNano"], s["endTimeUnixNano"]), ("call.failed", "50250000000", "50250000000"))

    def test_offsets_send_each_record_once(self):
        p = write_spool(self.state, [rec("point", "a", "1" * 16, 1)])
        self.assertEqual(obs.ship(self.rx.url, now=5)["sent"], 1)
        self.assertEqual(obs.ship(self.rx.url, now=6)["sent"], 0)
        write_spool(self.state, [rec("point", "b", "2" * 16, 2)])
        self.assertEqual(obs.ship(self.rx.url, now=7)["sent"], 1)
        self.assertEqual([s["name"] for s in self.rx.spans()], ["a", "b"])
        shipped = json.load(open(os.path.join(self.state, "events", ".shipped.json")))
        self.assertEqual(shipped["files"][os.path.relpath(p, os.path.join(self.state, "events"))], os.path.getsize(p))

    def test_a_partial_trailing_line_waits_for_its_newline(self):
        p = write_spool(self.state, [rec("point", "a", "1" * 16, 1)], partial='{"v":1,"type":"po')
        self.assertEqual(obs.ship(self.rx.url, now=5)["sent"], 1)
        with open(p, "a") as f:
            f.write('int","ts":3,"trace_id":"%s","span_id":"%s","parent_id":null,"name":"b","project":"p1","task":"T-1","attrs":{}}\n' % ("a" * 32, "2" * 16))
        self.assertEqual(obs.ship(self.rx.url, now=6)["sent"], 1)
        self.assertEqual([s["name"] for s in self.rx.spans()], ["a", "b"])

    def test_a_garbled_line_is_skipped(self):
        write_spool(self.state, [rec("point", "a", "1" * 16, 1)], partial="not json\n")
        self.assertEqual(obs.ship(self.rx.url, now=5)["sent"], 1)

    def test_unset_receiver_exits_clean_and_leaves_offsets_alone(self):
        write_spool(self.state, [rec("point", "a", "1" * 16, 1)])
        out = obs.ship(None, now=5)
        self.assertEqual(out["sent"], 0)
        self.assertFalse(os.path.exists(os.path.join(self.state, "events", ".shipped.json")))
        self.assertEqual(self.rx.bodies, [])

    def test_receiver_down_keeps_the_offset_and_sends_next_time(self):
        write_spool(self.state, [rec("point", "a", "1" * 16, 1)])
        self.rx.close()
        dead = self.rx.url
        out = obs.ship(dead, now=5, timeout=2)
        self.assertEqual(out["sent"], 0)
        self.assertIn("error", out)
        self.assertFalse(os.path.exists(os.path.join(self.state, "events", ".shipped.json")))
        self.rx = Receiver()
        self.addCleanup(self.rx.close)
        self.assertEqual(obs.ship(self.rx.url, now=6)["sent"], 1)

    def test_a_server_error_is_treated_as_down(self):
        write_spool(self.state, [rec("point", "a", "1" * 16, 1)])
        self.rx.status = 500
        self.assertEqual(obs.ship(self.rx.url, now=5)["sent"], 0)
        self.rx.status = 200
        self.assertEqual(obs.ship(self.rx.url, now=6)["sent"], 1)


class Running(unittest.TestCase):
    def setUp(self):
        self.state = fresh_state()
        self.rx = Receiver()
        self.addCleanup(self.rx.close)
        self.ship = lambda *a, **k: obs.ship(*a, ship_running=True, **k)

    def test_an_unfinished_span_is_sent_as_running_with_a_distinct_id(self):
        write_spool(self.state, [rec("start", "step.build", "1" * 16, 100.0, attrs={"tier": 2})])
        self.ship(self.rx.url, now=400)
        (s,) = self.rx.spans()
        self.assertEqual(s["name"], "step.build (running)")
        self.assertNotEqual(s["spanId"], "1" * 16)
        self.assertEqual(s["attrs"]["forge.running"], True)
        self.assertEqual((s["startTimeUnixNano"], s["endTimeUnixNano"]), ("100000000000", "400000000000"))
        self.assertNotIn("forge.stale", s["attrs"])

    def test_the_finished_span_keeps_its_id_and_names_the_running_one_it_supersedes(self):
        write_spool(self.state, [rec("start", "step.build", "1" * 16, 100.0)])
        self.ship(self.rx.url, now=200)
        running = self.rx.spans()[0]["spanId"]
        write_spool(self.state, [rec("end", "step.build", "1" * 16, 300.0, attrs={"outcome": "pass"})])
        self.ship(self.rx.url, now=310)
        done = self.rx.spans()[-1]
        self.assertEqual((done["name"], done["spanId"]), ("step.build", "1" * 16))
        self.assertEqual((done["startTimeUnixNano"], done["endTimeUnixNano"]), ("100000000000", "300000000000"))
        self.assertEqual(done["attrs"]["forge.supersedes"], running)

    def test_each_running_update_supersedes_the_last(self):
        write_spool(self.state, [rec("start", "step.build", "1" * 16, 100.0)])
        self.ship(self.rx.url, now=200)
        self.ship(self.rx.url, now=260)
        first, second = self.rx.spans()
        self.assertNotEqual(first["spanId"], second["spanId"])
        self.assertEqual(second["attrs"]["forge.supersedes"], first["spanId"])

    def test_running_updates_are_throttled(self):
        write_spool(self.state, [rec("start", "step.build", "1" * 16, 100.0)])
        self.ship(self.rx.url, now=200)
        self.ship(self.rx.url, now=205)
        self.assertEqual(len(self.rx.spans()), 1)

    def test_end_in_a_later_ship_than_its_start_still_pairs(self):
        write_spool(self.state, [rec("start", "a", "1" * 16, 1), rec("start", "b", "2" * 16, 2)])
        self.ship(self.rx.url, now=10)
        write_spool(self.state, [rec("end", "b", "2" * 16, 20)])
        self.ship(self.rx.url, now=60)
        self.assertEqual([s["name"] for s in self.rx.spans()], ["a (running)", "b (running)", "b", "a (running)"])

    def test_heartbeating_span_goes_stale_after_ten_minutes_without_one(self):
        write_spool(self.state, [rec("start", "model.call", "1" * 16, 100.0, attrs={"forge.hb": True}),
                                 rec("heartbeat", "model.call", "1" * 16, 160.0)])
        self.ship(self.rx.url, now=160 + 300)
        fresh = self.rx.spans()[-1]
        self.assertNotIn("forge.stale", fresh["attrs"])
        self.assertEqual(fresh["endTimeUnixNano"], "160000000000")
        self.ship(self.rx.url, now=160 + 601)
        self.assertEqual(self.rx.spans()[-1]["attrs"]["forge.stale"], True)

    def test_a_container_span_that_never_heartbeats_is_not_stale(self):
        write_spool(self.state, [rec("start", "task", "1" * 16, 100.0)])
        self.ship(self.rx.url, now=100 + 3 * 3600)
        self.assertNotIn("forge.stale", self.rx.spans()[0]["attrs"])


def cfg_file(text):
    p = os.path.join(TMP, f"cfg-{time.time_ns()}.toml")
    with open(p, "w") as f:
        f.write(text)
    return p


class ShipRunningSwitch(unittest.TestCase):
    """[obs].ship_running: off by default, so a trace store never collects superseded running copies."""

    def setUp(self):
        self.state = fresh_state()
        self.rx = Receiver()
        self.addCleanup(self.rx.close)
        self.old_cfg = common.CFG
        self.addCleanup(setattr, common, "CFG", self.old_cfg)

    def test_off_by_default_no_running_names_are_sent(self):
        common.CFG = cfg_file("[obs]\n")
        write_spool(self.state, [rec("start", "step.build", "1" * 16, 100.0), rec("start", "model.call", "2" * 16, 100.0),
                                 rec("end", "model.call", "2" * 16, 150.0, attrs={"outcome": "pass"})])
        out = obs.ship(self.rx.url, now=400)
        names = [s["name"] for s in self.rx.spans()]
        self.assertEqual(names, ["model.call"])
        self.assertEqual(out["sent"], 1)

    def test_off_by_default_even_with_no_config_file(self):
        common.CFG = os.path.join(TMP, "does-not-exist.toml")
        write_spool(self.state, [rec("start", "step.build", "1" * 16, 100.0)])
        obs.ship(self.rx.url, now=400)
        self.assertEqual(self.rx.spans(), [])

    def test_config_true_sends_running_copies(self):
        common.CFG = cfg_file("[obs]\nship_running = true\n")
        write_spool(self.state, [rec("start", "step.build", "1" * 16, 100.0)])
        obs.ship(self.rx.url, now=400)
        self.assertEqual([s["name"] for s in self.rx.spans()], ["step.build (running)"])

    def test_argument_overrides_config(self):
        common.CFG = cfg_file("[obs]\nship_running = true\n")
        write_spool(self.state, [rec("start", "step.build", "1" * 16, 100.0)])
        obs.ship(self.rx.url, now=400, ship_running=False)
        self.assertEqual(self.rx.spans(), [])

    def test_finished_span_after_unshipped_running_has_no_supersedes_and_pairs(self):
        common.CFG = cfg_file("[obs]\n")
        write_spool(self.state, [rec("start", "step.build", "1" * 16, 100.0)])
        obs.ship(self.rx.url, now=200)
        write_spool(self.state, [rec("end", "step.build", "1" * 16, 300.0, attrs={"outcome": "pass"})])
        obs.ship(self.rx.url, now=310)
        (done,) = self.rx.spans()
        self.assertEqual((done["name"], done["spanId"]), ("step.build", "1" * 16))
        self.assertNotIn("forge.supersedes", done["attrs"])

    def test_running_state_still_counts_in_status(self):
        common.CFG = cfg_file("[obs]\n")
        write_spool(self.state, [rec("start", "step.build", "1" * 16, 100.0)])
        obs.ship(self.rx.url, now=400)
        self.assertEqual([r["name"] for r in obs.summary(now=400, url=None)["running"]], ["step.build"])


class ErrorStatus(unittest.TestCase):
    def setUp(self):
        self.state = fresh_state()
        self.rx = Receiver()
        self.addCleanup(self.rx.close)

    def codes(self):
        return {s["name"]: s["status"]["code"] for s in self.rx.spans()}

    def test_failure_points_are_errors(self):
        write_spool(self.state, [rec("point", "call.failed", "1" * 16, 1), rec("point", "quota.limit_hit", "2" * 16, 2),
                                 rec("point", "lane.state", "3" * 16, 3), rec("point", "gate.wait", "4" * 16, 4)])
        obs.ship(self.rx.url, now=10)
        self.assertEqual(self.codes(), {"call.failed": 2, "quota.limit_hit": 2, "lane.state": 1, "gate.wait": 1})

    def test_a_span_with_error_class_is_an_error_whatever_its_outcome(self):
        write_spool(self.state, [rec("start", "model.call", "1" * 16, 1), rec("end", "model.call", "1" * 16, 2, attrs={"error_class": "rate_limit", "outcome": "pass"})])
        obs.ship(self.rx.url, now=10)
        self.assertEqual(self.codes(), {"model.call": 2})

    def test_each_failing_outcome_is_an_error_and_the_rest_are_not(self):
        bad = ["fail", "error", "infra", "timeout", "killed"]
        good = ["pass", "resumed", "fallthrough", "incomplete", "ready", "stopped", "done", "relaunched", "escalated", "hard", "skipped"]
        recs_ = []
        for i, o in enumerate(bad + good):
            sid = f"{i:016x}"
            recs_ += [rec("start", f"n.{o}", sid, 1), rec("end", f"n.{o}", sid, 2, attrs={"outcome": o})]
        write_spool(self.state, recs_)
        obs.ship(self.rx.url, now=10)
        got = self.codes()
        self.assertEqual({o: got[f"n.{o}"] for o in bad}, {o: 2 for o in bad})
        self.assertEqual({o: got[f"n.{o}"] for o in good}, {o: 1 for o in good})

    def test_a_clean_span_stays_ok(self):
        write_spool(self.state, [rec("start", "step.check", "1" * 16, 1), rec("end", "step.check", "1" * 16, 2, attrs={"outcome": "pass", "exit_code": 0})])
        obs.ship(self.rx.url, now=10)
        self.assertEqual(self.codes(), {"step.check": 1})


class BackfillAttr(unittest.TestCase):
    def test_forge_backfill_is_an_allowed_numeric_attribute(self):
        clean, dropped = events.sanitize({"forge.backfill": 1, "forge.nonsense": 1})
        self.assertEqual(clean, {"forge.backfill": 1})
        self.assertEqual(dropped, ["forge.nonsense"])

    def test_forge_backfill_rejects_text(self):
        self.assertEqual(events.sanitize({"forge.backfill": "yes"})[0], {})


class Status(unittest.TestCase):
    def setUp(self):
        self.state = fresh_state()

    def test_lists_running_spans_with_elapsed_minutes_and_marks_stale(self):
        write_spool(self.state, [
            rec("start", "task", "1" * 16, 1000.0),
            rec("start", "model.call", "2" * 16, 1000.0, task="T-1", attrs={"forge.hb": True}),
            rec("heartbeat", "model.call", "2" * 16, 1060.0),
            rec("start", "step.check", "3" * 16, 1000.0), rec("end", "step.check", "3" * 16, 1100.0)])
        s = obs.summary(now=1060 + 20 * 60, url=None)
        by = {r["name"]: r for r in s["running"]}
        self.assertEqual(sorted(by), ["model.call", "task"])
        self.assertEqual(by["task"]["elapsed_min"], 21)
        self.assertTrue(by["model.call"]["stale"])
        self.assertFalse(by["task"]["stale"])
        self.assertEqual(s["receiver"], None)

    def test_counts_spool_files_bytes_and_unshipped_records(self):
        rx = Receiver()
        self.addCleanup(rx.close)
        write_spool(self.state, [rec("point", "a", "1" * 16, 1), rec("point", "b", "2" * 16, 2)])
        s = obs.summary(now=10, url=rx.url)
        self.assertEqual((s["files"], s["unshipped"], s["receiver"]), (1, 2, rx.url))
        self.assertGreater(s["bytes"], 0)
        obs.ship(rx.url, now=10)
        self.assertEqual(obs.summary(now=11, url=rx.url)["unshipped"], 0)

    def test_dead_owner_is_flagged(self):
        write_spool(self.state, [rec("start", "model.call", "1" * 16, 1000.0, pid=2 ** 22 + 12345)])
        (r,) = obs.summary(now=1100, url=None)["running"]
        self.assertTrue(r["owner_dead"])
        write_spool(self.state, [rec("start", "model.call", "2" * 16, 1000.0, pid=os.getpid())], task="T-2")
        alive = [x for x in obs.summary(now=1100, url=None)["running"] if x["span_id"] == "2" * 16][0]
        self.assertFalse(alive["owner_dead"])

    def test_markdown_block_for_the_lane_status_note(self):
        write_spool(self.state, [rec("start", "model.call", "2" * 16, 1000.0, attrs={"forge.hb": True})])
        md = obs.render_md(obs.summary(now=1000 + 12 * 60, url=None))
        self.assertTrue(md.startswith("## Running now"))
        self.assertIn("model.call", md)
        self.assertIn("12 min", md)
        self.assertIn("STALE", md)
        self.assertIn("nothing running", obs.render_md(obs.summary(now=1, url=None, root=os.path.join(self.state, "none"))))


class Cli(unittest.TestCase):
    def setUp(self):
        self.state = fresh_state()
        self.rx = Receiver()
        self.addCleanup(self.rx.close)
        self.cfg = os.path.join(TMP, "cfg-%d.toml" % time.time_ns())
        open(self.cfg, "w").write(f'[obs]\notlp_url = "{self.rx.url}"\n')

    def obs(self, *args, cfg=True):
        env = dict(os.environ, FORGE_STATE_DIR=self.state)
        env.pop("FORGE_CONFIG", None)
        if cfg:
            env["FORGE_CONFIG"] = self.cfg
        else:
            env["FORGE_CONFIG"] = os.path.join(TMP, "missing.toml")
        r = subprocess.run([sys.executable, os.path.join(BIN, "obs"), *args], capture_output=True, text=True, env=env, timeout=30)
        return r

    def test_span_start_and_end_wrap_a_verifier_step_and_ship_pairs_them(self):
        a = self.obs("span-start", "step.verify", "--project", "p1", "--task", "T-1")
        self.assertEqual(a.returncode, 0, a.stderr)
        sid = a.stdout.strip()
        self.assertRegex(sid, r"^[0-9a-f]{16}$")
        b = self.obs("span-end", sid, "--project", "p1", "--task", "T-1", "--outcome", "pass", "--verdict", "pass")
        self.assertEqual(b.returncode, 0, b.stderr)
        s = self.obs("ship")
        self.assertEqual(s.returncode, 0, s.stderr)
        (sp,) = self.rx.spans()
        self.assertEqual((sp["name"], sp["spanId"], sp["attrs"]["verdict"], sp["attrs"]["outcome"]), ("step.verify", sid, "pass", "pass"))

    def test_span_start_with_a_parent_and_run(self):
        sid = self.obs("span-start", "lane", "--project", "p1", "--task", "_lanes", "--parent", "f" * 16, "--run", "2026-11-15T09:00:00Z",
                       "--attr", "lane=3", "--attr", "task_id=C-10").stdout.strip()
        r = json.loads(open(os.path.join(self.state, "events", "p1", "_lanes.jsonl")).readline())
        self.assertEqual((r["span_id"], r["parent_id"], r["attrs"]), (sid, "f" * 16, {"lane": 3, "task_id": "C-10"}))
        self.assertEqual(r["trace_id"], events.trace_id_for("p1", "_lanes", "2026-11-15T09:00:00Z"))

    def test_point_and_heartbeat_subcommands(self):
        self.assertEqual(self.obs("point", "driver.exit", "--project", "p1", "--task", "_lanes", "--attr", "reason=drained").returncode, 0)
        self.assertEqual(self.obs("heartbeat", "a" * 16, "--project", "p1", "--task", "_lanes").returncode, 0)
        types = [json.loads(l)["type"] for l in open(os.path.join(self.state, "events", "p1", "_lanes.jsonl"))]
        self.assertEqual(types, ["point", "heartbeat"])

    def test_attributes_off_the_allowlist_are_dropped(self):
        self.obs("point", "x", "--project", "p1", "--task", "T-1", "--attr", "prompt=" + MARKER, "--attr", "reason=drained")
        r = json.loads(open(os.path.join(self.state, "events", "p1", "T-1.jsonl")).readline())
        self.assertEqual(r["attrs"], {"reason": "drained"})

    def test_ship_without_a_configured_receiver_exits_zero(self):
        write_spool(self.state, [rec("point", "a", "1" * 16, 1)])
        r = self.obs("ship", cfg=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rx.bodies, [])

    def test_status_json_and_markdown(self):
        write_spool(self.state, [rec("start", "step.build", "1" * 16, time.time() - 120)])
        j = json.loads(self.obs("status", "--json").stdout)
        self.assertEqual([r["name"] for r in j["running"]], ["step.build"])
        self.assertEqual(j["receiver"], self.rx.url)
        self.assertIn("## Running now", self.obs("status", "--md").stdout)
        self.assertIn("step.build", self.obs("status").stdout)

    def test_every_subcommand_fails_open(self):
        env = dict(os.environ, FORGE_STATE_DIR=os.path.join(TMP, "nofile", "x"))
        open(os.path.join(TMP, "nofile"), "w").close()
        for args in (["ship"], ["status"], ["span-start", "a", "--project", "p", "--task", "t"], ["point", "a", "--project", "p", "--task", "t"]):
            r = subprocess.run([sys.executable, os.path.join(BIN, "obs"), *args], capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(r.returncode, 0, (args, r.stderr))


class Privacy(unittest.TestCase):
    def test_no_marker_in_the_spool_or_in_any_payload_that_leaves_the_machine(self):
        state = fresh_state()
        rx = Receiver()
        self.addCleanup(rx.close)
        bad = {k: MARKER for k in ("prompt", "diff", "stderr", "stdout", "model", "tool", "cmd", "reason", "outcome", "route", "reviewer", "decision",
                                   "error_class", "task_id", "input.value", "output.value", "llm.input_messages", "message.content")}
        with events.span("step.build", project="p1", task="T-1", attrs=dict(bad)) as s:
            s.set(**bad)
            s.heartbeat(min_interval=0)
            events.point("call.failed", project="p1", task="T-1", attrs=dict(bad))
        events.start("tool.Bash", project="p1", task="T-1", attrs=dict(bad))
        obs.ship(rx.url, now=time.time() + 5)
        self.assertTrue(rx.bodies)
        sent = json.dumps(rx.bodies)
        spooled = "".join(open(os.path.join(dp, f)).read() for dp, _, fs in os.walk(state) for f in fs)
        for blob in (sent, spooled):
            self.assertNotIn("SECRETMARKER", blob)
            self.assertNotIn("diff --git", blob)


if __name__ == "__main__":
    unittest.main()
