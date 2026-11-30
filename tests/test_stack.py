import json, os, re, signal, socket, subprocess, sys, tempfile, textwrap, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.realpath(os.path.join(HERE, "..", "bin"))
sys.path.insert(0, BIN)
from forgelib import stack  # noqa: E402

TMP = tempfile.mkdtemp(prefix="forge-stack-test-")

FAKE_PHOENIX = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, os, subprocess, sys, time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    here = os.path.dirname(os.path.abspath(__file__))
    mode = open(os.path.join(here, "phoenix.mode")).read().strip()
    json.dump({"argv": sys.argv[1:], "env": dict(os.environ)}, open(os.path.join(here, "phoenix.env.json"), "w"))
    if mode == "crash":
        print("boom: traceback follows", file=sys.stderr)
        sys.exit(3)
    if mode == "spawn":
        subprocess.Popen(["sleep", "300"])
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/healthz" else 404)
            self.end_headers()
        def log_message(self, *a):
            pass
    if mode == "hang":
        time.sleep(300)
    ThreadingHTTPServer((os.environ["PHOENIX_HOST"], int(os.environ["PHOENIX_PORT"])), H).serve_forever()
''')

FAKE_OTELCOL = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, os, re, sys
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    here = os.path.dirname(os.path.abspath(__file__))
    cfg = sys.argv[sys.argv.index("--config") + 1]
    text = open(cfg).read()
    open(os.path.join(here, "otelcol.cfg.txt"), "w").write(text)
    port = int(re.search(r"endpoint: 127\\.0\\.0\\.1:(\\d+)", text).group(1))
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length") or 0))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")
        def log_message(self, *a):
            pass
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
''')

FAKE_UI = textwrap.dedent('''\
    #!/usr/bin/env python3
    import sys
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    port = int(sys.argv[sys.argv.index("--port") + 1])
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"[]")
        def log_message(self, *a):
            pass
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
''')


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def put(path, text, mode=0o755):
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, mode)


class StackCase(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(dir=TMP)
        self.fake = os.path.join(self.d, "fake")
        self.state = os.path.join(self.d, "state")
        os.makedirs(self.fake)
        put(os.path.join(self.fake, "phoenix"), FAKE_PHOENIX)
        put(os.path.join(self.fake, "otelcol"), FAKE_OTELCOL)
        self.mode("ok")
        self.ports = {"phoenix": free_port(), "grpc": free_port(), "otlp": free_port(), "ui": free_port()}
        self.config = os.path.join(self.d, "config.toml")
        put(self.config, textwrap.dedent(f'''\
            [stack]
            phoenix_bin = "phoenix"
            otelcol_bin = "otelcol"
            otelcol_config = "{self.d}/otel/config.yaml"
            phoenix_dir = "{self.d}/phx"
            otlp_port = {self.ports["otlp"]}
            wait_s = 4
            [phoenix]
            port = {self.ports["phoenix"]}
            grpc_port = {self.ports["grpc"]}
            [ui]
            port = {self.ports["ui"]}
            [vault]
            path = "{self.d}/vault"
            '''), 0o644)
        self.env = dict(os.environ, FORGE_CONFIG=self.config, FORGE_STATE_DIR=self.state, PATH=self.fake + os.pathsep + os.environ["PATH"],
                        ZAI_API_TOKEN="SECRET-should-never-reach-a-child", PYTHONDONTWRITEBYTECODE="1")
        self.addCleanup(self.cleanup)

    def mode(self, m):
        put(os.path.join(self.fake, "phoenix.mode"), m, 0o644)

    def stack(self, *args, timeout=60):
        return subprocess.run([sys.executable, os.path.join(BIN, "stack"), *args], env=self.env, capture_output=True, text=True, timeout=timeout)

    def pidrec(self, name):
        with open(os.path.join(self.state, "stack", name + ".pid")) as f:
            return json.load(f)

    def cleanup(self):
        self.stack("down")
        for pf in ("phoenix", "otelcol", "ui"):
            try:
                os.kill(self.pidrec(pf)["pid"], signal.SIGKILL)
            except Exception:
                pass


class Up(StackCase):
    def test_up_starts_phoenix_and_collector_with_the_right_env_and_config(self):
        r = self.stack("up")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"phoenix\s+ok\s+started, healthy")
        self.assertRegex(r.stdout, r"otelcol\s+ok\s+started, healthy")
        env = json.load(open(os.path.join(self.fake, "phoenix.env.json")))
        self.assertEqual(env["argv"], ["serve"])
        for k, v in {"PHOENIX_HOST": "127.0.0.1", "PHOENIX_PORT": str(self.ports["phoenix"]), "PHOENIX_GRPC_PORT": str(self.ports["grpc"]),
                     "PHOENIX_TELEMETRY_ENABLED": "false", "PHOENIX_ALLOW_EXTERNAL_RESOURCES": "false",
                     "PHOENIX_DISABLE_MODEL_COST_AUTO_UPDATE": "true", "PHOENIX_WORKING_DIR": os.path.join(self.d, "phx")}.items():
            self.assertEqual(env["env"].get(k), v, k)
        cfg = open(os.path.join(self.d, "otel", "config.yaml")).read()
        self.assertIn(f"endpoint: 127.0.0.1:{self.ports['otlp']}", cfg)
        self.assertIn(f"endpoint: http://127.0.0.1:{self.ports['phoenix']}", cfg)
        self.assertIn("otlp_http/phoenix:", cfg)
        self.assertIn("encoding: proto", cfg)
        self.assertNotIn("otlphttp", cfg)
        self.assertTrue(os.path.isdir(os.path.join(self.d, "phx")))

    def test_children_get_a_minimal_env_with_no_secrets(self):
        self.stack("up")
        env = json.load(open(os.path.join(self.fake, "phoenix.env.json")))["env"]
        self.assertNotIn("ZAI_API_TOKEN", env)
        self.assertNotIn("SECRET-should-never-reach-a-child", json.dumps(env))

    def test_pid_files_and_logs_live_under_the_state_dir(self):
        self.stack("up")
        for n in ("phoenix", "otelcol"):
            self.assertTrue(self.pidrec(n)["pid"] > 1)
            self.assertTrue(os.path.exists(os.path.join(self.state, "stack", n + ".log")))

    def test_up_twice_changes_nothing(self):
        self.stack("up")
        before = (self.pidrec("phoenix")["pid"], self.pidrec("otelcol")["pid"])
        r = self.stack("up")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("already up", r.stdout)
        self.assertEqual((self.pidrec("phoenix")["pid"], self.pidrec("otelcol")["pid"]), before)

    def test_a_crashed_child_is_reported_with_its_log_and_the_collector_is_not_started(self):
        self.mode("crash")
        r = self.stack("up")
        self.assertEqual(r.returncode, 1)
        self.assertRegex(r.stdout, r"phoenix\s+FAIL\s+exited before it was healthy")
        self.assertIn("boom", r.stdout)
        self.assertRegex(r.stdout, r"otelcol\s+FAIL\s+not started: phoenix is down")
        self.assertFalse(os.path.exists(os.path.join(self.state, "stack", "phoenix.pid")))
        self.assertFalse(os.path.exists(os.path.join(self.state, "stack", "otelcol.pid")))

    def test_a_service_that_never_turns_healthy_fails_up(self):
        self.mode("hang")
        r = self.stack("up", timeout=90)
        self.assertEqual(r.returncode, 1)
        self.assertRegex(r.stdout, r"phoenix\s+FAIL\s+not healthy after 4s")

    def test_a_stale_pid_file_is_cleaned_and_the_service_starts(self):
        gone = subprocess.Popen(["true"])
        gone.wait()
        os.makedirs(os.path.join(self.state, "stack"))
        put(os.path.join(self.state, "stack", "phoenix.pid"), json.dumps({"pid": gone.pid, "match": os.path.join(self.fake, "phoenix")}), 0o600)
        r = self.stack("up")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotEqual(self.pidrec("phoenix")["pid"], gone.pid)
        self.assertRegex(self.stack("status").stdout, r"phoenix\s+up")

    def test_a_pid_file_whose_pid_was_reused_is_stale_and_that_process_is_left_alone(self):
        other = subprocess.Popen(["sleep", "120"])
        self.addCleanup(other.kill)
        os.makedirs(os.path.join(self.state, "stack"))
        put(os.path.join(self.state, "stack", "phoenix.pid"), json.dumps({"pid": other.pid, "match": os.path.join(self.fake, "phoenix"), "start_ticks": stack._proc_start(other.pid)}), 0o600)
        self.assertRegex(self.stack("status").stdout, r"phoenix\s+stale pid file")
        self.assertEqual(self.stack("up").returncode, 0)
        self.assertIsNone(other.poll(), "up must not touch an unrelated process")
        self.stack("down")
        self.assertIsNone(other.poll(), "down must not touch an unrelated process")

    def test_a_port_held_by_something_else_is_refused(self):
        sk = socket.socket()
        sk.bind(("127.0.0.1", self.ports["phoenix"]))
        sk.listen(1)
        self.addCleanup(sk.close)
        r = self.stack("up")
        self.assertEqual(r.returncode, 1)
        self.assertRegex(r.stdout, rf"phoenix\s+FAIL\s+port {self.ports['phoenix']} is already in use by something else")

    def test_a_missing_executable_says_how_to_install_it(self):
        os.unlink(os.path.join(self.fake, "otelcol"))
        r = self.stack("up")
        self.assertEqual(r.returncode, 1)
        self.assertRegex(r.stdout, r"otelcol\s+FAIL\s+not started: install it per reference/stack.md")
        self.assertRegex(r.stdout, r"phoenix\s+ok")

    def test_ui_is_started_when_bin_ui_exists(self):
        bindir = os.path.join(self.d, "bin")
        os.makedirs(bindir)
        put(os.path.join(bindir, "ui"), FAKE_UI)
        old = {k: os.environ.get(k) for k in ("FORGE_STATE_DIR", "FORGE_CONFIG", "PATH")}
        os.environ.update(FORGE_STATE_DIR=self.state, FORGE_CONFIG=self.config, PATH=self.env["PATH"])
        self.addCleanup(lambda: [os.environ.__setitem__(k, v) if v is not None else os.environ.pop(k, None) for k, v in old.items()])
        s = stack.settings({"stack": {"phoenix_bin": "phoenix", "otelcol_bin": "otelcol", "otelcol_config": f"{self.d}/otel/config.yaml",
                                      "phoenix_dir": f"{self.d}/phx", "otlp_port": self.ports["otlp"], "wait_s": 4},
                            "phoenix": {"port": self.ports["phoenix"], "grpc_port": self.ports["grpc"]}, "ui": {"port": self.ports["ui"]}})
        self.addCleanup(stack.down)
        res = {r["name"]: r for r in stack.up(s, bindir)}
        self.assertTrue(all(r["ok"] for r in res.values()), res)
        self.assertIn("healthy", res["ui"]["detail"])
        rows = {r["name"]: r for r in stack.status(s, bindir)}
        self.assertEqual({k: v["state"] for k, v in rows.items()}, {"phoenix": "up", "otelcol": "up", "ui": "up"})

    def test_the_real_bin_ui_comes_up_with_the_stack(self):
        r = self.stack("up")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"ui\s+ok\s+started, healthy")
        self.assertRegex(self.stack("status").stdout, r"ui\s+up\s+\d+\s+" + str(self.ports["ui"]))

    def test_without_bin_ui_the_stack_still_comes_up(self):
        s = stack.settings({"stack": {"phoenix_bin": "phoenix", "otelcol_bin": "otelcol", "otelcol_config": f"{self.d}/otel/config.yaml",
                                      "phoenix_dir": f"{self.d}/phx", "otlp_port": self.ports["otlp"], "wait_s": 4},
                            "phoenix": {"port": self.ports["phoenix"], "grpc_port": self.ports["grpc"]}, "ui": {"port": self.ports["ui"]}})
        os.environ.update(FORGE_STATE_DIR=self.state, PATH=self.env["PATH"])
        self.addCleanup(stack.down)
        empty = os.path.join(self.d, "emptybin")
        os.makedirs(empty)
        res = {r["name"]: r for r in stack.up(s, empty)}
        self.assertTrue(all(r["ok"] for r in res.values()), res)
        self.assertIn("bin/ui is not in this checkout yet", res["ui"]["detail"])


class Status(StackCase):
    def test_status_lists_each_service_with_pid_port_and_memory(self):
        self.stack("up")
        rows = {r["name"]: r for r in json.loads(self.stack("status", "--json").stdout)}
        self.assertEqual(rows["phoenix"]["state"], "up")
        self.assertEqual(rows["phoenix"]["port"], self.ports["phoenix"])
        self.assertEqual(rows["phoenix"]["pid"], self.pidrec("phoenix")["pid"])
        self.assertGreater(rows["phoenix"]["rss_mb"], 0)
        self.assertEqual(rows["otelcol"]["port"], self.ports["otlp"])
        text = self.stack("status").stdout
        self.assertRegex(text, r"phoenix\s+up\s+\d+\s+" + str(self.ports["phoenix"]))

    def test_status_when_nothing_runs(self):
        rows = {r["name"]: r["state"] for r in json.loads(self.stack("status", "--json").stdout)}
        self.assertEqual(rows["phoenix"], "down")
        self.assertEqual(rows["otelcol"], "down")


class Down(StackCase):
    def test_down_stops_everything_and_leaves_no_process(self):
        self.stack("up")
        pids = [self.pidrec("phoenix")["pid"], self.pidrec("otelcol")["pid"]]
        r = self.stack("down")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("processes left: 0", r.stdout)
        for p in pids:
            self.assertEqual(stack.group_members(p), [])
        self.assertEqual([f for f in os.listdir(os.path.join(self.state, "stack")) if f.endswith(".pid")], [])
        self.assertFalse(stack.port_in_use(self.ports["phoenix"]))
        self.assertFalse(stack.port_in_use(self.ports["otlp"]))

    def test_down_also_stops_what_the_service_spawned(self):
        self.mode("spawn")
        self.stack("up")
        pid = self.pidrec("phoenix")["pid"]
        self.assertGreaterEqual(len(stack.group_members(pid)), 2, "fixture: phoenix should have a child")
        r = self.stack("down")
        self.assertIn("processes left: 0", r.stdout, r.stdout)
        self.assertEqual(stack.group_members(pid), [])

    def test_down_with_nothing_running_is_fine(self):
        r = self.stack("down")
        self.assertEqual(r.returncode, 0)
        self.assertIn("processes left: 0", r.stdout)

    def test_down_then_up_works_again(self):
        self.stack("up")
        self.stack("down")
        self.assertEqual(self.stack("up").returncode, 0)


class LegacyPidRecords(StackCase):
    """Astra v2-fixes major 2: records written by master carry no start_ticks. After the upgrade they must still be stoppable and
    adoptable, but only after the process identity is checked, so a reused pid is never signalled."""

    def strip_ticks(self, name):
        rec = self.pidrec(name)
        rec.pop("start_ticks")
        put(os.path.join(self.state, "stack", name + ".pid"), json.dumps(rec), 0o600)
        return rec

    def test_down_stops_services_started_by_master(self):
        self.assertEqual(self.stack("up").returncode, 0)
        pids = [self.strip_ticks("phoenix")["pid"], self.strip_ticks("otelcol")["pid"]]
        r = self.stack("down")
        self.assertIn("processes left: 0", r.stdout, r.stdout)
        for p in pids:
            self.assertEqual(stack.group_members(p), [])
        self.assertFalse(stack.port_in_use(self.ports["phoenix"]))

    def test_up_adopts_services_started_by_master_instead_of_hitting_busy_ports(self):
        self.assertEqual(self.stack("up").returncode, 0)
        pid = self.strip_ticks("phoenix")["pid"]
        r = self.stack("up")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"phoenix\s+ok\s+already up")
        self.assertNotIn("already in use", r.stdout)
        self.assertEqual(self.pidrec("phoenix")["pid"], pid)
        self.assertIsInstance(self.pidrec("phoenix").get("start_ticks"), int, "the record is migrated to the new format")

    def legacy(self, **over):
        p = subprocess.Popen(["sleep", "120"], start_new_session=True)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        rec = {"pid": p.pid, "match": "sleep", "started": round(time.time(), 3), "port": 1}
        rec.update(over)
        os.makedirs(os.path.join(self.state, "stack"), exist_ok=True)
        put(os.path.join(self.state, "stack", "phoenix.pid"), json.dumps(rec), 0o600)
        return p

    def test_a_legacy_record_with_a_matching_process_is_migrated(self):
        p = self.legacy()
        with mock.patch.dict(os.environ, {"FORGE_STATE_DIR": self.state}):
            rec = stack._read_pid("phoenix")
        self.assertEqual(rec["start_ticks"], stack._proc_start(p.pid))
        self.assertEqual(self.pidrec("phoenix")["start_ticks"], rec["start_ticks"])

    def test_a_legacy_record_whose_pid_now_runs_something_else_is_not_adopted_or_signalled(self):
        p = self.legacy(match="/not/in/the/command/line")
        self.assertRegex(self.stack("status").stdout, r"phoenix\s+down")
        self.stack("down")
        self.assertIsNone(p.poll(), "down must not signal a process whose identity does not match")

    def test_a_legacy_record_older_than_the_process_is_a_reused_pid(self):
        p = self.legacy(started=round(time.time() - 3600, 3))
        self.stack("down")
        self.assertIsNone(p.poll(), "a start time far from the record's started stamp means the pid was reused")

    def test_a_legacy_record_without_a_started_stamp_is_not_adopted(self):
        p = self.legacy()
        rec = self.pidrec("phoenix")
        rec.pop("started")
        put(os.path.join(self.state, "stack", "phoenix.pid"), json.dumps(rec), 0o600)
        self.stack("down")
        self.assertIsNone(p.poll())


class Alive(unittest.TestCase):
    """Regression: `up` once judged a just-started Phoenix dead because the kernel briefly showed the parent's command line after exec,
    removed its pid file and leaked the process."""

    def setUp(self):
        self.p = subprocess.Popen(["sleep", "60"])
        self.addCleanup(self.p.kill)

    def test_a_process_started_moments_ago_is_ours_even_if_its_command_line_does_not_match_yet(self):
        rec = {"pid": self.p.pid, "match": "/not/in/the/command/line", "started": time.time(), "start_ticks": stack._proc_start(self.p.pid)}
        stack._children.pop(self.p.pid, None)
        self.assertTrue(stack.alive(rec))

    def test_an_old_pid_file_whose_command_line_does_not_match_is_stale(self):
        rec = {"pid": self.p.pid, "match": "/not/in/the/command/line", "started": time.time() - 60, "start_ticks": stack._proc_start(self.p.pid)}
        stack._children.pop(self.p.pid, None)
        self.assertFalse(stack.alive(rec))

    def test_a_child_we_spawned_is_alive_until_it_exits(self):
        stack._children[self.p.pid] = self.p
        rec = {"pid": self.p.pid, "match": "/not/in/the/command/line", "started": time.time() - 60}
        self.assertTrue(stack.alive(rec))
        self.p.kill()
        self.p.wait()
        self.assertFalse(stack.alive(rec))
        stack._children.pop(self.p.pid, None)


class Config(unittest.TestCase):
    def test_defaults_match_the_handoff(self):
        s = stack.settings({})
        self.assertEqual((s["phoenix_port"], s["phoenix_grpc_port"], s["otlp_port"], s["ui_port"]), (6006, 4317, 4318, 7070))
        self.assertTrue(s["otelcol_bin"].endswith(".local/share/forge/otelcol/otelcol"))
        self.assertTrue(s["otelcol_config"].endswith(".local/share/forge/otelcol/config.yaml"))
        self.assertTrue(s["phoenix_dir"].endswith(".local/share/forge/phoenix"))

    def test_otelcol_yaml_is_the_handoff_config(self):
        y = stack.otelcol_yaml(stack.settings({}))
        for want in ("endpoint: 127.0.0.1:4318", "otlp_http/phoenix:", "endpoint: http://127.0.0.1:6006", "encoding: proto", "compression: gzip",
                     "level: none", "exporters: [otlp_http/phoenix]"):
            self.assertIn(want, y)
        self.assertIsNone(re.search(r"0\.0\.0\.0", y))


if __name__ == "__main__":
    unittest.main()
