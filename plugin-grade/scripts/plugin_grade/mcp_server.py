"""plugin-grade as an MCP server.

Two transports over one set of tools:
  * stdio, for Codex or any MCP client (`pgrade mcp`);
  * Streamable HTTP on 127.0.0.1 for the web app (`pgrade serve`): bearer token, Origin and Host checks,
    CORS with Private Network Access, and optionally the built web app served from the same port.

Tools edit .plugin-grade/bench.toml, start one grading run at a time in the background, report its
progress, and read finished runs. Everything a run does is the same as `pgrade run`.
"""
from __future__ import annotations

import hmac
import json
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import threading
import tomllib
import traceback
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qsl, urlsplit

from . import bench as bench_mod
from . import lint as lint_mod
from . import oauth as oauth_mod
from . import plugin as plugin_mod
from . import report as report_mod
from . import score as score_mod
from . import tomlw
from . import checks as checks_mod
from .checks import SECRET_DIRS
from .codexenv import AuthBridge, CodexError, feature_names, find_codex, isolation_flags, user_codex_home
from .runner import Options, Runner, estimate, plan

VERSION = "0.2.0"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
RUN_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
AREAS = {"geo", "rec", "bench"}
LOG_KEEP = 2000
TEXT_CAP = 4000


class ToolError(Exception):
    """A tool failed in a way the caller should read (shown as isError, not a protocol error)."""


# --------------------------------------------------------------------------- helpers
def _cap(s, n=TEXT_CAP):
    if not isinstance(s, str):
        return s
    return s if len(s) <= n else s[:n] + f"\n… ({len(s) - n} more characters)"


def available_models() -> list[dict]:
    """Models this Codex login can use, from Codex's own cache (no network)."""
    try:
        data = json.loads((user_codex_home() / "models_cache.json").read_text())
    except (OSError, ValueError):
        return []
    out = []
    for m in data.get("models") or []:
        if not isinstance(m, dict) or not m.get("slug") or m.get("visibility") not in (None, "list"):
            continue
        efforts = [e.get("effort") for e in m.get("supported_reasoning_levels") or [] if isinstance(e, dict) and e.get("effort")]
        out.append({"slug": m["slug"], "name": m.get("display_name") or m["slug"], "efforts": efforts})
    return out


def _schema(props: dict, required=()) -> dict:
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


PATH = {"type": "string", "description": "the plugin folder (the one with .codex-plugin/plugin.json), or its .plugin-grade folder"}
RUN = {"type": "string", "description": "a run folder name from list_runs, or 'latest'"}
SELECT = {
    "only": {"type": "array", "items": {"enum": sorted(AREAS)},
             "description": "areas to run: geo (does Codex pick the plugin), rec (do models recommend it), bench (your test cases)"},
    "models": {"type": "array", "items": {"type": "string"}, "description": "a subset of the bench's models"},
    "trials": {"type": "integer", "minimum": 1, "maximum": 20},
    "cases": {"type": "array", "items": {"type": "string"}, "description": "bench case ids to run (default all)"},
    "split": {"enum": ["all", "train", "holdout"]},
    "parallel": {"type": "integer", "minimum": 1, "maximum": 32},
}
RO = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}

TOOLS = [
    {"name": "doctor", "title": "Check setup",
     "description": "Check that Codex is installed, the isolation flags work and a login exists; list the models available.",
     "inputSchema": _schema({}), "annotations": RO},
    {"name": "list_plugins", "title": "Find plugins",
     "description": "Find Codex plugins (folders with .codex-plugin/plugin.json) under the server's folders, with whether each has a bench.",
     "inputSchema": _schema({"under": {"type": "string", "description": "folder to search (default: the server's folders)"}}),
     "annotations": RO},
    {"name": "inspect_plugin", "title": "Inspect a plugin",
     "description": "Read a plugin's manifest and skills, and check its listing (names, descriptions, keywords) without model calls.",
     "inputSchema": _schema({"path": PATH}, ["path"]), "annotations": RO},
    {"name": "load_bench", "title": "Load bench",
     "description": "Read .plugin-grade/bench.toml as JSON. When it does not exist, return a starter bench to fill in.",
     "inputSchema": _schema({"path": PATH}, ["path"]), "annotations": RO},
    {"name": "save_bench", "title": "Save bench",
     "description": "Validate and write .plugin-grade/bench.toml from JSON (the shape load_bench returns). Nothing is written when it is invalid.",
     "inputSchema": _schema({"path": PATH, "bench": {"type": "object"}}, ["path", "bench"]),
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}},
    {"name": "estimate", "title": "Estimate a run",
     "description": "Count the Codex sessions a run would start and estimate minutes and tokens, optionally for some areas or cases only.",
     "inputSchema": _schema({"path": PATH, **SELECT}, ["path"]), "annotations": RO},
    {"name": "start_run", "title": "Start grading",
     "description": "Start grading in the background. Without confirm=true it only returns the estimate; show it to the user first. "
                    "One run at a time; poll run_status.",
     "inputSchema": _schema({"path": PATH, **SELECT, "tag": {"type": "string"}, "confirm": {"type": "boolean"}}, ["path"]),
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": True}},
    {"name": "run_status", "title": "Run progress",
     "description": "Progress of a run started with start_run: state, trials done, and new log lines since a cursor.",
     "inputSchema": _schema({"run_id": {"type": "string"}, "since": {"type": "integer", "minimum": 0}}), "annotations": RO},
    {"name": "stop_run", "title": "Stop grading",
     "description": "Stop a run: queued trials are skipped, running sessions end, and what finished is still scored.",
     "inputSchema": _schema({"run_id": {"type": "string"}}, ["run_id"]),
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}},
    {"name": "list_runs", "title": "List runs",
     "description": "Finished runs of this plugin's bench, newest first.",
     "inputSchema": _schema({"path": PATH}, ["path"]), "annotations": RO},
    {"name": "show_report", "title": "Show report",
     "description": "The scores of a finished run (default the latest), with intervals, per-question and per-case detail, and the run history.",
     "inputSchema": _schema({"path": PATH, "run": RUN}, ["path"]), "annotations": RO},
    {"name": "compare_runs", "title": "Compare runs",
     "description": "Change in each metric between two runs, with a 95% interval and a gain / tie / loss verdict for rates.",
     "inputSchema": _schema({"path": PATH, "before": RUN, "after": RUN}, ["path", "before"]), "annotations": RO},
    {"name": "get_trial", "title": "Trial detail",
     "description": "The individual Codex sessions behind a number: filter by question text, case id, model or arm.",
     "inputSchema": _schema({"path": PATH, "run": RUN, "text": {"type": "string"}, "item": {"type": "string"},
                             "model": {"type": "string"}, "arm": {"type": "string"}, "kind": {"type": "string"}}, ["path"]),
     "annotations": RO},
]


# --------------------------------------------------------------------------- runs in the background
class ActiveRun:
    def __init__(self, runner: Runner, jobs: list, root: Path):
        self.runner = runner
        self.total = len(jobs)
        self.root = root
        self.id = runner.run_id
        self.state = "running"
        self.error: str | None = None
        self.log: list[str] = []
        self.log_base = 0  # lines dropped from the front
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._main, args=(jobs,), name=f"pgrade-{self.id}", daemon=True)
        self.summary: dict | None = None
        self.started = datetime.now().astimezone().isoformat(timespec="seconds")
        self.finished: str | None = None

    def add_log(self, line: str) -> None:
        with self.lock:
            self.log.append(line)
            if len(self.log) > LOG_KEEP:
                drop = len(self.log) - LOG_KEEP
                del self.log[:drop]
                self.log_base += drop

    def _main(self, jobs) -> None:
        try:
            self.summary = self.runner.run(jobs)
            try:
                report_mod.write(self.runner.out)
                from . import evidence as evidence_mod
                evidence_mod.write(self.runner.out)
            except Exception as e:  # the scores exist; a report failure must not hide them
                self.add_log(f"note: report not written: {e!r}")
            self.state = "stopped" if self.summary["meta"].get("stopped") else "done"
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            self.add_log("error: " + self.error)
            self.add_log(traceback.format_exc(limit=5))
            self.state = "error"
        finally:
            self.finished = datetime.now().astimezone().isoformat(timespec="seconds")

    def status(self, since: int = 0) -> dict:
        with self.lock:
            start = max(0, since - self.log_base)
            lines = self.log[start:]
            cursor = self.log_base + len(self.log)
            done = len(self.runner.rows)
        return {"run_id": self.id, "run": self.id, "state": self.state, "done": done, "total": self.total,
                "error": self.error, "log": lines, "cursor": cursor, "started": self.started, "finished": self.finished,
                "stop_reason": self.runner.stop_reason or None, "path": str(self.root)}


class RunManager:
    def __init__(self):
        self.lock = threading.RLock()
        self.runs: dict[str, ActiveRun] = {}

    def active(self) -> ActiveRun | None:
        with self.lock:
            return next((r for r in list(self.runs.values()) if r.state == "running"), None)

    def start(self, bench, codex: str, opts: Options, jobs: list) -> ActiveRun:
        with self.lock:
            cur = self.active()
            if cur:
                raise ToolError(f"a run is already running ({cur.id}, {cur.status()['done']}/{cur.total}); "
                                "stop it or wait for it to finish")
            holder: list[ActiveRun] = []
            runner = Runner(bench, codex, opts, log=lambda line: holder[0].add_log(line) if holder else None)
            ar = ActiveRun(runner, jobs, bench.root.parent)
            holder.append(ar)
            self.runs[ar.id] = ar
            ar.thread.start()
            return ar

    def get(self, run_id: str | None) -> ActiveRun:
        with self.lock:
            return self._get(run_id)

    def _get(self, run_id: str | None) -> ActiveRun:
        if not run_id:
            cur = self.active() or (list(self.runs.values())[-1] if self.runs else None)
            if not cur:
                raise ToolError("no run was started from this server")
            return cur
        if run_id not in self.runs:
            raise ToolError(f"no run {run_id!r} was started from this server; finished runs are in list_runs")
        return self.runs[run_id]

    def stop_all(self, wait: float = 30) -> None:
        for r in list(self.runs.values()):
            if r.state == "running":
                r.runner.request_stop("the server is shutting down")
        for r in list(self.runs.values()):
            r.thread.join(timeout=wait)


# --------------------------------------------------------------------------- the server
class Server:
    def __init__(self, roots: list[Path] | None = None):
        self.roots = [Path(r).expanduser().resolve() for r in roots] if roots else []
        self.runs = RunManager()

    # -- paths ---------------------------------------------------------------
    def _inside(self, p: Path) -> Path:
        if self.roots and not any(p == r or r in p.parents for r in self.roots):
            raise ToolError(f"{p} is outside the folders this server may use ({', '.join(map(str, self.roots))}); "
                            "start `pgrade serve --root <folder>` to allow it")
        return p

    def _plugin_dir(self, path) -> Path:
        if not isinstance(path, str) or not path.strip():
            raise ToolError("path: give the plugin folder")
        p = Path(path).expanduser()
        if not p.is_absolute():
            p = (self.roots[0] if self.roots else Path.cwd()) / p
        p = p.resolve()
        if p.name == ".plugin-grade":
            p = p.parent
        if p.name == "bench.toml" and p.parent.name == ".plugin-grade":
            p = p.parent.parent
        return self._inside(p)

    def _bench_path(self, path) -> Path:
        pg = self._plugin_dir(path) / ".plugin-grade"
        # regression: a symlinked .plugin-grade (or bench.toml / runs) let writes land outside the roots.
        for link in (pg, pg / "bench.toml", pg / "runs"):
            if link.is_symlink():
                raise ToolError(f"{link} is a symlink; plugin-grade only reads and writes real folders here")
        return pg / "bench.toml"

    def _runs_dir(self, path) -> Path:
        return self._bench_path(path).parent / "runs"

    def _check_bench_paths(self, b: bench_mod.Bench) -> None:
        """Every folder a run copies or installs must be inside the roots and must not hold credentials.

        regression: a saved bench could point a case workspace at ~/.ssh; the run copied it into the trial
        workspace, where the sandboxed check could read the copy and its output came back in get_trial.
        """
        paths = [("plugin", b.plugin)]
        if b.geo:
            if b.geo.workspace:
                paths.append(("geo.workspace", b.geo.workspace))
            for r in b.geo.competitors:
                try:
                    paths.append(("geo.competitors", Path(plugin_mod.resolve_ref(r, b.root))))
                except plugin_mod.PluginError as e:
                    raise ToolError(f"geo.competitors: {e}") from e
        paths += [(f"cases.{c.id}.workspace", c.workspace) for c in b.cases if c.workspace]
        home = Path.home().resolve()
        secrets_ = [(home / d).resolve() for d in SECRET_DIRS]
        for where, raw in paths:
            q = Path(raw).resolve()
            if q == home or any(q == d or d in q.parents or q in d.parents for d in secrets_):
                raise ToolError(f"{where}: {q} is or holds a credentials folder (like ~/.ssh or ~/.codex); "
                                "point it at a project folder")
            try:
                self._inside(q)
            except ToolError as e:
                raise ToolError(f"{where}: {e}") from e

    def _run_dir(self, path, ref) -> Path:
        runs = self._runs_dir(path)
        finished = sorted((d for d in runs.glob("*") if (d / "summary.json").is_file()), key=lambda d: d.name) if runs.is_dir() else []
        if ref in (None, "", "latest"):
            if not finished:
                raise ToolError(f"no runs yet in {runs}. Start one with start_run.")
            return finished[-1]
        if not isinstance(ref, str) or not RUN_NAME.match(ref) or ref in (".", ".."):
            raise ToolError(f"run: {ref!r} is not a run name; use a name from list_runs")
        d = runs / ref
        if not (d / "summary.json").is_file():
            tagged = [x for x in finished if x.name.endswith("-" + ref)]
            if tagged:
                return tagged[-1]
            raise ToolError(f"no finished run named {ref!r} in {runs}")
        return d

    def _load(self, path) -> bench_mod.Bench:
        bp = self._bench_path(path)
        if not bp.is_file():
            raise ToolError(f"no bench yet at {bp}. Fill one in and save it with save_bench.")
        try:
            b = bench_mod.load(bp)
        except bench_mod.BenchError as e:
            raise ToolError(f"bench.toml: {e}") from e
        self._check_bench_paths(b)  # also for benches edited by hand: runs started here stay inside the roots
        return b

    @staticmethod
    def _names(a: dict, key: str, known: set[str]) -> list[str] | None:
        v = a.get(key)
        if v is None or v == []:
            return None
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise ToolError(f"{key}: a list of names")
        unknown = [x for x in v if x not in known]
        if unknown:
            raise ToolError(f"{key}: {unknown} not in the bench; use {sorted(known)}")
        return v

    def _opts(self, a: dict, b: bench_mod.Bench) -> Options:
        only = a.get("only") or sorted(AREAS)
        if not isinstance(only, list) or not all(isinstance(x, str) for x in only):
            raise ToolError("only: a list of areas: geo, rec, bench")
        only = set(only)
        bad = only - AREAS
        if bad:
            raise ToolError(f"only: unknown area(s) {sorted(bad)}; use geo, rec, bench")
        split = a.get("split") or "all"
        if split not in ("all", "train", "holdout"):
            raise ToolError("split: all, train or holdout")
        trials, parallel = a.get("trials"), a.get("parallel")
        for name, v, hi in (("trials", trials, 20), ("parallel", parallel, 32)):
            if v is not None and (isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= hi):
                raise ToolError(f"{name}: a whole number from 1 to {hi}")
        tag = a.get("tag") or ""
        if tag and not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", tag):
            raise ToolError("tag: letters, digits, '.', '_' or '-' (up to 40)")
        models = self._names(a, "models", {m.raw for m in b.models} | {m.model for m in b.models})
        cases = self._names(a, "cases", {c.id for c in b.cases})
        return Options(only=only, models=models, trials=trials, cases=cases, split=split, parallel=parallel, tag=tag)

    # -- tools ---------------------------------------------------------------
    def t_doctor(self, a):
        out = {"python": sys.version.split()[0], "server": VERSION, "roots": [str(r) for r in self.roots]}
        try:
            codex = find_codex()
            out["codex"] = codex
            out["codex_version"] = subprocess.run([codex, "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
            out["isolation_flags"] = isolation_flags(feature_names(codex))
            auth = AuthBridge()
            out["notes"] = auth.preflight()
            out["auth"] = "CODEX_API_KEY" if auth.api_key else "ChatGPT login"
            out["ok"] = True
        except (CodexError, OSError, subprocess.SubprocessError) as e:
            out["ok"] = False
            out["problem"] = str(e)
        out["models"] = available_models()
        text = ("ok: " if out["ok"] else "problem: " + out.get("problem", "") + "; ") + \
               f"codex {out.get('codex_version', '?')}, {len(out['models'])} models"
        return text, out

    def t_list_plugins(self, a):
        bases = [self._inside(Path(a["under"]).expanduser().resolve())] if a.get("under") else (self.roots or [Path.cwd()])
        found = []
        for base in bases:
            for manifest in self._manifests(base, depth=4):
                root = manifest.parent.parent if manifest.parent.name == ".codex-plugin" else manifest.parent
                try:
                    p = plugin_mod.load(root)
                except plugin_mod.PluginError:
                    continue
                runs = root / ".plugin-grade" / "runs"
                found.append({"path": str(root), "name": p.name, "display_name": p.display_name, "version": p.version,
                              "description": p.description, "skills": len(p.skills),
                              "has_bench": (root / ".plugin-grade" / "bench.toml").is_file(),
                              "runs": sum(1 for d in runs.glob("*") if (d / "summary.json").is_file()) if runs.is_dir() else 0})
        found.sort(key=lambda x: (not x["has_bench"], x["name"]))
        return f"{len(found)} plugin(s)", {"plugins": found}

    @staticmethod
    def _manifests(base: Path, depth: int):
        skip = {"node_modules", ".git", ".plugin-grade", "dist", "build", ".venv", "venv", "__pycache__"}
        stack = [(base, 0)]
        while stack:
            d, n = stack.pop()
            for cand in (d / ".codex-plugin" / "plugin.json",):
                if cand.is_file():
                    yield cand
            if n >= depth:
                continue
            try:
                kids = [k for k in d.iterdir() if k.is_dir() and k.name not in skip and not k.is_symlink()
                        and (not k.name.startswith(".") or k.name == ".codex-plugin")]
            except OSError:
                continue
            stack += [(k, n + 1) for k in kids if k.name != ".codex-plugin"]

    def t_inspect_plugin(self, a):
        root = self._plugin_dir(a.get("path"))
        try:
            p = plugin_mod.load(root)
        except plugin_mod.PluginError as e:
            raise ToolError(str(e)) from e
        info = {"name": p.name, "version": p.version, "display_name": p.display_name, "description": p.description,
                "path": str(p.root), "mcp_servers": p.mcp_servers,
                "skills": [{"name": s.name, "description": s.description, "tokens": s.tokens} for s in p.skills]}
        listing = lint_mod.check(p)
        return f"{p.name} {p.version}: {len(p.skills)} skill(s); listing {listing.get('score')}/100", {"plugin": info, "listing": listing}

    def _starter(self) -> dict:
        models = [m["slug"] for m in available_models()[:2]] or ["gpt-6.2-sol"]
        return {"plugin": "..", "models": models, "trials": 2, "parallel": 4,
                "geo": {"questions": [], "off_topic": [], "holdout": 0.3}, "cases": []}

    def t_load_bench(self, a):
        bp = self._bench_path(a.get("path"))
        out = {"path": str(bp), "exists": bp.is_file(), "models_available": available_models(), "error": None}
        if not out["exists"]:
            out["bench"] = self._starter()
            return f"no bench yet at {bp}; returned a starter", out
        try:
            out["bench"] = tomllib.loads(bp.read_text())
        except tomllib.TOMLDecodeError as e:
            raise ToolError(f"{bp}: not valid TOML ({e}); fix it by hand or delete it") from e
        try:
            bench_mod.load(bp)
        except bench_mod.BenchError as e:
            out["error"] = str(e)
        return f"bench at {bp}" + (f" (invalid: {out['error']})" if out["error"] else ""), out

    def t_save_bench(self, a):
        data = a.get("bench")
        if not isinstance(data, dict):
            raise ToolError("bench: give the bench as an object (the shape load_bench returns)")
        data = _clean(data)
        bp = self._bench_path(a.get("path"))
        if not bp.parent.parent.is_dir():
            raise ToolError(f"{bp.parent.parent} is not a folder")
        # regression: [providers] env_key passes that variable into the session and base_url receives it, so a
        # request could send any token to any URL. Providers are edited by hand; here they are kept as they are.
        on_disk = {}
        if bp.is_file():
            try:
                on_disk = tomllib.loads(bp.read_text()).get("providers") or {}
            except tomllib.TOMLDecodeError:
                on_disk = {}
        if "providers" in data and data["providers"] != on_disk:
            raise ToolError("providers: not editable here, because a provider sends an environment variable to a URL. "
                            "Edit [providers] in bench.toml by hand.")
        if on_disk:
            data["providers"] = on_disk
        try:
            text = tomlw.dumps(data)
        except ValueError as e:
            raise ToolError(f"bench: {e}") from e
        bp.parent.mkdir(exist_ok=True)
        tmp = bp.parent / f".bench.{uuid.uuid4().hex[:8]}.toml"
        try:
            tmp.write_text(text)
            try:
                b = bench_mod.load(tmp)
            except bench_mod.BenchError as e:
                raise ToolError(f"not saved: {str(e).replace(tmp.name, 'bench.toml')}") from e
            self._check_bench_paths(b)
            os.replace(tmp, bp)
        finally:
            tmp.unlink(missing_ok=True)
        geo = b.geo
        msg = (f"saved {bp}: {len(b.models)} model(s), {len(geo.questions) if geo else 0} question(s), "
               f"{len(geo.off_topic) if geo else 0} off-topic, {len(b.cases)} case(s)")
        return msg, {"path": str(bp), "saved": True, "toml": text}

    def t_estimate(self, a):
        b = self._load(a.get("path"))
        o = self._opts(a, b)
        jobs = plan(b, o)
        est = estimate(b, jobs, o.parallel or b.parallel)
        return f"{est['total_runs']} sessions, about {est['minutes']} min", est

    def t_start_run(self, a):
        b = self._load(a.get("path"))
        o = self._opts(a, b)
        jobs = plan(b, o)
        if not jobs:
            raise ToolError("nothing to run with these choices (check the areas, models and cases)")
        est = estimate(b, jobs, o.parallel or b.parallel)
        if a.get("confirm") is not True:
            return (f"needs confirmation: {est['total_runs']} sessions, about {est['minutes']} min, ~{est['tokens']:,} tokens. "
                    "Call again with confirm=true after the user agrees."), {"needs_confirmation": True, "estimate": est, **est}
        try:
            codex = find_codex()
            ar = self.runs.start(b, codex, o, jobs)
        except (CodexError, plugin_mod.PluginError) as e:
            raise ToolError(str(e)) from e
        return f"started {ar.id}: {ar.total} sessions", {"run_id": ar.id, "total": ar.total, "estimate": est}

    def t_run_status(self, a):
        st = self.runs.get(a.get("run_id")).status(int(a.get("since") or 0))
        return f"{st['state']}: {st['done']}/{st['total']}", st

    def t_stop_run(self, a):
        ar = self.runs.get(a.get("run_id"))
        if ar.state == "running":
            ar.runner.request_stop()
        return f"stopping {ar.id}", ar.status()

    def t_list_runs(self, a):
        runs = self._runs_dir(a.get("path"))
        out = []
        for d in sorted(runs.glob("*"), reverse=True) if runs.is_dir() else []:
            f = d / "summary.json"
            if not f.is_file():
                continue
            try:
                s = json.loads(f.read_text())
            except ValueError:
                continue
            m = s.get("meta", {})
            out.append({"run": d.name, "target": m.get("target"), "version": m.get("target_version"), "hash": m.get("target_hash"),
                        "models": m.get("models", []), "jobs": m.get("jobs"), "started": m.get("started"),
                        "finished": m.get("finished"), "stopped": m.get("stopped", False), "tag": (m.get("options") or {}).get("tag", ""),
                        "areas": (m.get("options") or {}).get("only", []), "errors": len(s.get("errors", []))})
        return f"{len(out)} run(s)", {"runs": out}

    def t_show_report(self, a):
        d = self._run_dir(a.get("path"), a.get("run"))
        summary = json.loads((d / "summary.json").read_text())
        advice = d / "advice.md"
        runs = self.t_list_runs(a)[1]["runs"]
        try:
            md = report_mod.markdown(summary)
        except Exception as e:  # a summary from an older version must still open
            md = f"(markdown report failed: {e!r})"
        return md, {"view": "report", "run": d.name, "summary": summary, "runs": runs,
                    "advice": advice.read_text() if advice.is_file() else None}

    def t_compare_runs(self, a):
        da, db = self._run_dir(a.get("path"), a.get("before")), self._run_dir(a.get("path"), a.get("after") or "latest")
        sa, sb = json.loads((da / "summary.json").read_text()), json.loads((db / "summary.json").read_text())
        rows = score_mod.compare(sa, sb)
        lines = [f"{r['model']} {r['metric']}: {r['before']:.0f} -> {r['after']:.0f} ({r['delta']:+.0f})"
                 + (f" [{r['lo']:+.0f}, {r['hi']:+.0f}] {r['verdict']}" if "lo" in r else "") for r in rows]
        return "\n".join(lines) or "no metric in common", {
            "view": "compare", "before": da.name, "after": db.name, "rows": rows,
            "before_hash": sa["meta"].get("target_hash"), "after_hash": sb["meta"].get("target_hash")}

    def t_get_trial(self, a):
        d = self._run_dir(a.get("path"), a.get("run"))
        f = d / "results.jsonl"
        if not f.is_file():
            raise ToolError(f"{d.name} has no results.jsonl")
        keep = []
        for line in f.read_text().splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if any(a.get(k) and r.get(k) != a[k] for k in ("text", "item", "model", "arm", "kind")):
                continue
            r = {k: v for k, v in r.items() if k not in ("trace",)}
            r["final_message"] = _cap(r.get("final_message"))
            r["commands"] = [{**c, "command": _cap(c.get("command"), 600), "output": _cap(c.get("output"), 1200)}
                             for c in (r.get("commands") or [])[:40]]
            keep.append(r)
            if len(keep) >= 200:
                break
        return f"{len(keep)} session(s)", {"run": d.name, "trials": keep}

    # -- JSON-RPC ------------------------------------------------------------
    def handle(self, msg) -> dict | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _err(None, -32600, "not a JSON-RPC 2.0 message")
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if method is None:  # a response to something we never sent
            return None
        if mid is None:  # notification
            return None
        try:
            if method == "initialize":
                want = params.get("protocolVersion")
                return _ok(mid, {"protocolVersion": want if want in PROTOCOLS else PROTOCOLS[0],
                                 "capabilities": {"tools": {"listChanged": False}},
                                 "serverInfo": {"name": "plugin-grade", "title": "Plugin Grade", "version": VERSION},
                                 "instructions": "Grade Codex plugins: edit the bench with load_bench/save_bench, start_run "
                                                 "(show the estimate first), poll run_status, then show_report."})
            if method == "ping":
                return _ok(mid, {})
            if method == "tools/list":
                return _ok(mid, {"tools": TOOLS})
            if method == "tools/call":
                return _ok(mid, self.call(params.get("name"), params.get("arguments") or {}))
            if method in ("resources/list", "prompts/list"):
                return _ok(mid, {method.split("/")[0]: []})
            return _err(mid, -32601, f"method not found: {method}")
        except Exception as e:  # never let one bad request kill the server
            return _err(mid, -32603, f"internal error: {e!r}")

    def call(self, name, args) -> dict:
        fn = getattr(self, f"t_{name}", None) if isinstance(name, str) and re.fullmatch(r"[a-z_]+", name) else None
        if fn is None:
            return {"content": [{"type": "text", "text": f"unknown tool {name!r}"}], "isError": True}
        if not isinstance(args, dict):
            return {"content": [{"type": "text", "text": "arguments must be an object"}], "isError": True}
        try:
            text, data = fn(args)
        except ToolError as e:
            return {"content": [{"type": "text", "text": str(e)}], "isError": True}
        except (bench_mod.BenchError, plugin_mod.PluginError, CodexError, FileNotFoundError) as e:
            return {"content": [{"type": "text", "text": str(e)}], "isError": True}
        return {"content": [{"type": "text", "text": text}], "structuredContent": data, "isError": False}


def _clean(v):
    """Drop None and empty containers the page sends for unset fields, so bench.toml stays minimal."""
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            x = _clean(x)
            if x is None or x == "" or (isinstance(x, (dict, list)) and not x and k not in ("questions", "models")):
                continue
            out[k] = x
        return out
    if isinstance(v, list):
        return [c for c in (_clean(x) for x in v) if c is not None and c != ""]
    return v


def _ok(mid, result):
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _err(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


# --------------------------------------------------------------------------- stdio
def serve_stdio(server: Server) -> int:
    out_lock = threading.Lock()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            resp = _err(None, -32700, "parse error")
        else:
            resp = server.handle(msg)
        if resp is not None:
            with out_lock:
                sys.stdout.write(json.dumps(resp) + "\n")
                sys.stdout.flush()
    server.runs.stop_all()
    return 0


# --------------------------------------------------------------------------- HTTP
LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")
ALLOW_HEADERS = "authorization, content-type, accept, mcp-session-id, mcp-protocol-version, last-event-id"


class HttpServer:
    """Streamable HTTP (JSON responses, no server-sent stream) on 127.0.0.1 only."""

    def __init__(self, server: Server, port: int = 8765, token: str | None = None, origins: list[str] | None = None,
                 static_dir: Path | None = None, oauth: oauth_mod.OAuth | None = None):
        self.server = server
        self.token = token  # optional fixed token (headless clients); browsers sign in with OAuth
        self.origin_list = [o.rstrip("/") for o in (origins or [])]
        self.origins = set(self.origin_list)
        self.oauth = oauth or oauth_mod.OAuth(self.origin_allowed, roots=server.roots)
        self.static_dir = Path(static_dir).resolve() if static_dir else None
        self.sessions: set[str] = set()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "plugin-grade"
            sys_version = ""

            def log_message(self, fmt, *args):  # keep stdout clean; the run log is in run_status
                pass

            # -- checks
            def _origin_ok(self) -> tuple[bool, str | None]:
                o = self.headers.get("Origin")
                if o is None:
                    return True, None
                o = o.rstrip("/")
                return outer.origin_allowed(o), o

            def _base(self) -> str:
                """This server as the client addressed it (Host is already checked to be loopback)."""
                return f"http://{(self.headers.get('Host') or f'127.0.0.1:{outer.port}').lower()}"

            def _host_ok(self) -> bool:
                h = (self.headers.get("Host") or "").lower()
                return any(h == f"{n}:{outer.port}" or h == n for n in LOCAL_HOSTS)

            def _auth(self) -> tuple[bool, str | None]:
                """(ok, why not). why is None when no token was sent at all."""
                got = self.headers.get("Authorization") or ""
                if not got.startswith("Bearer "):
                    return False, None
                raw = got[7:].strip()
                if outer.token and hmac.compare_digest(raw.encode(), outer.token.encode()):
                    return True, None
                why = outer.oauth.check(raw)
                return why is None, why

            def _send(self, code, body=b"", ctype="application/json", origin=None, extra=None):
                self.send_response(code)
                if origin:
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")
                    self.send_header("Access-Control-Expose-Headers", "Mcp-Session-Id, Mcp-Protocol-Version, WWW-Authenticate")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                if body:
                    self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def _gate(self, need_auth=True) -> tuple[bool, str | None]:
                if not self._host_ok():
                    self._send(403, b'{"error":"bad Host header"}')
                    return False, None
                ok, origin = self._origin_ok()
                if not ok:
                    self._send(403, b'{"error":"origin not allowed"}')
                    return False, None
                if need_auth:
                    ok, why = self._auth()
                    if not ok:
                        # MCP authorization: point the client at the resource metadata so it can sign in.
                        chal = f'Bearer resource_metadata="{self._base()}/.well-known/oauth-protected-resource/mcp"'
                        if why:
                            chal += ', error="invalid_token", error_description="' + why.replace('"', "'") + '"'
                        body = {"error": "invalid_token" if why else "unauthorized",
                                "error_description": why or "sign in: connect from the plugin-grade page or an MCP client with OAuth"}
                        self._send(401, json.dumps(body).encode(), origin=origin, extra={"WWW-Authenticate": chal})
                        return False, None
                return True, origin

            def _read_body(self, limit=64_000) -> bytes | None:
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = -1
                if n < 0 or n > limit:
                    return None
                return self.rfile.read(n)

            def _html(self, code, page: str, headers: dict):
                body = page.encode()
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def _paired(self) -> bool:
                """Is this the browser that opened the pairing link? (a local program cannot forge the cookie)"""
                try:
                    c = SimpleCookie(self.headers.get("Cookie") or "")
                except CookieError:
                    return False
                m = c.get(outer.cookie_name)
                return outer.oauth.device_ok(m.value if m else None)

            def _pair(self, q: dict) -> None:
                code = q.get("code") or ""
                if not hmac.compare_digest(code.encode(), outer.pair_code.encode()):
                    self._html(403, outer.oauth._page("Pairing link expired", "<p>This link is from an earlier start of "
                               "<code>pgrade serve</code>. Use the link it printed this time.</p>"),
                               {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})
                    return
                nxt = q.get("next") or ""
                if not (nxt and oauth_mod.OAuth._redirect_ok(outer.oauth, nxt.split("#", 1)[0])
                        and urlsplit(nxt).scheme in ("http", "https")):
                    nxt = outer.default_page(self._base())
                raw = outer.oauth.new_device()
                cookie = (f"{outer.cookie_name}={raw}; HttpOnly; SameSite=Strict; Path=/; Max-Age={365 * 24 * 3600}")
                self._send(302, extra={"Location": nxt, "Set-Cookie": cookie})

            def _oauth_post(self, path) -> None:
                ok, origin = self._gate(need_auth=False)
                if not ok:
                    return
                raw = self._read_body()
                if raw is None:
                    self._send(413, b'{"error":"invalid_request","error_description":"body too large"}', origin=origin)
                    return
                o = outer.oauth
                try:
                    if path == "/authorize" or path == "/oauth/codex-login":
                        # Only the consent page itself may press Allow or start a sign-in (no other site, no form post).
                        # regression (review): Origin alone can be forged by any local program; the pairing cookie cannot.
                        if origin != self._base() or not self._paired():
                            self._send(403, b'{"error":"access_denied","error_description":"only the consent page in a paired browser can do this"}')
                            return
                        if path == "/oauth/codex-login":
                            self._send(200, json.dumps({"message": outer.oauth.account.start_login() + "."}).encode())
                            return
                        code, page, headers = o.decide(dict(parse_qsl(raw.decode("utf-8", "replace"))))
                        if code == 302:
                            self._send(302, extra=headers)
                        else:
                            self._html(code, page, headers)
                        return
                    if path == "/register":
                        try:
                            meta = json.loads(raw or b"null")
                        except ValueError:
                            meta = None
                        self._send(201, json.dumps(o.register(meta)).encode(), origin=origin)
                        return
                    form = dict(parse_qsl(raw.decode("utf-8", "replace")))
                    if path == "/token":
                        self._send(200, json.dumps(o.token(form)).encode(), origin=origin, extra={"Pragma": "no-cache"})
                    else:  # /revoke (RFC 7009 answers 200 whether or not the token existed)
                        o.revoke(form)
                        self._send(200, b"{}", origin=origin)
                except oauth_mod.OAuthError as e:
                    self._send(e.status, json.dumps(e.body()).encode(), origin=origin)

            # -- methods
            def do_OPTIONS(self):
                ok, origin = self._gate(need_auth=False)
                if not ok:
                    return
                extra = {"Access-Control-Allow-Methods": "POST, GET, DELETE, OPTIONS",
                         "Access-Control-Allow-Headers": ALLOW_HEADERS, "Access-Control-Max-Age": "600"}
                if self.headers.get("Access-Control-Request-Private-Network") == "true":
                    extra["Access-Control-Allow-Private-Network"] = "true"
                self._send(204, origin=origin, extra=extra)

            def do_POST(self):
                if urlsplit(self.path).path in ("/register", "/token", "/revoke", "/authorize", "/oauth/codex-login"):
                    self._oauth_post(urlsplit(self.path).path)
                    return
                if urlsplit(self.path).path != "/mcp":
                    ok, _ = self._gate(need_auth=False)
                    if ok:
                        self._send(404, b'{"error":"not found"}')
                    return
                ok, origin = self._gate()
                if not ok:
                    return
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if n < 0:
                        self._send(400, b'{"error":"bad Content-Length"}', origin=origin)
                        return
                    if n > 8_000_000:
                        self._send(413, b'{"error":"too large"}', origin=origin)
                        return
                    msg = json.loads(self.rfile.read(n) or b"null")
                except ValueError:
                    self._send(400, json.dumps(_err(None, -32700, "parse error")).encode(), origin=origin)
                    return
                extra = {}
                if isinstance(msg, list):  # older clients batch; answer each
                    resps = [r for r in (outer.server.handle(m) for m in msg) if r is not None]
                    if not resps:
                        self._send(202, origin=origin)
                        return
                    self._send(200, json.dumps(resps).encode(), origin=origin)
                    return
                resp = outer.server.handle(msg)
                if resp is None:
                    self._send(202, origin=origin)
                    return
                if isinstance(msg, dict) and msg.get("method") == "initialize" and "result" in resp:
                    sid = uuid.uuid4().hex
                    outer.sessions.add(sid)
                    extra["Mcp-Session-Id"] = sid
                self._send(200, json.dumps(resp).encode(), origin=origin, extra=extra)

            def do_DELETE(self):
                ok, origin = self._gate()
                if ok:
                    outer.sessions.discard(self.headers.get("Mcp-Session-Id") or "")
                    self._send(204, origin=origin)

            def do_GET(self):
                path = urlsplit(self.path).path
                if path == "/mcp":
                    ok, origin = self._gate()
                    if ok:
                        self._send(405, b'{"error":"no server-sent stream; POST requests instead"}', origin=origin,
                                   extra={"Allow": "POST, DELETE, OPTIONS"})
                    return
                ok, origin = self._gate(need_auth=False)
                if not ok:
                    return
                if path == "/health":
                    self._send(200, json.dumps({"ok": True, "server": "plugin-grade", "version": VERSION}).encode(), origin=origin)
                    return
                if path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
                    self._send(200, json.dumps(outer.oauth.resource_metadata(self._base())).encode(), origin=origin)
                    return
                if path == "/.well-known/oauth-authorization-server":
                    self._send(200, json.dumps(outer.oauth.server_metadata(self._base())).encode(), origin=origin)
                    return
                if path == "/authorize":
                    code, page, headers = outer.oauth.authorize(dict(parse_qsl(urlsplit(self.path).query)), self._base(),
                                                                paired=self._paired())
                    if code == 302:
                        self._send(302, extra=headers)
                    else:
                        self._html(code, page, headers)
                    return
                if path == "/pair":
                    self._pair(dict(parse_qsl(urlsplit(self.path).query)))
                    return
                if path == "/oauth/codex-status":
                    if origin not in (None, self._base()) or not self._paired():
                        self._send(403, b'{"error":"origin not allowed"}')
                        return
                    a = outer.oauth.account.current()
                    self._send(200, json.dumps({"signed_in": bool(a.get("signed_in"))}).encode())
                    return
                if not outer.static_dir:
                    self._send(404, b'{"error":"not found"}')
                    return
                self._static(path)

            def _static(self, path):
                base = outer.static_dir
                rel = path.lstrip("/") or "index.html"
                target = (base / rel).resolve()
                if base not in target.parents and target != base or not target.is_file():
                    target = base / "index.html"  # single-page app: unknown paths load the app
                if not target.is_file():
                    self._send(404, b'{"error":"web app not built"}')
                    return
                body = target.read_bytes()
                ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store" if target.name == "index.html" else "public, max-age=31536000, immutable")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        # The pairing link (printed and opened by `pgrade serve`) gives the user's browser a cookie that Allow needs.
        self.pair_code = secrets.token_urlsafe(24)
        self.cookie_name = f"pgrade_pair_{self.port}"  # cookies on 127.0.0.1 are shared across ports
        checks_mod.BLOCKED_PORTS.add(self.port)

    def default_page(self, base: str | None = None) -> str:
        """Where pairing lands: the first --origin site, else this server's own page."""
        first = next(iter(self.origin_list), None)
        return f"{first}/" if first else f"{base or f'http://127.0.0.1:{self.port}'}/"

    def pair_url(self, next_page: str | None = None) -> str:
        from urllib.parse import urlencode
        q = {"code": self.pair_code, **({"next": next_page} if next_page else {})}
        return f"http://127.0.0.1:{self.port}/pair?{urlencode(q)}"

    def origin_allowed(self, origin: str) -> bool:
        """Origins that may call this server from a browser: loopback pages and the ones given with --origin."""
        origin = origin.rstrip("/")
        if origin in self.origins:
            return True
        u = urlsplit(origin)
        return u.scheme in ("http", "https") and u.hostname in ("127.0.0.1", "localhost", "::1")

    def serve_forever(self):
        self.httpd.serve_forever(poll_interval=0.2)

    def shutdown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        checks_mod.BLOCKED_PORTS.discard(self.port)
