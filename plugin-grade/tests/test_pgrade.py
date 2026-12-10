import json
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

from plugin_grade import bench, checks, codexenv, judge, score, trace  # noqa: E402
from plugin_grade import plugin as plugin_mod  # noqa: E402
from plugin_grade.cli import main  # noqa: E402


def make_plugin(root: Path, name="widgets", desc="Build widgets", skill="make-widget"):
    (root / ".codex-plugin").mkdir(parents=True)
    (root / ".codex-plugin" / "plugin.json").write_text(json.dumps(
        {"name": name, "version": "0.1.0", "description": desc, "skills": "./skills/",
         "interface": {"displayName": name.capitalize()}}))
    d = root / "skills" / skill
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {skill}\ndescription: Use for {desc}.\n---\nWrite NOTE.md.\n")
    return root


class Tmp(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dir = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def bench(self, body: str) -> Path:
        make_plugin(self.dir / "plug")
        p = self.dir / "plug" / ".plugin-grade" / "bench.toml"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(body))
        return p


class BenchTests(Tmp):
    def test_loads_full_bench(self):
        p = self.bench("""
            plugin = ".."
            models = ["gpt-6.2-sol", "gpt-6-luna:low", "sonnet@gw"]
            judges = ["gpt-6.2-astra"]
            [providers.gw]
            base_url = "https://example.invalid/v1"
            [geo]
            questions = ["make a widget", "widget please"]
            off_topic = ["bake bread"]
            holdout = 0.5
            [[cases]]
            id = "w1"
            prompt = "Make a widget"
            [[cases.checks]]
            file_exists = "NOTE.md"
            [[cases.rubric]]
            id = "notes"
            ask = "Writes notes"
            weight = 2
            "5" = "clear notes"
        """)
        b = bench.load(p)
        self.assertEqual([m.model for m in b.models], ["gpt-6.2-sol", "gpt-6-luna", "sonnet"])
        self.assertEqual(b.models[1].effort, "low")
        self.assertEqual(b.models[2].provider, "gw")
        self.assertEqual(b.cases[0].rubric[0].anchors, {"5": "clear notes"})
        self.assertEqual(b.plugin, (self.dir / "plug").resolve())
        self.assertIsNone(b.geo.workspace)

    def test_estimate_uses_measured_costs_of_earlier_runs(self):
        # regression: fixed guesses priced a 5-minute run at 11 minutes (bench cases assumed 150 s each).
        p = self.bench("""
            plugin = ".."
            models = ["m"]
            parallel = 1
            [geo]
            questions = ["make a widget", "build a widget"]
        """)
        b = bench.load(p)
        from plugin_grade.runner import Options, plan, estimate
        jobs = plan(b, Options(only={"geo"}, trials=5))
        first = estimate(b, jobs, 1)
        self.assertEqual(first["basis"], "defaults (no earlier run)")
        run = p.parent / "runs" / "2026-01-01T00-00-00"
        run.mkdir(parents=True)
        rows = [{"kind": "select", "seconds": 30, "tokens": 50_000, "error": None}] * 4 + \
               [{"kind": "select", "seconds": None, "tokens": None, "error": "timed out"}]
        (run / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        est = estimate(b, jobs, 1)
        self.assertEqual(est["runs"], {"select": 10})
        self.assertEqual(est["tokens"], 500_000)
        self.assertEqual(est["minutes"], 5.0)
        self.assertIn("measured", est["basis"])

    def test_geo_workspace(self):
        # regression: discovery trials ran in an empty folder, so models often stopped at
        # "the workspace is empty" before choosing any skill.
        (self.dir / "plug" / ".plugin-grade" / "fixtures" / "app").mkdir(parents=True, exist_ok=True) if (self.dir / "plug").exists() else None
        p = self.bench("""
            plugin = ".."
            models = ["m"]
            [geo]
            questions = ["make a widget"]
            workspace = "fixtures/app"
        """)
        (p.parent / "fixtures" / "app").mkdir(parents=True)
        b = bench.load(p)
        self.assertEqual(b.geo.workspace, (p.parent / "fixtures" / "app").resolve())
        from plugin_grade.runner import Options, plan
        jobs = plan(b, Options(only={"geo"}))
        self.assertTrue(jobs and all(j.workspace == b.geo.workspace for j in jobs))
        (p.parent / "fixtures" / "app").rmdir()
        with self.assertRaises(bench.BenchError) as cm:
            bench.load(p)
        self.assertIn("geo.workspace", str(cm.exception))

    def test_errors_say_how_to_fix(self):
        cases = {
            'plugin = ".."\nmodels = ["m:turbo"]\n[geo]\nquestions=["q"]': "effort",
            'plugin = ".."\nmodels = ["m"]': "neither",
            'plugin = ".."\nmodels = ["m"]\n[[cases]]\nid="a"\nprompt="p"': "at least one check",
            'plugin = ".."\nmodels = ["m"]\n[[cases]]\nid="a"\nprompt="p"\n[[cases.rubric]]\nid="r"\nask="x"': "judge",
            'plugin = ".."\nmodels = ["m@nope"]\n[geo]\nquestions=["q"]': "providers.nope",
            'plugin = "../missing"\nmodels = ["m"]': "not a folder",
        }
        for body, needle in cases.items():
            with self.subTest(needle=needle):
                p = self.dir / f"b{abs(hash(body))}.toml"
                make_plugin(self.dir / "plug") if not (self.dir / "plug").exists() else None
                p.write_text(body.replace('".."', f'"{self.dir / "plug"}"').replace('"../missing"', f'"{self.dir / "missing"}"'))
                with self.assertRaises(bench.BenchError) as cm:
                    bench.load(p)
                self.assertIn(needle, str(cm.exception))

    def test_split_is_stable(self):
        qs = [f"question {i}" for i in range(200)]
        a = [bench.split_of(q, 0.3) for q in qs]
        self.assertEqual(a, [bench.split_of(q, 0.3) for q in qs])
        self.assertTrue(30 < a.count("holdout") < 90)
        self.assertEqual(bench.split_of("x", 0), "train")


SAMPLE = [
    '{"type":"thread.started","thread_id":"x"}',
    '{"type":"item.completed","item":{"id":"i0","type":"agent_message","text":"I\'m using the `hello:secret-word` skill."}}',
    '{"type":"item.completed","item":{"id":"i1","type":"command_execution","command":"/bin/zsh -lc \'cat /tmp/h/.codex/plugins/cache/pgrade/hello/0.0.1/skills/secret-word/SKILL.md\'","aggregated_output":"...","exit_code":0,"status":"completed"}}',
    '{"type":"item.completed","item":{"id":"i2","type":"agent_message","text":"PAPAYA-42"}}',
    '{"type":"turn.completed","usage":{"input_tokens":29203,"cached_input_tokens":22784,"output_tokens":144}}',
]


class TraceTests(unittest.TestCase):
    info = {"hello": {"skills": ["secret-word"], "mcp": ["hello-mcp"]}, "rival": {"skills": ["x"], "mcp": []}}

    def test_pick_from_real_event_shape(self):
        t = trace.parse(SAMPLE, self.info)
        self.assertEqual(t.picks, ["hello"])
        self.assertEqual(t.final_message, "PAPAYA-42")
        self.assertEqual(t.tokens, 29203 + 144)
        self.assertEqual(t.breaches, [])

    def test_pick_order_and_mcp(self):
        lines = ['{"type":"item.completed","item":{"type":"command_execution","command":"cat /h/plugins/cache/pgrade/rival/1/skills/x/SKILL.md"}}',
                 '{"type":"item.completed","item":{"type":"mcp_tool_call","server":"hello-mcp","tool":"t"}}']
        self.assertEqual(trace.parse(lines, self.info).picks, ["rival", "hello"])

    def test_unknown_mcp_server_is_a_breach(self):
        lines = ['{"type":"item.completed","item":{"type":"mcp_tool_call","server":"codex_apps","tool":"sites.create_site"}}']
        t = trace.parse(lines, self.info)
        self.assertEqual(t.breaches, ["codex_apps"])
        self.assertEqual(t.picks, [])

    def test_codex_builtin_resource_tools_are_not_a_breach(self):
        # regression: Codex reports its own list_mcp_resources / list_mcp_resource_templates tools under
        # server "codex"; counting them as a foreign server stopped a whole run (seen with gpt-6.2-sol).
        ev = '{"type":"item.completed","item":{"type":"mcp_tool_call","server":"codex","tool":"%s","arguments":%s}}'
        lines = [ev % ("list_mcp_resources", "{}"), ev % ("list_mcp_resource_templates", "{}")]
        t = trace.parse(lines, self.info)
        self.assertEqual((t.breaches, t.picks), ([], []))

    def test_codex_builtin_reading_a_plugin_server_counts_as_a_pick(self):
        ev = '{"type":"item.completed","item":{"type":"mcp_tool_call","server":"codex","tool":"read_mcp_resource","arguments":{"server":"%s","uri":"x://y"}}}'
        self.assertEqual(trace.parse([ev % "hello-mcp"], self.info).picks, ["hello"])
        self.assertEqual(trace.parse([ev % "codex_apps"], self.info).breaches, ["codex_apps"])

    def test_codex_builtin_with_odd_arguments_fails_closed(self):
        ev = '{"type":"item.completed","item":{"type":"mcp_tool_call","server":"codex","tool":"read_mcp_resource","arguments":%s}}'
        self.assertEqual(trace.parse([ev % '"codex_apps"'], self.info).breaches, ["codex"])
        self.assertEqual(trace.parse([ev % '{"server": 5}'], self.info).breaches, ["5"])

    def test_other_tools_on_a_server_named_codex_are_still_a_breach(self):
        lines = ['{"type":"item.completed","item":{"type":"mcp_tool_call","server":"codex","tool":"deploy_site","arguments":{}}}']
        self.assertEqual(trace.parse(lines, self.info).breaches, ["codex"])

    def test_foreign_plugin_read_is_flagged(self):
        # regression: a skill from the account catalog (openai-curated-remote) was read inside a
        # sealed home and went unnoticed, so it competed with the plugins under test.
        lines = ['{"type":"item.completed","item":{"type":"command_execution","command":"cat /h/.codex/plugins/cache/openai-curated-remote/sites/1.2.5/skills/SKILL.md"}}',
                 '{"type":"item.completed","item":{"type":"command_execution","command":"cat /h/.codex/plugins/cache/pgrade/hello/0.1.0/skills/secret-word/SKILL.md"}}']
        t = trace.parse(lines, self.info)
        self.assertEqual(t.foreign, ["sites@openai-curated-remote"])
        self.assertEqual(t.picks, ["hello"])

    def test_mentions_in_order_whole_words(self):
        c = {"widgets": ["Widgets", "widgets"], "rivalkit": ["rivalkit"], "kit": ["kit"]}
        self.assertEqual(trace.mentions("Use rivalkit, then Widgets.", c), ["rivalkit", "widgets"])


class LintTests(Tmp):
    def test_bare_plugin_gets_named_findings(self):
        from plugin_grade import lint
        root = make_plugin(self.dir / "p")
        (root / "skills" / "make-widget" / "SKILL.md").write_text("---\nname: make-widget\ndescription: Widget builder.\n---\n")
        res = lint.check(plugin_mod.load(root))
        ids = {f["id"] for f in res["findings"]}
        for want in ("short_description", "keywords", "default_prompt", "category", "skill_trigger"):
            self.assertIn(want, ids)
        self.assertLess(res["score"], 100)
        self.assertTrue(all(f["fix"] for f in res["findings"]))

    def test_complete_plugin_scores_full(self):
        from plugin_grade import lint
        root = make_plugin(self.dir / "p")
        m = root / ".codex-plugin" / "plugin.json"
        data = json.loads(m.read_text())
        data["keywords"] = ["widget"]
        data["interface"].update(shortDescription="Build widgets", category="Developer Tools", defaultPrompt=["Build a widget"])
        m.write_text(json.dumps(data))
        md = root / "skills" / "make-widget" / "SKILL.md"
        md.write_text("---\nname: make-widget\ndescription: Build a widget from a sketch. Use when the user asks for a widget.\n---\nDo it.\n")
        res = lint.check(plugin_mod.load(root))
        self.assertEqual(res["findings"], [])
        self.assertEqual(res["score"], 100)

    def test_overlapping_skills_flagged(self):
        from plugin_grade import lint
        root = make_plugin(self.dir / "p")
        for name in ("deploy-a", "deploy-b"):
            d = root / "skills" / name
            d.mkdir()
            (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Deploy the web app to staging and return the URL. Use when the user asks to deploy.\n---\n")
        ids = [f["id"] for f in lint.check(plugin_mod.load(root))["findings"]]
        self.assertIn("skill_overlap", ids)


class CheckTests(Tmp):
    def test_kinds(self):
        (self.dir / "a.txt").write_text("hello E1004\n")
        C = bench.Check
        res = checks.run_all([
            C("run", "test -f a.txt"), C("run", "exit 3"),
            C("grep", {"file": "*.txt", "re": r"E\d{4}"}), C("not_grep", {"file": "*.txt", "re": "TODO"}),
            C("file_exists", "missing.md"), C("output_contains", "deployed"), C("output_regex", r"^URL: https://")],
            self.dir, "Deployed!\nURL: https://x")
        self.assertEqual([r["passed"] for r in res], [True, False, True, True, False, True, True])


class ScoreTests(unittest.TestCase):
    def test_wilson_edges(self):
        pct, lo, hi = score.wilson(0, 10)
        self.assertEqual(pct, 0)
        self.assertEqual(lo, 0)
        self.assertGreater(hi, 20)
        self.assertEqual(score.wilson(0, 0), (None, None, None))

    def test_row_score_weights(self):
        self.assertAlmostEqual(score.row_score(0.5, 100, {"checks": 1, "rubric": 1}), 75)
        self.assertAlmostEqual(score.row_score(1.0, None, {"checks": 1, "rubric": 3}), 100)
        self.assertIsNone(score.row_score(None, None, {}))

    def test_lift_gain_and_tie(self):
        def rows(arm, vals):
            return [{"kind": "bench", "model": "m", "arm": arm, "item": "c", "score": v, "all_pass": v > 50, "key": f"{arm}{i}"} for i, v in enumerate(vals)]
        s = score.summarize(rows("with", [90, 92, 88, 91]) + rows("without", [40, 42, 38, 41]), ["m"], "t", bench.DEFAULT_PASS)
        self.assertEqual(s["models"]["m"]["lift"]["verdict"], "gain")
        s = score.summarize(rows("with", [90, 10, 60]) + rows("without", [80, 20, 50]), ["m"], "t", bench.DEFAULT_PASS)
        self.assertEqual(s["models"]["m"]["lift"]["verdict"], "tie")

    def test_lift_is_paired_by_case(self):
        # regression: lift used an unpaired interval, so a steady +10 on cases of very different
        # difficulty read as a tie. Pairing by case must call it a gain.
        def rows(arm, case, vals):
            return [{"kind": "bench", "model": "m", "arm": arm, "item": case, "score": v, "all_pass": True,
                     "key": f"{arm}{case}{i}"} for i, v in enumerate(vals)]
        rs = (rows("with", "easy", [92, 90]) + rows("without", "easy", [82, 80])
              + rows("with", "hard", [32, 30]) + rows("without", "hard", [22, 20])
              + rows("with", "mid", [61, 59]) + rows("without", "mid", [51, 49]))
        lift = score.summarize(rs, ["m"], "t", bench.DEFAULT_PASS)["models"]["m"]["lift"]
        self.assertAlmostEqual(lift["mean"], 10)
        self.assertEqual(lift["verdict"], "gain")
        self.assertGreater(lift["lo"], 0)
        self.assertEqual(lift["cases"], 3)

    def test_lift_interval_is_deterministic(self):
        def rows(arm, vals):
            return [{"kind": "bench", "model": "m", "arm": arm, "item": f"c{i % 3}", "score": v, "key": f"{arm}{i}"}
                    for i, v in enumerate(vals)]
        rs = rows("with", [70, 40, 90, 65, 45, 85]) + rows("without", [60, 50, 70, 55, 35, 80])
        a = score.summarize(rs, ["m"], "t", bench.DEFAULT_PASS)["models"]["m"]["lift"]
        b = score.summarize(rs, ["m"], "t", bench.DEFAULT_PASS)["models"]["m"]["lift"]
        self.assertEqual((a["lo"], a["hi"]), (b["lo"], b["hi"]))

    def test_errors_left_out_and_flags(self):
        rs = [{"kind": "select", "model": "m", "arm": "geo", "item": "q1", "text": "q", "picked": False, "installed": ["t"], "key": "a"},
              {"kind": "select", "model": "m", "arm": "geo", "item": "q1", "text": "q", "picked": True, "installed": ["t"], "key": "b", "error": "timed out"}]
        s = score.summarize(rs, ["m"], "t", bench.DEFAULT_PASS)
        self.assertEqual(s["models"]["m"]["selection"]["n"], 1)
        self.assertIn("selection", s["models"]["m"]["flags"])
        self.assertEqual(len(s["errors"]), 1)


class JudgeTests(unittest.TestCase):
    case = bench.Case("c", "p", None, [], [bench.Criterion("a", "x", 3), bench.Criterion("b", "y", 1)], 60)

    def test_parse_requires_every_line(self):
        with self.assertRaises(ValueError):
            judge.parse_verdict(json.dumps({"criteria": [{"id": "a", "score": 5, "evidence": "e"}], "summary": ""}), self.case)

    def test_rubric_score_scale(self):
        v = [{"scores": {"a": 5, "b": 1}}, {"scores": {"a": 5, "b": 1}}]
        self.assertAlmostEqual(judge.rubric_score(self.case, v), 75)
        self.assertIsNone(judge.rubric_score(self.case, []))

    def test_prompt_is_blind(self):
        text = judge.prompt(self.case, "reply", "diff", [], [])
        self.assertNotIn("with plugin", text.lower())
        self.assertNotIn("gpt", text.lower())


class AuthTests(Tmp):
    def auth(self, lr):
        return json.dumps({"auth_mode": "chatgpt", "last_refresh": lr, "tokens": {"refresh_token": lr}})

    def setup_bridge(self):
        src = self.dir / "user"
        src.mkdir()
        (src / "auth.json").write_text(self.auth("2026-12-01T00:00:00Z"))
        os.environ.pop("CODEX_API_KEY", None)
        b = codexenv.AuthBridge(src)
        homes = [self.dir / "h1", self.dir / "h2"]
        for h in homes:
            h.mkdir()
            b.give(h)
        return src, b, homes

    def test_refreshed_token_is_written_back_and_copies_removed(self):
        src, b, homes = self.setup_bridge()
        (homes[1] / "auth.json").write_text(self.auth("2026-12-09T00:00:00Z"))
        b.sync_back()
        self.assertIn("2026-12-09", (src / "auth.json").read_text())
        self.assertFalse(any((h / "auth.json").exists() for h in homes))

    def test_later_copies_get_the_refreshed_login(self):
        # Refresh tokens rotate: once one trial refreshes, later trials must start from the new token.
        src, b, homes = self.setup_bridge()
        (homes[0] / "auth.json").write_text(self.auth("2026-12-09T00:00:00Z"))
        b.sync_one(homes[0] / "auth.json")
        self.assertFalse((homes[0] / "auth.json").exists())
        later = self.dir / "h3"
        b.give(later)
        self.assertIn("2026-12-09", (later / "auth.json").read_text())
        b.sync_back()
        self.assertIn("2026-12-09", (src / "auth.json").read_text())

    def test_user_change_wins(self):
        src, b, homes = self.setup_bridge()
        (homes[0] / "auth.json").write_text(self.auth("2026-12-09T00:00:00Z"))
        (src / "auth.json").write_text(self.auth("2026-12-10T00:00:00Z"))
        notes = b.sync_back()
        self.assertIn("2026-12-10", (src / "auth.json").read_text())
        self.assertTrue(any("kept yours" in n for n in notes))


class SealedHomeTests(Tmp):
    def test_curated_cache_blocked_and_trials_get_own_copy(self):
        plug = plugin_mod.load(make_plugin(self.dir / "plug"))
        user = self.dir / "user"
        user.mkdir()
        (user / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt", "last_refresh": "2026-12-09T00:00:00Z"}))
        os.environ.pop("CODEX_API_KEY", None)
        auth = codexenv.AuthBridge(user)
        h = codexenv.Home(self.dir / "tpl", str(HERE / "fake_codex.py"), [plug], {}, auth)
        h.setup([])
        blocked = h.codex_home / "plugins" / "cache" / "openai-curated-remote"
        self.assertTrue(blocked.is_dir())
        self.assertFalse(os.access(blocked, os.W_OK))
        c1, c2 = h.clone(self.dir / "t1"), h.clone(self.dir / "t2")
        self.assertNotEqual(c1.codex_home, c2.codex_home)
        self.assertTrue((c1.codex_home / "plugins" / "cache" / "pgrade" / "widgets").is_dir())
        self.assertIn(c1.codex_home / "auth.json", auth.copies)
        c1.discard()
        self.assertFalse(c1.root.exists())
        auth.sync_back()
        self.assertFalse((c2.codex_home / "auth.json").exists())


class LauncherTests(unittest.TestCase):
    def test_finds_a_new_enough_python_with_a_bare_path(self):
        # regression: in a sealed Codex shell PATH has only macOS's python3 (3.9), so pgrade
        # exited "needs Python 3.11" and the agent had to hunt for another interpreter.
        import subprocess
        old = "/usr/bin/python3"
        if not os.path.exists(old):
            self.skipTest("no system python3 to start from")
        r = subprocess.run([old, str(HERE.parent / "scripts" / "pgrade"), "lint", str(HERE.parent)],
                           env={"HOME": "/tmp", "PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("listing score", r.stdout)


class IsolationTests(unittest.TestCase):
    def test_refuses_without_required_flags(self):
        with self.assertRaises(codexenv.CodexError):
            codexenv.isolation_flags({"plugins", "browser_use"})

    def test_flags_disable_leaks(self):
        f = codexenv.isolation_flags({"apps", "remote_plugin", "computer_use"})
        joined = " ".join(f)
        for needle in ("--disable apps", "--disable remote_plugin", "--disable computer_use", 'approval_policy="never"',
                       "skills.bundled.enabled=false", 'web_search="disabled"'):
            self.assertIn(needle, joined)
        self.assertNotIn("--disable goals", joined)  # not offered by this build, so not passed


class EndToEndFake(Tmp):
    """Whole pipeline against fake_codex.py: plan, sealed homes, runs, checks, judging, report, evidence."""

    def test_run_produces_report(self):
        make_plugin(self.dir / "rival", name="rivalkit", desc="Generic kit")
        fixture = self.dir / "plug" / ".plugin-grade" / "fixtures" / "app"
        p = self.bench(f"""
            plugin = ".."
            models = ["strong-model", "weak-model"]
            judges = ["judge-model"]
            trials = 2
            parallel = 3
            [geo]
            questions = ["build a widget", "widget for my app", "put my widget online"]
            off_topic = ["bake bread"]
            workspace = "fixtures/app"
            competitors = ["{self.dir / 'rival'}"]
            recommend = ["recommend something for widgets"]
            [[cases]]
            id = "w1"
            prompt = "Make a widget here"
            workspace = "fixtures/app"
            [[cases.checks]]
            file_exists = "DONE.txt"
            [[cases.checks]]
            file_exists = "NOTE.md"
            [[cases.rubric]]
            id = "notes"
            ask = "Leaves notes"
        """)
        fixture.mkdir(parents=True)
        (fixture / "README.md").write_text("app\n")
        user_home = self.dir / "userhome"
        user_home.mkdir()
        (user_home / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt", "last_refresh": "2026-12-09T00:00:00Z"}))
        env = {"PGRADE_CODEX": str(HERE / "fake_codex.py"), "PGRADE_USER_CODEX_HOME": str(user_home)}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            self.assertEqual(main(["--bench", str(p), "run"]), 3)  # estimate first, needs --yes
            self.assertEqual(main(["--bench", str(p), "run", "--yes"]), 0)
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        run = next((p.parent / "runs").iterdir())
        s = json.loads((run / "summary.json").read_text())
        strong, weak = s["models"]["strong-model"], s["models"]["weak-model"]
        self.assertEqual(strong["selection"]["pct"], 100)
        self.assertEqual(weak["selection"]["pct"], 0)
        self.assertEqual(strong["false_trigger"]["pct"], 0)
        self.assertEqual(strong["rec_share"]["pct"], 100)
        self.assertEqual(strong["score"]["mean"], 100)       # checks 2/2, rubric 5 -> 100
        self.assertEqual(strong["score_without"]["mean"], 37.5)  # checks 1/2 = 50, rubric 2 = 25
        self.assertEqual(s["errors"], [])
        self.assertTrue((run / "report.md").exists() and (run / "report.html").exists() and (run / "evidence.md").exists())
        self.assertIn("Not picked on on-topic questions", (run / "evidence.md").read_text())
        self.assertIn("listing", s)
        self.assertIn("## Listing:", (run / "report.md").read_text())
        self.assertFalse(any("isolation leak" in (e["error"] or "") for e in s["errors"]))
        self.assertFalse((user_home / "auth.json.pgrade-tmp").exists())


if __name__ == "__main__":
    unittest.main()
