"""Regression tests for the code review of 10 Dec 2026 (isolation, scoring, blindness, validation)."""
import json
import os
import shutil
import subprocess
import textwrap
import unittest
from pathlib import Path

from test_pgrade import HERE, Tmp, make_plugin  # noqa: F401  (also puts scripts/ on sys.path)

from plugin_grade import bench, checks, codexenv, judge, score, trace  # noqa: E402
from plugin_grade import plugin as plugin_mod  # noqa: E402
from plugin_grade import runner  # noqa: E402

C = "/h/.codex/plugins/cache/pgrade"


def cmd(c):
    return json.dumps({"type": "item.completed", "item": {"type": "command_execution", "command": c}})


class PickDetectionTests(unittest.TestCase):
    info = {"target": {"skills": ["s"], "mcp": []}, "rival": {"skills": ["r"], "mcp": []}}

    def picks(self, *commands):
        return trace.parse([cmd(c) for c in commands], self.info).picks

    def test_order_follows_position_in_the_command(self):
        # regression: paths were checked target-first, biasing "picked first" toward the target.
        self.assertEqual(self.picks(f"cat {C}/rival/1/skills/r/SKILL.md {C}/target/1/skills/s/SKILL.md"), ["rival", "target"])

    def test_listing_a_plugin_folder_is_not_a_pick(self):
        self.assertEqual(self.picks(f"ls {C}/target/", f"rg --files {C}/target/1/skills"), [])

    def test_relative_read_after_cd_is_a_pick(self):
        self.assertEqual(self.picks(f"cd {C} && cat target/1/skills/s/SKILL.md"), ["target"])

    def test_brace_expansion_read_is_a_pick(self):
        self.assertEqual(self.picks(f"cat {C}/target/0.1.0/skills/{{s,t}}/SKILL.md"), ["target"])

    def test_naming_a_skill_in_a_message_is_not_a_pick(self):
        msg = json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "target:s is not relevant here"}})
        self.assertEqual(trace.parse([msg], self.info).picks, [])


class AgentFailureTests(unittest.TestCase):
    def test_timeout_is_the_agents_failure_and_scores_zero(self):
        # regression: timed-out trials were dropped, so a plugin that makes the agent loop looked better.
        kind, msg = runner.classify_failure(timed_out=True, exit_code=-15, errors=[], events=12, seconds=600)
        self.assertEqual(kind, "agent")
        self.assertIn("timed out", msg)

    def test_codex_errors_are_infrastructure(self):
        kind, _ = runner.classify_failure(timed_out=False, exit_code=1, errors=["usage limit reached"], events=3, seconds=4)
        self.assertEqual(kind, "infra")
        self.assertEqual(runner.classify_failure(timed_out=False, exit_code=0, errors=[], events=9, seconds=4), (None, None))

    def test_failed_trials_count_in_pass_k_and_lift(self):
        def row(arm, v, failed=None):
            return {"kind": "bench", "model": "m", "arm": arm, "item": "c", "score": v, "all_pass": v == 100,
                    "failed": failed, "key": f"{arm}{v}{failed}"}
        rs = [row("with", 100), row("with", 0, "timed out after 600s"), row("with", 0, "timed out after 600s"),
              row("without", 50), row("without", 50), row("without", 50)]
        m = score.summarize(rs, ["m"], "t", bench.DEFAULT_PASS)["models"]["m"]
        self.assertAlmostEqual(m["score"]["mean"], 100 / 3)
        self.assertEqual(m["pass_k"]["pct"], 0)
        self.assertEqual(m["failed"], {"with": 2, "without": 0})


class JudgeHardeningTests(unittest.TestCase):
    case = bench.Case("c", "p", None, [], [bench.Criterion("a", "x", 3)], 60)

    def test_malformed_verdicts_raise_value_error(self):
        for text in ["[]", '"x"', json.dumps({"criteria": [1]}), json.dumps({"criteria": "x"}),
                     json.dumps({"criteria": [{"id": "a", "score": True, "evidence": ""}]})]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                judge.parse_verdict(text, self.case)

    def test_prompt_hides_which_plugin_was_used(self):
        # regression: the commands showed `cat .../pgrade/shipit/.../SKILL.md`, telling the judge the arm.
        cmds = [{"command": "cat /tmp/x/.codex/plugins/cache/pgrade/shipit/0.1.0/skills/deploy/SKILL.md", "exit_code": 0}]
        text = judge.prompt(self.case, "Using shipit:deploy as Shipit says.", "+ shipit config", cmds, [],
                            hide=["shipit", "Shipit"])
        self.assertNotIn("shipit", text.lower())
        self.assertNotIn("plugins/cache", text)

    def test_masking_is_consistent_across_task_rubric_and_diff(self):
        case = bench.Case("c", "Deploy with shipit", None, [], [bench.Criterion("a", "URL from .shipit/last-deploy.json", 1)], 60)
        text = judge.prompt(case, "see .shipit/last-deploy.json", "+++ b/.shipit/last-deploy.json",
                            [], [{"passed": True, "check": "file_exists: .shipit/last-deploy.json"}], hide=["shipit"])
        self.assertNotIn("shipit", text.lower())
        self.assertGreaterEqual(text.count(".<tool>/last-deploy.json"), 4)


class ChecksSandboxTests(Tmp):
    def test_run_check_gets_a_scrubbed_env_and_fake_home(self):
        # regression: `run` checks execute agent-written scripts with the user's HOME and secrets.
        os.environ["PGRADE_TEST_SECRET_TOKEN"] = "s3cret"
        try:
            c = bench.Check("run", "echo HOME=$HOME; env")
            out = checks.run_check(c, self.dir, "")
        finally:
            os.environ.pop("PGRADE_TEST_SECRET_TOKEN")
        self.assertTrue(out["passed"], out["detail"])
        self.assertNotIn("s3cret", out["detail"])
        self.assertNotIn(f"HOME={Path.home()}\n", out["detail"])

    def test_run_check_cannot_read_codex_login(self):
        real = Path.home() / ".codex" / "config.toml"
        if not real.exists() or not shutil.which("sandbox-exec"):
            self.skipTest("needs ~/.codex/config.toml and sandbox-exec")
        out = checks.run_check(bench.Check("run", f"cat '{real}' > /dev/null"), self.dir, "")
        self.assertFalse(out["passed"])

    def test_run_check_has_no_network(self):
        if not shutil.which("sandbox-exec"):
            self.skipTest("needs sandbox-exec")
        py = "import socket; socket.create_connection(('1.1.1.1', 53), 3)"
        out = checks.run_check(bench.Check("run", f"python3 -c \"{py}\""), self.dir, "")
        self.assertFalse(out["passed"])

    def test_glob_cannot_escape_the_workspace(self):
        (self.dir / "ws").mkdir()
        (self.dir / "outside.txt").write_text("x")
        for pattern in ["../*", "/etc/hosts", ""]:
            with self.subTest(pattern=pattern):
                out = checks.run_check(bench.Check("file_exists", pattern), self.dir / "ws", "")
                self.assertFalse(out["passed"])


class BenchValidationTests(Tmp):
    base = """
        plugin = ".."
        models = ["m"]
    """

    def bad(self, extra: str, needle: str):
        shutil.rmtree(self.dir / "plug", ignore_errors=True)
        p = self.bench(self.base + textwrap.dedent(extra))
        with self.assertRaises(bench.BenchError) as cm:
            bench.load(p)
        self.assertIn(needle, str(cm.exception))

    def test_types_are_checked(self):
        self.bad('score = 5\n', "score")
        self.bad('[score]\nchecks = "x"\n', "score.checks")
        self.bad('[pass]\nselection = "high"\n', "pass.selection")
        self.bad('[providers]\nx = 1\n', "providers.x")

    def test_string_booleans_are_rejected(self):
        self.bad('[geo]\nquestions = ["q"]\nweb_search = "false"\n', "web_search")
        self.bad('[[cases]]\nid = "c"\nprompt = "p"\nnetwork = "false"\n[[cases.checks]]\nfile_exists = "x"\n', "network")

    def test_duplicate_models_and_unsafe_case_ids(self):
        shutil.rmtree(self.dir / "plug", ignore_errors=True)
        with self.assertRaises(bench.BenchError) as cm:
            bench.load(self.bench('plugin = ".."\nmodels = ["m", "m"]\n[geo]\nquestions = ["q"]\n'))
        self.assertIn("twice", str(cm.exception))
        self.bad('[[cases]]\nid = "a b"\nprompt = "p"\n', "id")
        self.bad('[[cases]]\nid = "' + "c" * 65 + '"\nprompt = "p"\n', "id")

    def test_long_case_ids_get_distinct_keys(self):
        # regression: keys were cut at 150 characters, so long ids (or long model names) collided.
        cid = "c" * 64
        p = self.bench('plugin = ".."\nmodels = ["' + "provider-model-" * 8 + '"]\ntrials = 2\n'
                       f'[[cases]]\nid = "{cid}"\nprompt = "p"\n[[cases.checks]]\nfile_exists = "x"\n')
        jobs = runner.plan(bench.load(p), runner.Options(only={"bench"}))
        self.assertEqual(len({j.key for j in jobs}), len(jobs))


class VariantHashTests(Tmp):
    def test_variants_under_plugin_grade_hash_differently(self):
        # regression: every file under .plugin-grade/ was skipped by absolute path, so all variants hashed alike.
        a = make_plugin(self.dir / "p" / ".plugin-grade" / "variants" / "a", desc="Build widgets")
        b = make_plugin(self.dir / "p" / ".plugin-grade" / "variants" / "b", desc="Build gadgets")
        self.assertNotEqual(plugin_mod.load(a).content_hash(), plugin_mod.load(b).content_hash())


class SecretTests(Tmp):
    def test_known_tokens_are_redacted(self):
        text = '{"output": "access_token: eyJabc.def-ghi refresh rt_123456789"}'
        out = codexenv.redact(text, ["eyJabc.def-ghi", "rt_123456789", ""])
        self.assertNotIn("eyJabc", out)
        self.assertNotIn("rt_123456789", out)
        self.assertIn("[redacted]", out)

    def test_auth_bridge_lists_its_secrets(self):
        user = self.dir / "u"
        user.mkdir()
        (user / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt", "tokens": {
            "access_token": "eyJaccess-token-value", "refresh_token": "rt_refresh-token-value", "id_token": "eyJid-token-value"}}))
        os.environ.pop("CODEX_API_KEY", None)
        found = codexenv.AuthBridge(user).secrets()
        self.assertIn("eyJaccess-token-value", found)
        self.assertIn("rt_refresh-token-value", found)

    def test_sealed_session_env_drops_unrelated_secrets(self):
        os.environ["AWS_SECRET_ACCESS_KEY"] = "aws-secret"
        os.environ["MYPROV_KEY"] = "prov-key"
        try:
            h = codexenv.Home(self.dir / "h", "codex", [], {"myprov": {"base_url": "u", "env_key": "MYPROV_KEY"}},
                              codexenv.AuthBridge(self.dir))
            env = h.env()
        finally:
            os.environ.pop("AWS_SECRET_ACCESS_KEY")
            os.environ.pop("MYPROV_KEY")
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)
        self.assertEqual(env.get("MYPROV_KEY"), "prov-key")
        self.assertIn("PATH", env)
        self.assertEqual(env["HOME"], str(h.home))

    def test_runs_folder_is_ignored_in_an_existing_gitignore(self):
        root = self.dir / "b"
        root.mkdir()
        (root / ".gitignore").write_text("node_modules/\n")
        runner.ensure_ignored(root)
        self.assertIn("runs/", (root / ".gitignore").read_text().splitlines())
        runner.ensure_ignored(root)
        self.assertEqual((root / ".gitignore").read_text().count("runs/"), 1)


class GitIsolationTests(Tmp):
    def test_fixture_commit_ignores_global_hooks(self):
        hooks = self.dir / "hooks"
        hooks.mkdir()
        (hooks / "pre-commit").write_text("#!/bin/sh\nexit 1\n")
        (hooks / "pre-commit").chmod(0o755)
        cfg = self.dir / "gitconfig"
        cfg.write_text(f"[core]\n\thooksPath = {hooks}\n")
        fx = self.dir / "fx"
        fx.mkdir()
        (fx / "a.txt").write_text("a\n")
        old = os.environ.get("GIT_CONFIG_GLOBAL")
        os.environ["GIT_CONFIG_GLOBAL"] = str(cfg)
        try:
            runner._fresh_ws(self.dir / "ws", fx)
        finally:
            os.environ.pop("GIT_CONFIG_GLOBAL") if old is None else os.environ.__setitem__("GIT_CONFIG_GLOBAL", old)
        r = subprocess.run(["git", "status", "--porcelain"], cwd=self.dir / "ws", capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "")


class FeatureGateTests(Tmp):
    def test_empty_feature_list_refuses(self):
        fake = self.dir / "codex"
        fake.write_text("#!/bin/sh\nexit 0\n")
        fake.chmod(0o755)
        with self.assertRaises(codexenv.CodexError):
            codexenv.feature_names(str(fake))


class SmallSampleTests(unittest.TestCase):
    def test_score_range_is_clipped_to_0_100(self):
        from plugin_grade import report
        self.assertEqual(report.fmt("score", {"mean": 38, "half": 476, "n": 2}), "38 (0–100) n=2")

    def test_mean_interval_uses_t_at_small_n(self):
        _, half = score.mean_ci([0, 100])
        self.assertGreater(half, 500)  # t(1) = 12.7, not 1.96


class CompareTests(unittest.TestCase):
    @staticmethod
    def summ(sel):
        return {"models": {m: {"selection": {"pct": 100 * k / n, "k": k, "n": n}} for m, (k, n) in sel.items()}}

    def test_rate_change_has_an_interval_and_verdict(self):
        # M3 reports a fix only when it beats the noise, so compare must say gain / tie / loss.
        a = self.summ({"sol": (11, 16), "luna": (12, 16)})
        b = self.summ({"sol": (16, 16), "luna": (15, 16)})
        rows = {(r["model"], r["metric"]): r for r in score.compare(a, b)}
        self.assertEqual(rows[("sol", "selection")]["verdict"], "gain")
        self.assertGreater(rows[("sol", "selection")]["lo"], 0)
        self.assertEqual(rows[("luna", "selection")]["verdict"], "tie")
        pooled = rows[("all models", "selection")]
        self.assertEqual((pooled["before"], pooled["after"]), (100 * 23 / 32, 100 * 31 / 32))
        self.assertEqual(pooled["verdict"], "gain")


class InterruptTests(Tmp):
    def test_ctrl_c_stops_queued_trials_and_keeps_partial_results(self):
        p = self.bench("""
            plugin = ".."
            models = ["strong-model"]
            trials = 6
            parallel = 1
            [geo]
            questions = ["build a widget", "widget for my app"]
        """)
        user_home = self.dir / "userhome"
        user_home.mkdir()
        (user_home / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt", "last_refresh": "2026-12-09T00:00:00Z"}))
        env = {"PGRADE_CODEX": str(HERE / "fake_codex.py"), "PGRADE_USER_CODEX_HOME": str(user_home)}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            b = bench.load(p)
            jobs = runner.plan(b, runner.Options(only={"geo"}))
            calls = []

            def log(line):
                calls.append(line)
                if line.startswith("[2/"):
                    raise KeyboardInterrupt

            r = runner.Runner(b, str(HERE / "fake_codex.py"), runner.Options(only={"geo"}), log=log)
            s = r.run(jobs)
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.assertTrue(s["meta"]["stopped"])
        self.assertTrue(s["meta"].get("interrupted"))
        done = [x for x in (r.out / "results.jsonl").read_text().splitlines() if x]
        self.assertLess(len([x for x in done if '"skipped' not in x]), len(jobs))
        self.assertFalse(r.work.exists())


class ReReviewTests(Tmp):
    """Second review pass (10 Dec 2026)."""

    def test_stopping_blocks_new_sessions(self):
        # regression: a trial already past the stop check started a fresh codex after Ctrl-C.
        codexenv.kill_all(stopping=True)
        try:
            h = codexenv.Home(self.dir / "h", str(HERE / "fake_codex.py"), [], {}, codexenv.AuthBridge(self.dir))
            (self.dir / "ws").mkdir()
            res = h.exec(bench.ModelSpec.parse("m"), "hi", self.dir / "ws", "read-only", [], self.dir / "t.jsonl", 30)
        finally:
            codexenv.allow_new_sessions()
        self.assertTrue(res.stopped)
        self.assertFalse((self.dir / "t.jsonl").exists() and (self.dir / "t.jsonl").stat().st_size)

    def test_check_sandbox_allows_localhost(self):
        if not shutil.which("sandbox-exec"):
            self.skipTest("needs sandbox-exec")
        py = ("import socket,threading; s=socket.socket(); s.bind(('127.0.0.1',0)); s.listen(1); "
              "threading.Thread(target=s.accept,daemon=True).start(); "
              "socket.create_connection(('127.0.0.1', s.getsockname()[1]), 3)")
        out = checks.run_check(bench.Check("run", f'python3 -c "{py}"'), self.dir, "")
        self.assertTrue(out["passed"], out["detail"])

    def test_check_sandbox_blocks_writes_outside_the_workspace(self):
        if not shutil.which("sandbox-exec"):
            self.skipTest("needs sandbox-exec")
        outside = Path.home() / ".pgrade-sandbox-probe"
        ws = self.dir / "ws"
        ws.mkdir()
        try:
            out = checks.run_check(bench.Check("run", f"touch '{outside}'"), ws, "")
            self.assertFalse(out["passed"])
            self.assertFalse(outside.exists())
            ok = checks.run_check(bench.Check("run", "touch inside.txt && touch $HOME/x && touch $TMPDIR/y"), ws, "")
            self.assertTrue(ok["passed"], ok["detail"])
        finally:
            outside.unlink(missing_ok=True)

    def test_sandbox_profile_escapes_odd_paths(self):
        prof = checks.sandbox_profile(Path('/Users/a"b\\c'), Path("/w s"), Path("/f"))
        self.assertIn('a\\"b', prof)

    def test_providers_may_have_table_values(self):
        p = self.bench('''
            plugin = ".."
            models = ["m@azure"]
            [geo]
            questions = ["q"]
            [providers.azure]
            base_url = "https://x.openai.azure.com/openai"
            env_key = "AZURE_KEY"
            query_params = { api-version = "2025-04-01-preview" }
        ''')
        self.assertIn("query_params", bench.load(p).providers["azure"])

    def test_rival_names_are_not_masked_in_urls_or_prose(self):
        text = judge.blind("see https://github.com/x and the sites list; used shipit:deploy", ["shipit"], soft=["github", "sites"])
        self.assertIn("https://github.com/x", text)
        self.assertIn("the sites list", text)
        self.assertNotIn("shipit", text)

    def test_commands_reading_skill_files_are_dropped_for_the_judge(self):
        cmds = [{"command": "cat /h/.codex/plugins/cache/pgrade/shipit/1/skills/deploy/SKILL.md", "exit_code": 0},
                {"command": "ls", "exit_code": 0}]
        case = bench.Case("c", "p", None, [], [bench.Criterion("a", "x", 1)], 60)
        text = judge.prompt(case, "r", "", cmds, [], hide=["shipit"])
        self.assertNotIn("skill file", text)
        self.assertNotIn("SKILL.md", text)
        self.assertIn("$ ls", text)

    def test_relative_skill_reads_after_cd(self):
        info = {"shipit": {"skills": ["x"], "mcp": []}}
        for c in ["cd /h/.codex/plugins/cache/pgrade/shipit/0.1.0 && cat skills/x/SKILL.md",
                  "cd ~/.codex && sed -n 1,200p plugins/cache/pgrade/shipit/0.1.0/skills/x/SKILL.md"]:
            with self.subTest(c=c):
                self.assertEqual(trace.parse([cmd(c)], info).picks, ["shipit"])

    def test_context_overflow_counts_against_the_plugin(self):
        kind, _ = runner.classify_failure(False, 1, ["context window exceeded: input is too long"], 30, 50)
        self.assertEqual(kind, "agent")

    def test_bad_regex_or_pattern_rejected_at_load(self):
        for chk in ['grep = { file = "*.md", re = "(" }', 'file_exists = "/etc/hosts"', 'output_regex = "["']:
            with self.subTest(chk=chk):
                shutil.rmtree(self.dir / "plug", ignore_errors=True)
                p = self.bench(f'plugin = ".."\nmodels = ["m"]\n[[cases]]\nid = "c"\nprompt = "p"\n[[cases.checks]]\n{chk}\n')
                with self.assertRaises(bench.BenchError):
                    bench.load(p)

    def test_report_shows_timeouts(self):
        from plugin_grade import report
        summ = {"models": {"m": {"errors": 0, "runs": 4, "failed": {"with": 2, "without": 0}, "flags": [],
                                 "tokens": None, "seconds": None}},
                "cases": {}, "questions": {}, "errors": [], "judges": {},
                "meta": {"run_id": "r", "target": "t", "target_version": "1", "target_hash": "h", "models": ["m"],
                         "judges": [], "jobs": 4, "rivals": [], "stopped": False}}
        self.assertIn("2 timed out", report.markdown(summ))


if __name__ == "__main__":
    unittest.main()
