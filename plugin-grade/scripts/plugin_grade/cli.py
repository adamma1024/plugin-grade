"""pgrade: the command line the plugin's skills drive."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import bench as bench_mod
from . import evidence as evidence_mod
from . import lint as lint_mod
from . import plugin as plugin_mod
from . import report as report_mod
from . import score as score_mod
from .codexenv import AuthBridge, CodexError, feature_names, find_codex, isolation_flags
from .runner import Options, Runner, estimate, plan

EXIT_CONFIRM = 3


def find_bench(arg: str | None) -> Path:
    if arg:
        return Path(arg).resolve()
    here = Path.cwd().resolve()
    for d in [here, *here.parents]:
        cand = d / ".plugin-grade" / "bench.toml"
        if cand.is_file():
            return cand
    raise bench_mod.BenchError("no .plugin-grade/bench.toml here or above. Run the grade-setup skill, or pass --bench PATH.")


def find_run(bench_path: Path, ref: str) -> Path:
    runs = bench_path.parent / "runs"
    if ref == "latest":
        dirs = sorted((d for d in runs.glob("*") if (d / "summary.json").exists()), key=lambda d: d.name)
        if not dirs:
            raise FileNotFoundError(f"no finished runs in {runs}")
        return dirs[-1]
    p = Path(ref)
    if p.is_dir():
        return p.resolve()
    if (runs / ref).is_dir():
        return runs / ref
    tagged = sorted(d for d in runs.glob(f"*-{ref}") if (d / "summary.json").exists())
    if tagged:
        return tagged[-1]  # a tag names its latest run
    raise FileNotFoundError(f"run '{ref}' not found in {runs} (give a run folder name, a tag, or 'latest')")


def cmd_doctor(a) -> int:
    print(f"python {sys.version.split()[0]}")
    codex = find_codex()
    ver = subprocess.run([codex, "--version"], capture_output=True, text=True).stdout.strip()
    print(f"codex: {codex} ({ver})")
    feats = feature_names(codex)
    flags = isolation_flags(feats)
    print("isolation flags: " + " ".join(flags))
    for n in AuthBridge().preflight():
        print("note: " + n)
    print("auth: " + ("CODEX_API_KEY" if AuthBridge().api_key else f"ChatGPT login at {AuthBridge().source}"))
    print("ok")
    return 0


def cmd_inspect(a) -> int:
    p = plugin_mod.load(a.plugin)
    print(json.dumps({"name": p.name, "version": p.version, "display_name": p.display_name, "description": p.description,
                      "manifest": str(p.manifest_path), "mcp_servers": p.mcp_servers,
                      "skills": [{"name": s.name, "description": s.description, "tokens": s.tokens, "path": str(s.path)} for s in p.skills]},
                     indent=2))
    return 0


def cmd_lint(a) -> int:
    target = a.plugin or (str(bench_mod.load(find_bench(a.bench)).plugin) if not a.plugin else a.plugin)
    p = plugin_mod.load(target)
    res = lint_mod.check(p)
    print(f"listing score {res['score']}/100 for {p.name} ({res['checks']} checks, {len(res['findings'])} to fix)")
    for f in res["findings"]:
        print(f"- {f['field']}: {f['why']} Fix: {f['fix']}")
    return 0


def _opts(a) -> Options:
    only = set(a.only.split(",")) if getattr(a, "only", None) else {"geo", "rec", "bench"}
    bad = only - {"geo", "rec", "bench"}
    if bad:
        raise bench_mod.BenchError(f"--only: unknown part(s) {sorted(bad)}; use geo, rec, bench")
    return Options(only=only, models=a.models.split(",") if a.models else None, trials=a.trials,
                   cases=a.cases.split(",") if a.cases else None, split=a.split,
                   plugin=Path(a.plugin).resolve() if a.plugin else None, parallel=a.parallel, tag=a.tag or "", keep=a.keep)


def cmd_validate(a) -> int:
    b = bench_mod.load(find_bench(a.bench))
    p = plugin_mod.load(b.plugin)
    rivals = [plugin_mod.resolve_ref(r, b.root) for r in (b.geo.competitors if b.geo else [])]
    print(f"ok: {b.path}")
    print(f"plugin {p.name} {p.version}: {len(p.skills)} skill(s), {len(p.mcp_servers)} MCP server(s)")
    print(f"models: {', '.join(m.raw for m in b.models)}; trials {b.trials}; judges: {', '.join(j.raw for j in b.judges) or 'none'}")
    if b.geo:
        hold = sum(1 for q in b.geo.questions if bench_mod.split_of(q, b.geo.holdout) == "holdout")
        print(f"geo: {len(b.geo.questions)} questions ({hold} held out), {len(b.geo.off_topic)} off-topic, "
              f"{len(b.geo.recommend) or min(3, len(b.geo.questions))} recommendation prompts, rivals: {', '.join(str(r) for r in rivals) or 'none'}")
    for c in b.cases:
        print(f"case {c.id}: {len(c.checks)} check(s), {len(c.rubric)} rubric line(s), workspace {c.workspace or '(empty)'}")
    return 0


def cmd_estimate(a) -> int:
    b = bench_mod.load(find_bench(a.bench))
    o = _opts(a)
    jobs = plan(b, o)
    print(json.dumps(estimate(b, jobs, o.parallel or b.parallel), indent=2))
    return 0


def cmd_run(a) -> int:
    b = bench_mod.load(find_bench(a.bench))
    o = _opts(a)
    jobs = plan(b, o)
    if not jobs:
        print("nothing to run with these filters")
        return 1
    est = estimate(b, jobs, o.parallel or b.parallel)
    if not a.yes:
        print(json.dumps({"needs_confirmation": True, **est}, indent=2))
        print("Show this estimate to the user. Re-run with --yes only after they agree.")
        return EXIT_CONFIRM
    r = Runner(b, find_codex(), o, log=lambda line: print(line, flush=True))
    print(f"run {r.run_id}: {len(jobs)} trials -> {r.out}", flush=True)
    try:
        summary = r.run(jobs)
    except KeyboardInterrupt:  # a Ctrl-C outside the trial pool (setup or summary)
        print("stopped by Ctrl-C before results were written; partial rows, if any, are in "
              f"{r.out / 'results.partial.jsonl'}", flush=True)
        return 130
    md, h = report_mod.write(r.out)
    evidence_mod.write(r.out)
    print(f"report: {md}\nhtml:   {h}")
    print(md.read_text())
    return 2 if summary["meta"].get("stopped") else 0


def cmd_report(a) -> int:
    run = find_run(find_bench(a.bench), a.run)
    md, h = report_mod.write(run)
    print(md.read_text())
    print(f"html: {h}")
    return 0


def cmd_evidence(a) -> int:
    run = find_run(find_bench(a.bench), a.run)
    p = evidence_mod.write(run)
    print(p.read_text())
    return 0


def cmd_compare(a) -> int:
    bp = find_bench(a.bench)
    ra, rb = find_run(bp, a.before), find_run(bp, a.after)
    sa = json.loads((ra / "summary.json").read_text())
    sb = json.loads((rb / "summary.json").read_text())
    rows = score_mod.compare(sa, sb)
    print(f"before {ra.name} ({sa['meta']['target_hash']}) -> after {rb.name} ({sb['meta']['target_hash']})")
    print("Rates: 95% interval on the change; gain or loss only when it excludes 0.")
    print("| Model | Metric | Before | After | Change | 95% interval | Verdict |\n|---|---|---|---|---|---|---|")
    for r in rows:
        ci = f"[{r['lo']:+.0f}, {r['hi']:+.0f}]" if "lo" in r else ""
        print(f"| {r['model']} | {r['metric']} | {r['before']:.0f} | {r['after']:.0f} | {r['delta']:+.0f} | {ci} | {r.get('verdict', '')} |")
    if not rows:
        print("(no metric in common)")
    return 0


def cmd_runs(a) -> int:
    runs = find_bench(a.bench).parent / "runs"
    for d in sorted(runs.glob("*")):
        if (d / "summary.json").exists():
            m = json.loads((d / "summary.json").read_text())["meta"]
            print(f"{d.name}  {m['target']} {m['target_hash']}  {m['jobs']} trials  {', '.join(m['models'])}")
    return 0


def cmd_mcp(a) -> int:
    from . import mcp_server
    # regression: no roots meant any folder; a prompt-injected client could save run checks anywhere.
    return mcp_server.serve_stdio(mcp_server.Server(roots=[Path(r) for r in a.root] or [Path.cwd()]))


WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


def cmd_serve(a) -> int:
    import threading
    import webbrowser
    from . import mcp_server
    roots = [Path(r).expanduser().resolve() for r in (a.root or [str(Path.cwd())])]
    for r in roots:
        if not r.is_dir():
            raise FileNotFoundError(f"--root {r} is not a folder")
    token = a.token  # optional: browsers and MCP clients sign in with OAuth (your Codex login)
    static = Path(a.web).resolve() if a.web else (WEB_DIST if (WEB_DIST / "index.html").is_file() else None)
    server = mcp_server.Server(roots=roots)
    http = mcp_server.HttpServer(server, port=a.port, token=token, origins=a.origin or [], static_dir=static)
    mcp_url = f"http://127.0.0.1:{http.port}/mcp"
    from urllib.parse import quote
    frag = f"#mcp={quote(mcp_url, safe='')}" + (f"&token={quote(token, safe='')}" if token else "")
    page = f"{a.origin[0].rstrip('/')}/" if a.origin else (f"http://127.0.0.1:{http.port}/" if static else None)
    print(f"plugin-grade MCP server on {mcp_url}")
    print(f"folders it may use: {', '.join(map(str, roots))}")
    print("sign-in: press Connect with Codex on the page, then Allow (OAuth, tied to your Codex login)"
          + (f"; fixed token also accepted: {token}" if token else ""))
    if page:
        # The pairing link marks this browser as yours, so only it can press Allow (no other program can).
        pair = http.pair_url(page + frag)
        print(f"open (pairs this browser once, then opens the page): {pair}")
    if static:
        print(f"web app: http://127.0.0.1:{http.port}/")
    for o in a.origin or []:
        print(f"hosted app: {o.rstrip('/')}/")
    print("Ctrl-C stops the server (and any run it started).", flush=True)
    if a.open and page:
        threading.Timer(0.5, lambda: webbrowser.open(pair)).start()
    try:
        http.serve_forever()
    except KeyboardInterrupt:
        print("stopping...", flush=True)
    finally:
        server.runs.stop_all()
        http.shutdown()
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="pgrade", description="Grade a Codex plugin across models.")
    ap.add_argument("--bench", help="path to bench.toml (default: .plugin-grade/bench.toml here or above)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="check Codex, isolation flags and login")
    s = sub.add_parser("inspect", help="print a plugin's manifest, skills and MCP servers as JSON")
    s.add_argument("plugin")
    sub.add_parser("validate", help="check bench.toml")
    s = sub.add_parser("lint", help="check the plugin's listing: manifest fields and skill descriptions (no model calls)")
    s.add_argument("plugin", nargs="?", help="plugin folder (default: the bench's plugin)")

    def run_args(s):
        s.add_argument("--only", help="comma list of geo,rec,bench")
        s.add_argument("--models", help="comma list, a subset of bench models")
        s.add_argument("--trials", type=int)
        s.add_argument("--cases", help="comma list of case ids")
        s.add_argument("--split", choices=["all", "train", "holdout"], default="all")
        s.add_argument("--plugin", help="grade this plugin folder instead (a variant)")
        s.add_argument("--parallel", type=int)
        s.add_argument("--tag")
        s.add_argument("--keep", action="store_true", help="keep sealed homes and workspaces for debugging")
    run_args(sub.add_parser("estimate", help="count trials and estimate time and tokens"))
    s = sub.add_parser("run", help="run the matrix (asks for --yes after showing the estimate)")
    run_args(s)
    s.add_argument("--yes", action="store_true")
    for name in ("report", "evidence"):
        s = sub.add_parser(name)
        s.add_argument("run", nargs="?", default="latest")
    s = sub.add_parser("compare")
    s.add_argument("before")
    s.add_argument("after", nargs="?", default="latest")
    sub.add_parser("runs", help="list finished runs")
    s = sub.add_parser("mcp", help="run as an MCP server on stdio (for Codex and other MCP clients)")
    s.add_argument("--root", action="append", default=[], help="folder with your plugins (repeatable; default: current folder)")
    s = sub.add_parser("serve", help="run the MCP server over HTTP on 127.0.0.1 for the web app")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--root", action="append", help="folder with your plugins (repeatable; default: current folder)")
    s.add_argument("--origin", action="append", help="hosted web app origin allowed to call it, e.g. https://plugin-grade.vercel.app")
    s.add_argument("--token", help="also accept this fixed bearer token (for headless clients; browsers sign in with OAuth)")
    s.add_argument("--web", help="serve this built web app folder (default: plugin-grade/web/dist when built)")
    s.add_argument("--open", action="store_true", help="open the web app in the browser")
    a = ap.parse_args(argv)
    try:
        return {"doctor": cmd_doctor, "inspect": cmd_inspect, "validate": cmd_validate, "lint": cmd_lint, "estimate": cmd_estimate,
                "run": cmd_run, "report": cmd_report, "evidence": cmd_evidence, "compare": cmd_compare,
                "runs": cmd_runs, "mcp": cmd_mcp, "serve": cmd_serve}[a.cmd](a)
    except (bench_mod.BenchError, plugin_mod.PluginError, CodexError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
