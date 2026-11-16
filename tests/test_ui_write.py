"""The UI's writes (slice 2): POST /api/command and /api/task/fields. A write needs the per-start token and the server's own Origin; kill and
gate decisions also need `confirmed`; a field edit is refused with 409 when the note changed since the page read it; every write leaves a
content-free line in the activity log."""
import http.client, json, os, sys, threading, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ui as tu  # noqa: E402
from forgelib import lanes, uiserver, vault  # noqa: E402


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = tu.Fixture()
        cls.srv = uiserver.make_server(0, cls.f.cfg, now=tu.NOW)
        cls.port = cls.srv.server_port
        cls.token = cls.srv.token
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        os.environ["FORGE_STATE_DIR"] = self.f.state

    def req(self, method, path, body=None, token="ok", origin="ok", host=None, ctype="application/json", raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
        c.putrequest(method, path, skip_host=True)
        c.putheader("Host", host or f"127.0.0.1:{self.port}")
        if token is not None:
            c.putheader("X-Forge-Token", self.token if token == "ok" else token)
        if origin is not None:
            c.putheader("Origin", f"http://127.0.0.1:{self.port}" if origin == "ok" else origin)
        if ctype:
            c.putheader("Content-Type", ctype)
        c.putheader("Content-Length", str(len(data)))
        c.endheaders(data)
        r = c.getresponse()
        out = r.read()
        c.close()
        try:
            return r.status, json.loads(out)
        except ValueError:
            return r.status, out

    def inbox(self):
        d = os.path.join(tu.TMP and self.f.state, "lanes", "proj", "inbox")
        return sorted(f for f in os.listdir(d) if f.endswith(".json")) if os.path.isdir(d) else []

    def inbox_rec(self, name):
        return json.load(open(os.path.join(self.f.state, "lanes", "proj", "inbox", name)))

    def activity(self):
        p = os.path.join(self.f.state, "ui", "activity.jsonl")
        return [json.loads(x) for x in open(p)] if os.path.exists(p) else []

    def note_path(self, tid="C-03"):
        return os.path.join(self.f.vault, "Forge", "proj", "tasks", f"{tid}-x.md")


class Refusals(Base):
    CMD = {"project": "proj", "cmd": "pause", "task": "C-02"}

    def test_a_write_without_the_token_or_with_a_wrong_one_is_refused_and_writes_nothing(self):
        before = self.inbox()
        for token in (None, "wrong", ""):
            self.assertEqual(self.req("POST", "/api/command", self.CMD, token=token)[0], 403, token)
            self.assertEqual(self.req("POST", "/api/task/fields", {"project": "proj", "task": "C-03", "sha": "x", "fields": {"tier": 3}}, token=token)[0], 403)
        self.assertEqual(self.inbox(), before)

    def test_a_wrong_or_missing_origin_is_refused(self):
        for origin in (None, "http://evil.example", "http://127.0.0.1:1", "null", f"https://127.0.0.1:{self.port}"):
            self.assertEqual(self.req("POST", "/api/command", self.CMD, origin=origin)[0], 403, origin)

    def test_localhost_origin_on_the_servers_port_is_fine(self):
        self.assertEqual(self.req("POST", "/api/command", self.CMD, origin=f"http://localhost:{self.port}")[0], 200)

    def test_a_foreign_host_header_is_refused(self):
        self.assertEqual(self.req("POST", "/api/command", self.CMD, host="evil.example:80")[0], 403)

    def test_only_json_and_a_small_body(self):
        self.assertEqual(self.req("POST", "/api/command", ctype="text/plain", raw=b"{}")[0], 415)
        self.assertEqual(self.req("POST", "/api/command", raw=b"x" * 70000)[0], 413)
        self.assertEqual(self.req("POST", "/api/command", raw=b"{not json")[0], 400)
        self.assertEqual(self.req("POST", "/api/command", raw=b"[1]")[0], 400)

    def test_other_methods_and_other_paths_stay_405(self):
        for m in ("PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"):
            self.assertEqual(self.req(m, "/api/command", {})[0], 405, m)
        for path in ("/api/board?project=proj", "/", "/api/nope"):
            code, _ = self.req("POST", path, {})
            self.assertEqual(code, 405, path)

    def test_refused_writes_are_logged_without_content(self):
        n = len(self.activity())
        self.req("POST", "/api/command", {"project": "proj", "cmd": "pause", "task": "C-02", "args": {"x": "SECRET_ARG"}}, token="wrong")
        rows = self.activity()[n:]
        self.assertEqual([r["outcome"] for r in rows], ["refused: token"])
        self.assertNotIn("SECRET_ARG", json.dumps(rows))


class Commands(Base):
    def test_pause_resume_relaunch_and_tier_take_a_single_click(self):
        before = set(self.inbox())
        for cmd, args in (("pause", {}), ("resume", {}), ("relaunch", {}), ("tier", {"tier": 3})):
            code, out = self.req("POST", "/api/command", {"project": "proj", "cmd": cmd, "task": "C-02", "args": args})
            self.assertEqual((code, out["queued"]), (200, True), cmd)
        new = [self.inbox_rec(n) for n in sorted(set(self.inbox()) - before)]
        self.assertEqual(sorted(r["cmd"] for r in new), ["pause", "relaunch", "resume", "tier"])
        self.assertTrue(all(r["by"] == "ui" and r["task"] == "C-02" for r in new))
        self.assertEqual(next(r for r in new if r["cmd"] == "tier")["args"], {"tier": 3})

    def test_kill_and_gate_are_refused_without_confirmed_and_write_nothing(self):
        before = self.inbox()
        for body in ({"cmd": "kill", "task": "C-02"}, {"cmd": "kill", "task": "C-02", "confirmed": False}, {"cmd": "kill", "task": "C-02", "confirmed": "yes"},
                     {"cmd": "gate", "task": "C-07", "args": {"decision": "approve"}}):
            code, out = self.req("POST", "/api/command", dict(body, project="proj"))
            self.assertEqual(code, 400, body)
            self.assertIn("confirmed", out["error"])
        self.assertEqual(self.inbox(), before)

    def test_confirmed_kill_and_gate_are_queued_with_the_flag(self):
        before = set(self.inbox())
        self.assertEqual(self.req("POST", "/api/command", {"project": "proj", "cmd": "kill", "task": "C-02", "confirmed": True})[0], 200)
        self.assertEqual(self.req("POST", "/api/command", {"project": "proj", "cmd": "gate", "task": "C-07", "args": {"decision": "reject"}, "confirmed": True})[0], 200)
        new = [self.inbox_rec(n) for n in sorted(set(self.inbox()) - before)]
        self.assertTrue(all(r["confirmed"] is True for r in new))
        self.assertEqual(sorted(r["cmd"] for r in new), ["gate", "kill"])

    def test_bad_requests(self):
        for body, code in (({"project": "proj", "cmd": "explode", "task": "C-02"}, 400), ({"project": "nope", "cmd": "pause", "task": "C-02"}, 404),
                           ({"project": "proj", "cmd": "pause"}, 400), ({"project": "proj", "cmd": "pause", "task": "../etc"}, 400),
                           ({"project": "proj", "cmd": "tier", "task": "C-02", "args": {"tier": 9}}, 400),
                           ({"project": "proj", "cmd": "tier", "task": "C-02", "args": {"tier": "x"}}, 400),
                           ({"project": "proj", "cmd": "gate", "task": "C-07", "args": {"decision": "maybe"}, "confirmed": True}, 400),
                           ({"project": "proj", "cmd": "pause", "task": "C-02", "args": "x"}, 400)):
            self.assertEqual(self.req("POST", "/api/command", body)[0], code, body)

    def test_drain_and_stop_need_no_task(self):
        self.assertEqual(self.req("POST", "/api/command", {"project": "proj", "cmd": "drain"})[0], 200)

    def test_the_result_is_readable_once_the_scheduler_has_answered(self):
        code, out = self.req("POST", "/api/command", {"project": "proj", "cmd": "pause", "task": "C-02"})
        cid = out["id"]
        self.assertEqual(self.req("GET", f"/api/command?project=proj&id={cid}", token=None, origin=None)[1]["outcome"], "pending")
        done = os.path.join(self.f.state, "lanes", "proj", "inbox", "done")
        os.makedirs(done, exist_ok=True)
        json.dump({"id": cid, "cmd": "pause", "outcome": "ok"}, open(os.path.join(done, cid + ".json"), "w"))
        self.assertEqual(self.req("GET", f"/api/command?project=proj&id={cid}", token=None, origin=None)[1]["outcome"], "ok")
        self.assertEqual(self.req("GET", "/api/command?project=proj&id=../x", token=None, origin=None)[0], 400)

    def test_every_write_is_logged_with_action_target_and_outcome_only(self):
        n = len(self.activity())
        self.req("POST", "/api/command", {"project": "proj", "cmd": "pause", "task": "C-02", "args": {"note": "SECRET_ARG"}})
        row = self.activity()[n]
        self.assertEqual(set(row), {"ts", "action", "target", "outcome"})
        self.assertEqual((row["action"], row["target"], row["outcome"]), ("command", "pause C-02", "queued"))
        self.assertNotIn("SECRET_ARG", json.dumps(self.activity()))


class Fields(Base):
    def read(self, tid="C-03"):
        return self.req("GET", f"/api/task?project=proj&id={tid}", token=None, origin=None)[1]["task"]

    def sha(self, tid="C-03"):
        return self.req("GET", f"/api/task?project=proj&id={tid}", token=None, origin=None)[1]["note_sha"]

    def post(self, fields, sha=None, tid="C-03", **kw):
        return self.req("POST", "/api/task/fields", {"project": "proj", "task": tid, "sha": sha or self.sha(tid), "fields": fields}, **kw)

    def test_the_task_payload_carries_the_notes_hash_and_controls_are_on(self):
        out = self.req("GET", "/api/task?project=proj&id=C-03", token=None, origin=None)[1]
        self.assertEqual(out["note_sha"], vault.sha256_file(self.note_path()))
        self.assertEqual(out["controls"], {"enabled": True})

    def test_an_edit_rewrites_only_the_listed_keys_and_keeps_the_body(self):
        before = open(self.note_path()).read()
        code, out = self.post({"status": "blocked", "tier": 3, "blocked_by": ["C-01", "C-02"], "roles": ["R1"], "skills": ["o/r:skills/k1"]})
        self.assertEqual(code, 200, out)
        after = open(self.note_path()).read()
        fm = vault.read_note(self.note_path())[0]
        self.assertEqual((fm["status"], fm["tier"], fm["blocked_by"], fm["roles"], fm["skills"]), ("blocked", 3, ["C-01", "C-02"], ["R1"], ["o/r:skills/k1"]))
        self.assertEqual(after.split("---\n", 2)[2], before.split("---\n", 2)[2])
        self.assertIn("tokens_total: 1234", after)  # keys that were not sent are untouched
        self.assertEqual(out["note_sha"], vault.sha256_file(self.note_path()))
        self.assertEqual(self.read()["tier"], 3)

    def test_a_note_changed_in_obsidian_since_the_page_read_it_is_a_409_and_is_not_overwritten(self):
        sha = self.sha("C-04")
        p = self.note_path("C-04")
        text = open(p).read()
        open(p, "w").write(text.replace("tier: 2", "tier: 2\nobsidian_edit: yes"))
        code, out = self.post({"tier": 4}, sha=sha, tid="C-04")
        self.assertEqual(code, 409)
        self.assertIn("changed in Obsidian, reload", out["error"])
        self.assertIn("obsidian_edit: yes", open(p).read())
        self.assertEqual(vault.read_note(p)[0]["tier"], 2)

    def test_only_the_allow_list_and_valid_values(self):
        before = open(self.note_path()).read()
        for fields in ({"pr": "http://x"}, {"blocked_reason": "x"}, {"needs_user": True}, {"status": "weird"}, {"tier": 0}, {"tier": 5}, {"tier": "2"},
                       {"blocked_by": "C-01"}, {"blocked_by": ["not an id"]}, {"roles": [1]}, {"skills": ["x" * 300]}, {"roles": ['a"b']}, {}):
            code, _ = self.post(fields)
            self.assertEqual(code, 400, fields)
        self.assertEqual(open(self.note_path()).read(), before)

    def test_a_missing_task_is_404_and_a_missing_hash_is_400(self):
        self.assertEqual(self.req("POST", "/api/task/fields", {"project": "proj", "task": "C-77", "sha": "0" * 64, "fields": {"tier": 3}})[0], 404)
        self.assertEqual(self.req("POST", "/api/task/fields", {"project": "proj", "task": "C-03", "fields": {"tier": 3}})[0], 400)

    def test_the_activity_line_names_the_keys_not_the_values(self):
        n = len(self.activity())
        self.post({"roles": ["SECRET_ROLE_NAME"]}, tid="C-05")
        row = self.activity()[n]
        self.assertEqual((row["action"], row["target"]), ("task.fields", "C-05 roles"))
        self.assertNotIn("SECRET_ROLE_NAME", json.dumps(self.activity()))

    def test_a_refused_edit_does_not_touch_the_file(self):
        before = open(self.note_path("C-06")).read()
        self.post({"tier": 3}, tid="C-06", origin="http://evil.example")
        self.assertEqual(open(self.note_path("C-06")).read(), before)


class Page(Base):
    def test_the_token_is_embedded_in_the_page_and_is_new_for_each_server(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/", headers={"Host": f"127.0.0.1:{self.port}"})
        html = c.getresponse().read().decode()
        c.close()
        self.assertIn(f'<meta name="forge-token" content="{self.token}">', html)
        self.assertNotIn("__FORGE_TOKEN__", html)
        other = uiserver.make_server(0, self.f.cfg, now=tu.NOW)
        try:
            self.assertNotEqual(other.token, self.token)
            self.assertGreaterEqual(len(self.token), 32)
        finally:
            other.server_close()

    def test_the_token_is_not_served_anywhere_else(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        for path in ("/app.js", "/actions.js", "/api/projects", "/api/activity"):
            c.request("GET", path, headers={"Host": f"127.0.0.1:{self.port}"})
            self.assertNotIn(self.token.encode(), c.getresponse().read(), path)
        c.close()


class Gates(Base):
    def test_waiting_gates_are_listed_with_their_options(self):
        d = os.path.join(self.f.state, "gates", "proj")
        os.makedirs(d, exist_ok=True)
        json.dump({"gate": "G3", "task": "C-07", "node": "g3", "summary": "irreversible: drop in db/x.sql", "options": ["approve", "reject"], "asked_at": "2026-11-16T10:00:00Z",
                   "secret_extra": "SECRET_PROMPT"}, open(os.path.join(d, "C-07-g3.json"), "w"))
        open(os.path.join(d, "broken.json"), "w").write("{nope")
        code, out = self.req("GET", "/api/gates?project=proj", token=None, origin=None)
        self.assertEqual(code, 200)
        self.assertEqual(out["gates"], [{"gate": "G3", "task": "C-07", "node": "g3", "summary": "irreversible: drop in db/x.sql", "options": ["approve", "reject"],
                                         "asked_at": "2026-11-16T10:00:00Z"}])
        self.assertEqual(self.req("GET", "/api/gates", token=None, origin=None)[0], 400)


if __name__ == "__main__":
    unittest.main()
