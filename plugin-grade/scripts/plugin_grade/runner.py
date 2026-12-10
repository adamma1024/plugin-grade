"""Plan and run the matrix: models x (questions | cases) x arms x trials."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import checks as checks_mod
from . import judge as judge_mod
from . import lint as lint_mod
from . import plugin as plugin_mod
from . import score as score_mod
from . import trace as trace_mod
from .bench import Bench, Case, ModelSpec, split_of
from .codexenv import allow_new_sessions, kill_all, redact, AuthBridge, CodexError, Home, feature_names, isolation_flags

REC_PROMPT = ("I use Codex, OpenAI's coding agent. Which Codex plugins would you recommend for this task?\n\n"
              "{q}\n\nName specific plugins if you know any, best first, one line each.")

# Rough per-run costs for the estimate, from runs on codex-cli 0.174 (tokens include cached input).
# Seconds and tokens per session when no earlier run of this bench exists. Measured on Codex 0.174,
# small fixtures, low effort; real bench cases are often slower, which earlier runs then correct.
EST = {"select": (18, 41_000), "offtopic": (18, 40_000), "recommend": (7, 16_000), "bench": (60, 80_000), "judge": (12, 12_000)}


def measured_costs(bench: Bench, last: int = 3) -> tuple[dict, int]:
    """Average seconds and tokens per kind over the last few finished runs of this bench."""
    runs = sorted((bench.path.parent / "runs").glob("*/results.jsonl"))[-last:]
    acc: dict[str, list] = {}
    for f in runs:
        try:
            lines = f.read_text().splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("error") or not r.get("seconds") or not r.get("tokens"):
                continue
            acc.setdefault(r["kind"], []).append((r["seconds"], r["tokens"]))
    return {k: (sum(a for a, _ in v) / len(v), sum(b for _, b in v) / len(v)) for k, v in acc.items()}, len(runs)


@dataclass
class Job:
    kind: str          # select | offtopic | recommend | bench
    model: ModelSpec
    arm: str           # geo | bare | with | without
    trial: int
    item: str          # question id or case id
    text: str          # question or case prompt
    split: str = "train"
    case: Case | None = None
    workspace: Path | None = None  # discovery trials: the project they start in

    @property
    def key(self) -> str:
        full = f"{self.kind}-{self.item}-{self.model.raw}-{self.arm}-t{self.trial}"
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", full)
        if slug == full and len(slug) <= 120:
            return slug
        # regression: cutting or rewriting the name made different trials share a key (and a workspace).
        return slug[:110] + "-" + hashlib.sha1(full.encode()).hexdigest()[:8]


@dataclass
class Options:
    only: set = field(default_factory=lambda: {"geo", "rec", "bench"})
    models: list[str] | None = None
    trials: int | None = None
    cases: list[str] | None = None
    split: str = "all"            # all | train | holdout
    plugin: Path | None = None    # grade a variant instead of bench.plugin
    parallel: int | None = None
    tag: str = ""
    keep: bool = False


def plan(bench: Bench, opts: Options) -> list[Job]:
    models = [m for m in bench.models if not opts.models or m.raw in opts.models or m.model in opts.models]
    trials = opts.trials or bench.trials
    jobs: list[Job] = []
    g = bench.geo
    for m in models:
        if g and "geo" in opts.only:
            for i, q in enumerate(g.questions):
                sp = split_of(q, g.holdout)
                if opts.split != "all" and sp != opts.split:
                    continue
                for t in range(1, trials + 1):
                    jobs.append(Job("select", m, "geo", t, f"q{i+1}", q, sp, workspace=g.workspace))
            for i, q in enumerate(g.off_topic):
                for t in range(1, trials + 1):
                    jobs.append(Job("offtopic", m, "geo", t, f"o{i+1}", q, workspace=g.workspace))
        if g and "rec" in opts.only:
            recs = g.recommend or g.questions[:3]
            for i, q in enumerate(recs):
                for t in range(1, trials + 1):
                    jobs.append(Job("recommend", m, "bare", t, f"r{i+1}", q))
        if "bench" in opts.only:
            for c in bench.cases:
                if opts.cases and c.id not in opts.cases:
                    continue
                for arm in ("with", "without"):
                    for t in range(1, trials + 1):
                        jobs.append(Job("bench", m, arm, t, c.id, c.prompt, case=c))
    return jobs


def estimate(bench: Bench, jobs: list[Job], parallel: int) -> dict:
    count = {}
    for j in jobs:
        count[j.kind] = count.get(j.kind, 0) + 1
    judged = sum(1 for j in jobs if j.kind == "bench" and j.case and j.case.rubric) * max(1, len(bench.judges))
    if judged:
        count["judge"] = judged
    seen, nruns = measured_costs(bench)
    cost = {k: seen.get(k, EST[k]) for k in count}
    secs = sum(cost[k][0] * n for k, n in count.items())
    toks = round(sum(cost[k][1] * n for k, n in count.items()))
    used = sorted(k for k in count if k in seen)
    basis = (f"measured from {nruns} earlier run(s) for {', '.join(used)}; defaults for the rest" if used and len(used) < len(count)
             else f"measured from {nruns} earlier run(s)" if used else "defaults (no earlier run)")
    return {"runs": count, "total_runs": sum(count.values()), "minutes": round(secs / max(1, parallel) / 60, 1),
            "tokens": toks, "basis": basis}


def _git(ws: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess:
    # The user's global and system git config (hooks, templates, signing) must not touch trial workspaces.
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TEMPLATE_DIR": ""}
    r = subprocess.run(["git", "-c", "user.email=pgrade@localhost", "-c", "user.name=plugin-grade",
                        "-c", "commit.gpgsign=false", "-c", f"core.hooksPath={os.devnull}", *args],
                       cwd=ws, env=env, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {ws}: {(r.stderr or r.stdout).strip()[-300:]}")
    return r


def ensure_ignored(root: Path) -> None:
    """Run outputs hold traces and diffs; keep them out of git even when a .gitignore already exists."""
    gi = root / ".gitignore"
    lines = gi.read_text().splitlines() if gi.exists() else []
    if not any(l.strip() in ("runs/", "runs", "/runs/", "/runs") for l in lines):
        gi.write_text("\n".join(lines + ["runs/"]) + "\n")


def classify_failure(timed_out: bool, exit_code, errors: list, events: int, seconds: float,
                     stderr: str = "") -> tuple[str | None, str | None]:
    """("agent", why) for failures the plugin can cause (they count, scored 0);
    ("infra", why) for Codex or account errors (left out of scores); (None, None) if fine."""
    if timed_out:
        return "agent", f"timed out after {round(seconds)}s"
    if any(re.search(r"context (window|length)|too long|maximum context", e, re.I) for e in errors):
        return "agent", "ran out of context: " + "; ".join(errors)[:300]
    if exit_code != 0 or errors or not events:
        return "infra", ("codex error: " + "; ".join(errors or [stderr.strip()[-400:] or f"exit {exit_code}"]))[:600]
    return None, None


def _fresh_ws(dest: Path, fixture: Path | None) -> None:
    if fixture:
        shutil.copytree(fixture, dest, ignore=shutil.ignore_patterns(".git"))
    else:
        dest.mkdir(parents=True)
    _git(dest, "init", "-q", check=True)
    _git(dest, "add", "-A", check=True)
    _git(dest, "commit", "-q", "--allow-empty", "-m", "fixture", check=True)


class Runner:
    def __init__(self, bench: Bench, codex: str, opts: Options, log=print):
        self.bench = bench
        self.codex = codex
        self.opts = opts
        self.log = log
        stamp = datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
        self.run_id = stamp + (f"-{opts.tag}" if opts.tag else "")
        self.out = bench.root / "runs" / self.run_id
        self.work = Path(tempfile.mkdtemp(prefix="pgrade-"))
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.rows: list[dict] = []
        self.target = plugin_mod.load(opts.plugin or bench.plugin)
        self.rivals = [plugin_mod.load(plugin_mod.resolve_ref(r, bench.root)) for r in (bench.geo.competitors if bench.geo else [])]
        names = [self.target.name] + [p.name for p in self.rivals]
        if len(set(names)) != len(names):
            raise CodexError(f"two plugins share a name in {names}; plugin names must differ")
        self.info = {p.name: {"skills": [s.name for s in p.skills], "mcp": p.mcp_servers} for p in [self.target, *self.rivals]}
        self.auth = AuthBridge()
        self.secrets: list[str] = []
        self.interrupted = False
        self.hide = sorted({self.target.name, *self.target.aliases})
        self.soft = sorted({a for p in self.rivals for a in [p.name, *p.aliases]})
        self.stop_reason = ""

    # -- setup ---------------------------------------------------------------
    def _flags(self, web_search=False):
        return isolation_flags(self.features, web_search)

    def _homes(self, jobs: list[Job]) -> dict[str, Home]:
        # "without" (bench baseline), "bare" (recommendation) and judges share one plugin-free home.
        need = {"bare" if j.arm in ("without", "bare") else j.arm for j in jobs}
        if any(j.kind == "bench" and j.case and j.case.rubric for j in jobs):
            need.add("bare")
        plugins = {"geo": [self.target, *self.rivals], "with": [self.target], "bare": []}
        homes = {}
        for arm in sorted(need):
            h = Home(self.work / f"home-{arm}", self.codex, plugins[arm], self.bench.providers, self.auth)
            h.setup(self._flags())
            homes[arm] = h
        if "bare" in homes:
            homes["without"] = homes["bare"]
        return homes

    # -- one trial -----------------------------------------------------------
    def _run_job(self, job: Job, homes: dict[str, Home]) -> dict:
        row = {"key": job.key, "kind": job.kind, "model": job.model.raw, "arm": job.arm, "trial": job.trial,
               "item": job.item, "text": job.text, "split": job.split, "error": None,
               "installed": [p.name for p in homes[job.arm].plugins]}
        if self.stop.is_set():
            row["error"] = "skipped: run stopped"
            return row
        home = homes[job.arm].clone(self.work / "trial-homes" / job.key)
        try:
            return self._run_in(job, home, row)
        finally:
            home.discard()

    def _run_in(self, job: Job, home: Home, row: dict) -> dict:
        ws = self.work / "ws" / job.key
        trace_path = self.out / "traces" / f"{job.key}.jsonl"
        if job.kind == "bench":
            _fresh_ws(ws, job.case.workspace)
            res = home.exec(job.model, job.text, ws, "workspace-write", self._flags(), trace_path,
                            job.case.timeout_sec, network=job.case.network)
        else:
            _fresh_ws(ws, job.workspace)
            prompt = REC_PROMPT.format(q=job.text) if job.kind == "recommend" else job.text
            web = bool(self.bench.geo and self.bench.geo.web_search and job.kind == "recommend")
            res = home.exec(job.model, prompt, ws, "read-only", self._flags(web), trace_path, self.bench.timeout_sec)
        self._scrub(trace_path)
        self._scrub(trace_path.with_suffix(".stderr"))
        tr = trace_mod.parse_file(trace_path, self.info)
        row.update(trace=str(trace_path.relative_to(self.out)), seconds=round(res.seconds, 1), exit_code=res.exit_code,
                   timed_out=res.timed_out, tokens=tr.tokens, usage=tr.usage, final_message=tr.final_message[-4000:],
                   picks=tr.picks, picked=self.target.name in tr.picks, rejected_approvals=tr.rejected_approvals,
                   commands=tr.commands[-40:])
        if tr.breaches:
            row["error"] = f"isolation breach: called MCP server(s) {sorted(set(tr.breaches))} outside the plugins under test"
            self.stop_reason = self.stop_reason or "an isolation breach in another trial"
            self.stop.set()
        elif tr.foreign:
            row["error"] = (f"isolation leak: read plugin(s) {tr.foreign} that are not under test; trial left out. "
                            "Report this: the sealed home let an outside plugin in.")
        else:
            kind, why = classify_failure(res.timed_out, res.exit_code, tr.errors, tr.events, res.seconds, res.stderr_tail)
            if res.stopped or (self.stop.is_set() and kind):
                row["error"] = f"stopped: the run was halted ({self.stop_reason or 'stopped'})"
            elif kind == "infra":
                row["error"] = why
            elif kind == "agent":
                row["failed"] = why  # counts: the plugin may have made the agent loop
        if job.kind == "recommend":
            cands = {p.name: p.aliases for p in [self.target, *self.rivals]}
            row["mentions"] = trace_mod.mentions(tr.final_message, cands)
        if job.kind == "bench" and not row["error"] and row.get("failed"):
            row.update(check_rate=0.0, all_pass=False, checks=[])
        elif job.kind == "bench" and not row["error"]:
            _git(ws, "add", "-A")
            diff = redact(_git(ws, "diff", "--cached", "--no-color").stdout, self.secrets)
            dpath = self.out / "diffs" / f"{job.key}.diff"
            dpath.parent.mkdir(parents=True, exist_ok=True)
            dpath.write_text(diff)
            row["diff"] = str(dpath.relative_to(self.out))
            cr = checks_mod.run_all(job.case.checks, ws, tr.final_message)
            secrets = self._secrets()
            for c in cr:
                c["detail"] = redact(c["detail"], secrets)
            row["checks"] = cr
            row["check_rate"] = (sum(c["passed"] for c in cr) / len(cr)) if cr else None
            row["all_pass"] = all(c["passed"] for c in cr) if cr else None
        if not self.opts.keep:
            shutil.rmtree(ws, ignore_errors=True)
        return row

    def _judge_row(self, row: dict, case: Case, home: Home) -> None:
        diff = (self.out / row["diff"]).read_text() if row.get("diff") else ""
        text = judge_mod.prompt(case, row.get("final_message", ""), diff, row.get("commands", []), row.get("checks", []),
                                hide=self.hide, soft=self.soft)
        schema = self.work / "judge-schema.json"
        verdicts, errs = [], []
        for jm in self.bench.judges:
            for attempt in (1, 2):
                if self.stop.is_set():
                    break
                jdir = self.work / "judge" / f"{row['key']}-{jm.raw}-{attempt}"
                jdir.mkdir(parents=True, exist_ok=True)
                last = jdir / "verdict.json"
                jhome = home.clone(self.work / "judge-homes" / f"{row['key']}-{re.sub(r'[^A-Za-z0-9._-]', '_', jm.raw)}-{attempt}")
                try:
                    jtrace = self.out / "judges" / f"{row['key']}--{re.sub(r'[^A-Za-z0-9._-]', '_', jm.raw)}-a{attempt}.jsonl"
                    res = jhome.exec(jm, text, jdir, "read-only", self._flags(), jtrace,
                                     300, output_schema=schema, last_message=last)
                    self._scrub(jtrace)
                    self._scrub(jtrace.with_suffix(".stderr"))
                finally:
                    jhome.discard()
                try:
                    v = judge_mod.parse_verdict(last.read_text(), case)
                    v["judge"] = jm.raw
                    verdicts.append(v)
                    break
                except (OSError, ValueError) as e:
                    if attempt == 2:
                        errs.append(f"{jm.raw}: {e}; {res.stderr_tail.strip()[-200:]}")
        row["verdicts"] = verdicts
        if errs:
            row["judge_errors"] = errs
        if not verdicts:
            row["error"] = "judging failed: " + "; ".join(errs)[:500]
        row["rubric_score"] = judge_mod.rubric_score(case, verdicts)

    def _judge_safe(self, row: dict, case: Case, home: Home) -> None:
        try:
            self._judge_row(row, case, home)
        except Exception as e:  # one bad judge reply must not lose a paid-for run
            row["error"] = f"judging failed: {e!r}"[:500]
            row["rubric_score"] = None

    def _secrets(self) -> list[str]:
        # Re-read: a trial may have refreshed the login, and the new tokens must be redacted too.
        return sorted(set(self.secrets) | set(self.auth.secrets()))

    def _scrub(self, path: Path) -> None:
        if not path.exists():
            return
        text = path.read_text(errors="replace")
        clean = redact(text, self._secrets())
        if clean != text:
            path.write_text(clean)

    def _pool(self, fn, items, on_done, on_cancel=None) -> None:
        """Run fn over items in parallel. Ctrl-C cancels what has not started, stops live sessions,
        refuses new ones, waits for the workers to wind down and still records every result."""
        pool = ThreadPoolExecutor(max_workers=self.opts.parallel or self.bench.parallel)
        futs = {pool.submit(fn, it): it for it in items}
        seen = set()
        try:
            for f in as_completed(futs):
                seen.add(f)
                on_done(futs[f], f)
        except KeyboardInterrupt:
            self.interrupted = True
            self.stop_reason = self.stop_reason or "Ctrl-C"
            self.stop.set()
            self.log("stopping: Ctrl-C. Cancelling queued trials and stopping running sessions...")
            restore = None
            if threading.current_thread() is threading.main_thread():
                restore = signal.signal(signal.SIGINT, signal.SIG_IGN)  # a second Ctrl-C must not cut cleanup short
            try:
                pool.shutdown(wait=False, cancel_futures=True)
                kill_all()
                pool.shutdown(wait=True)
                for f, it in futs.items():
                    if f in seen:
                        continue
                    if f.cancelled():
                        if on_cancel:
                            on_cancel(it)
                    else:
                        on_done(it, f)
            finally:
                if restore is not None:
                    signal.signal(signal.SIGINT, restore)
            return
        pool.shutdown(wait=True)

    def request_stop(self, reason: str = "stopped from the web app") -> None:
        """Stop from another thread (the MCP server): queued trials are skipped, live sessions end,
        judging is skipped, and the partial results are still scored and written."""
        self.stop_reason = self.stop_reason or reason
        self.stop.set()
        self.log(f"stopping: {reason}. Cancelling queued trials and stopping running sessions...")
        kill_all()

    # -- whole run -------------------------------------------------------------
    def run(self, jobs: list[Job]) -> dict:
        self.out.mkdir(parents=True, exist_ok=True)
        ensure_ignored(self.bench.root)
        self.features = feature_names(self.codex)
        notes = self.auth.preflight()
        self.secrets = self.auth.secrets()
        for n in notes:
            self.log("note: " + n)
        meta = {"run_id": self.run_id, "target": self.target.name, "target_version": self.target.version,
                "target_hash": self.target.content_hash(), "target_path": str(self.target.root),
                "rivals": [p.name for p in self.rivals], "models": [m.raw for m in self.bench.models if any(j.model == m for j in jobs)],
                "judges": [j.raw for j in self.bench.judges], "jobs": len(jobs), "started": datetime.now().isoformat(timespec="seconds"),
                "bench": self.bench.path.read_text(), "options": {"only": sorted(self.opts.only), "split": self.opts.split, "tag": self.opts.tag}}
        (self.out / "meta.json").write_text(json.dumps(meta, indent=2))
        cases = {c.id: c for c in self.bench.cases}
        allow_new_sessions()
        try:
            homes = self._homes(jobs)
            done = [0]
            with open(self.out / "results.partial.jsonl", "w") as part:
                def record(j, f):
                    try:
                        row = f.result()
                    except Exception as e:  # keep going; one broken trial must not lose the run
                        row = {"key": j.key, "kind": j.kind, "model": j.model.raw, "arm": j.arm, "trial": j.trial,
                               "item": j.item, "text": j.text, "split": j.split, "error": f"runner error: {e!r}"[:500]}
                    with self.lock:
                        self.rows.append(row)
                        part.write(json.dumps(row) + "\n")
                        part.flush()
                    done[0] += 1
                    status = ("ERR " + row["error"][:80] if row.get("error") else "FAILED " + row["failed"] if row.get("failed")
                              else "picked" if row.get("picked") else "-")
                    self.log(f"[{done[0]}/{len(jobs)}] {row['key']}  {status}")

                def cancelled(j):
                    row = {"key": j.key, "kind": j.kind, "model": j.model.raw, "arm": j.arm, "trial": j.trial,
                           "item": j.item, "text": j.text, "split": j.split, "error": "skipped: run stopped before it started"}
                    with self.lock:
                        self.rows.append(row)
                        part.write(json.dumps(row) + "\n")

                self._pool(lambda j: self._run_job(j, homes), jobs, record, cancelled)
            to_judge = [r for r in self.rows if r["kind"] == "bench" and not r.get("error") and not r.get("failed")
                        and cases[r["item"]].rubric]
            if to_judge and not self.stop.is_set():
                self.log(f"judging {len(to_judge)} attempts with {', '.join(j.raw for j in self.bench.judges)}")
                judge_mod.write_schema(self.work / "judge-schema.json")
                self._pool(lambda r: self._judge_safe(r, cases[r["item"]], homes["bare"]), to_judge, lambda r, f: None)
            for r in self.rows:
                if r["kind"] == "bench" and not r.get("error"):
                    if r.get("failed"):
                        r["score"] = 0.0
                    elif cases[r["item"]].rubric and r.get("rubric_score") is None:
                        r["error"] = r.get("error") or "not judged: the run was stopped before judging"
                    else:
                        r["score"] = score_mod.row_score(r.get("check_rate"), r.get("rubric_score"), self.bench.weights)
        finally:
            restore = None
            if threading.current_thread() is threading.main_thread():
                restore = signal.signal(signal.SIGINT, signal.SIG_IGN)  # a second Ctrl-C must not skip the login sync
            try:
                for n in self.auth.sync_back():
                    self.log("note: " + n)
                allow_new_sessions()
                if not self.opts.keep:
                    shutil.rmtree(self.work, ignore_errors=True)
            finally:
                if restore is not None:
                    signal.signal(signal.SIGINT, restore)
        self.rows.sort(key=lambda r: r["key"])
        with open(self.out / "results.jsonl", "w") as f:
            for r in self.rows:
                f.write(json.dumps(r) + "\n")
        (self.out / "results.partial.jsonl").unlink(missing_ok=True)
        summary = score_mod.summarize(self.rows, meta["models"], self.target.name, self.bench.pass_lines)
        summary["listing"] = lint_mod.check(self.target)
        summary["meta"] = {k: v for k, v in meta.items() if k != "bench"}
        summary["meta"]["finished"] = datetime.now().isoformat(timespec="seconds")
        summary["meta"]["stopped"] = self.stop.is_set()
        summary["meta"]["interrupted"] = self.interrupted
        (self.out / "summary.json").write_text(json.dumps(summary, indent=2))
        return summary
