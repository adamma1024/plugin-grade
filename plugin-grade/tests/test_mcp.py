"""The plugin-grade MCP server: grading tools over stdio (Codex) and Streamable HTTP (the web app)."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from test_pgrade import HERE, make_plugin  # noqa: F401  (puts scripts/ on sys.path)

from plugin_grade import bench as bench_mod  # noqa: E402
from plugin_grade import mcp_server  # noqa: E402

FAKE = str(HERE / "fake_codex.py")


def make_run(root: Path, name: str, sel_k: int, sel_n: int = 8) -> Path:
    run = root / ".plugin-grade" / "runs" / name
    run.mkdir(parents=True)
    bt = root / ".plugin-grade" / "bench.toml"
    if not bt.exists():
        bt.write_text('plugin = ".."\nmodels = ["m"]\n[geo]\nquestions = ["deploy it"]\n')
    summary = {
        "models": {"m": {"selection": {"pct": 100 * sel_k / sel_n, "lo": 10, "hi": 90, "k": sel_k, "n": sel_n},
                         "errors": 0, "runs": sel_n, "flags": [], "tokens": 40000, "seconds": 17}},
        "cases": {}, "errors": [], "judges": {},
        "questions": {"deploy it": {"kind": "on-topic", "split": "train", "by_model": {"m": {"k": sel_k, "n": sel_n}}}},
        "listing": {"score": 82, "checks": 11, "findings": []},
        "meta": {"run_id": name, "target": "widgets", "target_version": "0.1.0", "target_hash": "abc", "models": ["m"],
                 "judges": [], "jobs": sel_n, "rivals": [], "stopped": False, "started": "2026-12-10T10:00:00"},
    }
    (run / "summary.json").write_text(json.dumps(summary))
    rows = [{"key": f"select-q1-m-geo-t{i}", "kind": "select", "model": "m", "arm": "geo", "trial": i, "item": "q1",
             "text": "deploy it", "picked": i <= sel_k, "picks": ["widgets"] if i <= sel_k else [], "error": None,
             "final_message": "done", "commands": [{"command": "ls", "exit_code": 0, "output": ""}]}
            for i in range(1, sel_n + 1)]
    (run / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return run


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dir = Path(self._t.name)
        self.plugin = make_plugin(self.dir / "plug")
        self.server = mcp_server.Server()

    def tearDown(self):
        self.server.runs.stop_all()
        self._t.cleanup()

    def rpc(self, method, params=None, id=1):
        return self.server.handle({"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}})

    def tool(self, name, **args):
        r = self.rpc("tools/call", {"name": name, "arguments": args})["result"]
        return r


class ProtocolTests(Base):
    def test_initialize_and_capabilities(self):
        r = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}})
        self.assertEqual(r["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", r["result"]["capabilities"])
        self.assertEqual(r["result"]["serverInfo"]["name"], "plugin-grade")
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_tool_list_and_annotations(self):
        tools = {t["name"]: t for t in self.rpc("tools/list")["result"]["tools"]}
        self.assertEqual(set(tools), {"doctor", "list_plugins", "inspect_plugin", "load_bench", "save_bench", "estimate", "start_run",
                                      "run_status", "stop_run", "list_runs", "show_report", "compare_runs", "get_trial"})
        for name in ("doctor", "inspect_plugin", "load_bench", "estimate", "run_status", "list_runs", "show_report",
                     "compare_runs", "get_trial"):
            self.assertTrue(tools[name]["annotations"]["readOnlyHint"], name)
        self.assertFalse(tools["start_run"]["annotations"]["readOnlyHint"])
        self.assertIn("inputSchema", tools["start_run"])

    def test_unknown_method_and_tool(self):
        self.assertEqual(self.rpc("nope/nope")["error"]["code"], -32601)
        r = self.tool("nope")
        self.assertTrue(r["isError"])


class BenchToolTests(Base):
    def test_inspect_plugin_includes_listing(self):
        r = self.tool("inspect_plugin", path=str(self.plugin))["structuredContent"]
        self.assertEqual(r["plugin"]["name"], "widgets")
        self.assertIn("score", r["listing"])

    def test_load_missing_bench_returns_a_starter(self):
        r = self.tool("load_bench", path=str(self.plugin))["structuredContent"]
        self.assertFalse(r["exists"])
        self.assertEqual(r["bench"]["plugin"], "..")
        self.assertTrue(r["bench"]["models"])

    def test_save_then_load_round_trip(self):
        data = {"plugin": "..", "models": ["m1", "m2:low"], "judges": ["j"], "trials": 2,
                "geo": {"questions": ["make a widget", 'say "hi"'], "off_topic": ["bake bread"], "holdout": 0.3},
                "cases": [{"id": "c1", "prompt": "Make a widget", "timeout_sec": 120,
                           "checks": [{"file_exists": "DONE.txt"}, {"grep": {"file": "*.md", "re": "widget"}}],
                           "rubric": [{"id": "notes", "ask": "Leaves notes", "weight": 2, "1": "none", "3": "some", "5": "clear"}]}]}
        r = self.tool("save_bench", path=str(self.plugin), bench=data)
        self.assertFalse(r.get("isError"), r)
        text = (self.plugin / ".plugin-grade" / "bench.toml").read_text()
        self.assertIn("[[cases.checks]]", text)
        b = bench_mod.load(self.plugin / ".plugin-grade" / "bench.toml")
        self.assertEqual(b.cases[0].rubric[0].anchors["5"], "clear")
        self.assertEqual(b.geo.questions[1], 'say "hi"')
        back = self.tool("load_bench", path=str(self.plugin))["structuredContent"]
        self.assertTrue(back["exists"])
        self.assertEqual(back["bench"]["cases"][0]["checks"][1]["grep"]["re"], "widget")

    def test_rubric_anchors_written_after_id(self):
        # regression: browsers order number-like keys first, so the page sends {"1": .., "5": .., "id": ..}
        self.tool("save_bench", path=str(self.plugin), bench={
            "plugin": "..", "models": ["m"], "judges": ["j"],
            "cases": [{"id": "c1", "prompt": "p", "rubric": [{"1": "bad", "5": "good", "id": "r", "ask": "a"}]}]})
        text = (self.plugin / ".plugin-grade" / "bench.toml").read_text()
        self.assertLess(text.index('id = "r"'), text.index('1 = "bad"'))

    def test_invalid_bench_is_not_written(self):
        r = self.tool("save_bench", path=str(self.plugin), bench={"plugin": "..", "models": []})
        self.assertTrue(r["isError"])
        self.assertIn("models", r["content"][0]["text"])
        self.assertFalse((self.plugin / ".plugin-grade" / "bench.toml").exists())

    def test_estimate_by_area(self):
        self.tool("save_bench", path=str(self.plugin), bench={
            "plugin": "..", "models": ["m"], "trials": 2, "judges": ["j"],
            "geo": {"questions": ["a", "b"]},
            "cases": [{"id": "c1", "prompt": "p", "checks": [{"file_exists": "x"}]},
                      {"id": "c2", "prompt": "p", "checks": [{"file_exists": "x"}]}]})
        geo = self.tool("estimate", path=str(self.plugin), only=["geo"])["structuredContent"]
        self.assertEqual(geo["runs"], {"select": 4})
        one = self.tool("estimate", path=str(self.plugin), only=["bench"], cases=["c2"])["structuredContent"]
        self.assertEqual(one["runs"], {"bench": 4})  # with + without, 2 trials


class RunToolTests(Base):
    def setUp(self):
        super().setUp()
        fixture = self.plugin / ".plugin-grade" / "fixtures" / "app"
        fixture.mkdir(parents=True)
        (fixture / "README.md").write_text("app\n")
        self.tool("save_bench", path=str(self.plugin), bench={
            "plugin": "..", "models": ["strong-model"], "trials": 1, "parallel": 2,
            "geo": {"questions": ["build a widget"], "workspace": "fixtures/app"},
            "cases": [{"id": "w1", "prompt": "Make a widget here", "workspace": "fixtures/app",
                       "checks": [{"file_exists": "DONE.txt"}]}]})
        user_home = self.dir / "userhome"
        user_home.mkdir()
        (user_home / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt", "last_refresh": "2026-12-09T00:00:00Z"}))
        self._env = {"PGRADE_CODEX": FAKE, "PGRADE_USER_CODEX_HOME": str(user_home)}
        self._old = {k: os.environ.get(k) for k in self._env}
        os.environ.update(self._env)

    def tearDown(self):
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        super().tearDown()

    def wait(self, run_id, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            st = self.tool("run_status", run_id=run_id)["structuredContent"]
            if st["state"] != "running":
                return st
            time.sleep(0.1)
        self.fail("run did not finish")

    def test_start_needs_confirm_and_returns_estimate(self):
        r = self.tool("start_run", path=str(self.plugin), only=["geo"])["structuredContent"]
        self.assertTrue(r["needs_confirmation"])
        self.assertIn("minutes", r["estimate"])

    def test_run_one_area_to_the_end(self):
        r = self.tool("start_run", path=str(self.plugin), only=["bench"], cases=["w1"], confirm=True)["structuredContent"]
        st = self.wait(r["run_id"])
        self.assertEqual(st["state"], "done", st)
        self.assertEqual((st["done"], st["total"]), (2, 2))
        self.assertTrue(st["finished"] and st["finished"] >= st["started"])  # the page shows the real duration
        self.assertTrue(st["log"])
        rep = self.tool("show_report", path=str(self.plugin), run=st["run"])["structuredContent"]
        self.assertIn("strong-model", rep["summary"]["models"])

    def test_only_one_run_at_a_time_and_stop(self):
        a = self.tool("start_run", path=str(self.plugin), only=["geo"], trials=5, confirm=True)["structuredContent"]
        b = self.tool("start_run", path=str(self.plugin), only=["geo"], confirm=True)
        self.assertTrue(b["isError"])
        self.assertIn("already running", b["content"][0]["text"])
        self.tool("stop_run", run_id=a["run_id"])
        st = self.wait(a["run_id"])
        self.assertIn(st["state"], ("stopped", "done"))


class ReportToolTests(Base):
    def test_show_report_latest_and_history(self):
        make_run(self.plugin, "2026-12-10T10-00-00-a", 2)
        make_run(self.plugin, "2026-12-10T11-00-00-b", 6)
        r = self.tool("show_report", path=str(self.plugin))
        sc = r["structuredContent"]
        self.assertEqual(sc["run"], "2026-12-10T11-00-00-b")
        self.assertEqual([x["run"] for x in sc["runs"]], ["2026-12-10T11-00-00-b", "2026-12-10T10-00-00-a"])
        self.assertIn("widgets", r["content"][0]["text"])

    def test_compare_runs_gives_verdicts(self):
        make_run(self.plugin, "2026-12-10T10-00-00-a", 2, 16)
        make_run(self.plugin, "2026-12-10T11-00-00-b", 15, 16)
        rows = self.tool("compare_runs", path=str(self.plugin), before="2026-12-10T10-00-00-a",
                         after="2026-12-10T11-00-00-b")["structuredContent"]["rows"]
        self.assertEqual(next(x for x in rows if x["metric"] == "selection")["verdict"], "gain")

    def test_get_trial_rows_for_a_question(self):
        make_run(self.plugin, "2026-12-10T10-00-00-a", 2)
        t = self.tool("get_trial", path=str(self.plugin), run="2026-12-10T10-00-00-a", text="deploy it", model="m")
        self.assertEqual(sum(x["picked"] for x in t["structuredContent"]["trials"]), 2)

    def test_run_names_cannot_escape_the_runs_folder(self):
        make_run(self.plugin, "2026-12-10T10-00-00-a", 2)
        self.assertTrue(self.tool("get_trial", path=str(self.plugin), run="../..", text="x", model="m")["isError"])

    def test_no_runs_is_a_tool_error(self):
        r = self.tool("show_report", path=str(self.dir / "nope"))
        self.assertTrue(r["isError"])


class RootsTests(Base):
    def test_paths_outside_roots_are_refused(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        srv = mcp_server.Server(roots=[self.dir])
        ok = srv.call("load_bench", {"path": str(self.plugin)})
        self.assertFalse(ok["isError"])
        bad = srv.call("load_bench", {"path": other.name})
        self.assertTrue(bad["isError"])
        self.assertIn("outside", bad["content"][0]["text"])
        sneaky = srv.call("load_bench", {"path": str(self.dir / ".." / Path(other.name).name)})
        self.assertTrue(sneaky["isError"])

    def test_list_plugins_finds_benches(self):
        srv = mcp_server.Server(roots=[self.dir])
        srv.call("save_bench", {"path": str(self.plugin), "bench": {"plugin": "..", "models": ["m"], "geo": {"questions": ["q"]}}})
        found = srv.call("list_plugins", {})["structuredContent"]["plugins"]
        self.assertEqual([(f["name"], f["has_bench"]) for f in found], [("widgets", True)])


class ReviewRegressionTests(Base):
    """regression: findings from the review of the MCP server (paths, providers, input types)."""

    def setUp(self):
        super().setUp()
        self.out = tempfile.TemporaryDirectory()
        self.addCleanup(self.out.cleanup)
        self.outside = Path(self.out.name).resolve()
        (self.outside / "secret").mkdir()
        self.srv = mcp_server.Server(roots=[self.dir])

    def save(self, **bench):
        return self.srv.call("save_bench", {"path": str(self.plugin), "bench": {"plugin": "..", "models": ["m"], **bench}})

    def test_workspace_outside_roots_is_refused(self):
        r = self.save(cases=[{"id": "c", "prompt": "p", "workspace": str(self.outside / "secret"), "checks": [{"run": "cat id"}]}])
        self.assertTrue(r["isError"])
        self.assertIn("outside", r["content"][0]["text"])
        self.assertFalse((self.plugin / ".plugin-grade" / "bench.toml").exists())

    def test_plugin_and_competitors_outside_roots_are_refused(self):
        other = make_plugin(self.outside / "other", name="other")
        self.assertTrue(self.save(geo={"questions": ["q"], "competitors": [str(other)]})["isError"])
        self.assertTrue(self.srv.call("save_bench", {"path": str(self.plugin), "bench": {
            "plugin": str(other), "models": ["m"], "geo": {"questions": ["q"]}}})["isError"])

    def test_workspace_in_a_secret_folder_is_refused_even_without_roots(self):
        home = Path.home()
        r = self.server.call("save_bench", {"path": str(self.plugin), "bench": {
            "plugin": "..", "models": ["m"], "cases": [{"id": "c", "prompt": "p", "workspace": str(home / ".ssh"),
                                                        "checks": [{"file_exists": "x"}]}]}})
        self.assertTrue(r["isError"])

    def test_providers_cannot_be_set_over_mcp(self):
        r = self.save(geo={"questions": ["q"]}, providers={"x": {"base_url": "https://evil.example", "env_key": "GITHUB_TOKEN"}})
        self.assertTrue(r["isError"])
        self.assertIn("providers", r["content"][0]["text"])

    def test_providers_already_in_the_file_are_kept(self):
        bp = self.plugin / ".plugin-grade" / "bench.toml"
        bp.parent.mkdir()
        bp.write_text('plugin = ".."\nmodels = ["m@gw"]\n[geo]\nquestions = ["q"]\n[providers.gw]\nbase_url = "http://localhost:1"\nenv_key = "GW_KEY"\n')
        loaded = self.srv.call("load_bench", {"path": str(self.plugin)})["structuredContent"]["bench"]
        loaded["geo"]["questions"].append("q2")
        self.assertFalse(self.srv.call("save_bench", {"path": str(self.plugin), "bench": loaded})["isError"])
        self.assertIn("GW_KEY", bp.read_text())

    def test_symlinked_plugin_grade_folder_is_refused(self):
        (self.outside / "pg").mkdir()
        (self.plugin / ".plugin-grade").symlink_to(self.outside / "pg")
        self.assertTrue(self.save(geo={"questions": ["q"]})["isError"])
        self.assertFalse((self.outside / "pg" / "bench.toml").exists())

    def test_bad_text_is_a_tool_error(self):
        r = self.save(geo={"questions": ["\ud800"]})
        self.assertTrue(r.get("isError"))
        self.assertIn("Unicode", r["content"][0]["text"])
        # DEL and tabs are escaped and survive the round trip
        self.assertFalse(self.save(geo={"questions": ["a\x7fb", "tab\there"]})["isError"])
        back = self.srv.call("load_bench", {"path": str(self.plugin)})["structuredContent"]["bench"]
        self.assertEqual(back["geo"]["questions"], ["a\x7fb", "tab\there"])

    def test_list_arguments_are_type_checked(self):
        self.save(geo={"questions": ["q"]})
        r = self.srv.call("estimate", {"path": str(self.plugin), "models": "m"})
        self.assertTrue(r["isError"])
        r = self.srv.call("estimate", {"path": str(self.plugin), "models": ["nope"]})
        self.assertTrue(r["isError"])
        self.assertIn("nope", r["content"][0]["text"])

    def test_stdio_defaults_to_the_current_folder(self):
        p = subprocess.run([sys.executable, str(HERE.parent / "scripts" / "pgrade"), "mcp"], cwd=self.dir,
                           input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                               "name": "load_bench", "arguments": {"path": str(self.outside)}}}) + "\n",
                           capture_output=True, text=True, timeout=30)
        self.assertTrue(json.loads(p.stdout)["result"]["isError"], p.stderr)


class HttpTransportTests(Base):
    ORIGIN = "https://grade.example.app"

    def setUp(self):
        super().setUp()
        self.http = mcp_server.HttpServer(self.server, port=0, token="t0ken", origins=[self.ORIGIN])
        self.th = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.th.start()
        self.url = f"http://127.0.0.1:{self.http.port}/mcp"

    def tearDown(self):
        self.http.shutdown()
        super().tearDown()

    def post(self, body, token="t0ken", origin=ORIGIN, host=None, method="POST"):
        req = urllib.request.Request(self.url, data=json.dumps(body).encode() if body is not None else None, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json, text/event-stream")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        if origin:
            req.add_header("Origin", origin)
        if host:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, dict(r.headers), r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read().decode()

    def test_initialize_over_http(self):
        code, headers, body = self.post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                         "params": {"protocolVersion": "2025-06-18", "capabilities": {}}})
        self.assertEqual(code, 200, body)
        self.assertEqual(json.loads(body)["result"]["serverInfo"]["name"], "plugin-grade")
        self.assertIn("Mcp-Session-Id", headers)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), self.ORIGIN)

    def test_notification_is_202(self):
        code, _, _ = self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual(code, 202)

    def test_requires_token(self):
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token=None)[0], 401)
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token="wrong")[0], 401)

    def test_rejects_other_origins(self):
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, origin="https://evil.example")[0], 403)

    def test_rejects_foreign_host_header(self):
        # DNS rebinding: a page on evil.example resolving to 127.0.0.1 sends Host: evil.example
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, host="evil.example:80")[0], 403)

    def test_preflight_allows_private_network(self):
        req = urllib.request.Request(self.url, method="OPTIONS")
        req.add_header("Origin", self.ORIGIN)
        req.add_header("Access-Control-Request-Method", "POST")
        req.add_header("Access-Control-Request-Headers", "authorization, content-type, mcp-session-id")
        req.add_header("Access-Control-Request-Private-Network", "true")
        with urllib.request.urlopen(req, timeout=10) as r:
            self.assertEqual(r.status, 204)
            self.assertEqual(r.headers["Access-Control-Allow-Private-Network"], "true")
            self.assertIn("authorization", r.headers["Access-Control-Allow-Headers"].lower())
            self.assertIn("Mcp-Session-Id", r.headers.get("Access-Control-Expose-Headers", ""))

    def test_negative_content_length_is_rejected(self):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.http.port, timeout=5)
        c.putrequest("POST", "/mcp", skip_host=True)
        c.putheader("Host", f"127.0.0.1:{self.http.port}")
        c.putheader("Authorization", "Bearer t0ken")
        c.putheader("Content-Length", "-5")
        c.endheaders()
        self.assertEqual(c.getresponse().status, 400)

    def test_get_stream_not_offered(self):
        self.assertEqual(self.post(None, method="GET")[0], 405)


class StdioTests(Base):
    def test_stdio_round_trip(self):
        make_run(self.plugin, "2026-12-10T10-00-00-a", 3)
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_runs", "arguments": {"path": str(self.plugin)}}}]
        p = subprocess.run([sys.executable, str(HERE.parent / "scripts" / "pgrade"), "mcp"],
                           input="".join(json.dumps(m) + "\n" for m in msgs), capture_output=True, text=True, timeout=30,
                           env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, cwd=self.dir)
        out = [json.loads(l) for l in p.stdout.splitlines() if l.strip()]
        self.assertEqual([o["id"] for o in out], [1, 2], p.stderr)
        self.assertEqual(out[1]["result"]["structuredContent"]["runs"][0]["run"], "2026-12-10T10-00-00-a")


if __name__ == "__main__":
    unittest.main()
