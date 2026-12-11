"""Collect failure evidence from a run into evidence.md for the grade-advise skill."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

from . import plugin as plugin_mod


def _rows(run_dir: Path) -> list[dict]:
    return [json.loads(l) for l in (run_dir / "results.jsonl").read_text().splitlines() if l.strip()]


def _snip(text: str, n: int = 240) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n] + "…"


def build(run_dir: Path) -> str:
    meta = json.loads((run_dir / "meta.json").read_text())
    summary = json.loads((run_dir / "summary.json").read_text())
    rows = _rows(run_dir)
    target = meta["target"]
    p = plugin_mod.load(meta["target_path"])
    out = [f"# Evidence for {target} (run {meta['run_id']})", "",
           "Facts only. Every advice item must cite lines from here or from the traces named here.", "",
           "## Plugin as shipped", "",
           f"- manifest: `{p.manifest_path}`",
           f"- description: {p.description!r}",
           f"- display name: {p.display_name!r}"]
    for s in p.skills:
        out.append(f"- skill `{p.name}:{s.name}` ({s.tokens} tokens, `{s.path}`): {s.description!r}")
    if p.mcp_servers:
        out.append(f"- MCP servers: {', '.join(p.mcp_servers)}")
    big = [s for s in p.skills if s.tokens > 2500]
    if big:
        out.append(f"- large skills (loaded whole on every use): {', '.join(f'{s.name} ~{s.tokens} tokens' for s in big)}")

    li = summary.get("listing")
    if li and li["findings"]:
        out += ["", f"## Listing findings ({li['score']}/100)", ""]
        out += [f"- `{f['field']}`: {f['why']} Fix: {f['fix']}" for f in li["findings"]]
    out += ["", "## Report card", ""]
    for m, r in summary["models"].items():
        bits = []
        for k in ("selection", "false_trigger", "first_pick", "rec_share", "pass_k"):
            if k in r:
                bits.append(f"{k} {r[k]['pct']:.0f}% ({r[k]['k']}/{r[k]['n']})")
        for k in ("score", "score_without", "lift"):
            if k in r and r[k].get("mean") is not None:
                bits.append(f"{k} {r[k]['mean']:.0f}")
        out.append(f"- **{m}**: " + "; ".join(bits) + (f"; below pass line: {', '.join(r['flags'])}" if r.get("flags") else ""))

    misses = [r for r in rows if r["kind"] == "select" and not r.get("error") and not r.get("picked")]
    if misses:
        out += ["", f"## Not picked on on-topic questions ({len(misses)})", ""]
        for r in misses[:40]:
            rival = f" picked instead: {', '.join(r['picks'])}." if r.get("picks") else ""
            out.append(f"- [{r['model']}] \"{r['text']}\" ({r.get('split')}).{rival} Reply began: {_snip(r.get('final_message'))} (trace `{r['trace']}`)")
        by_q = Counter(r["text"] for r in misses)
        out.append("")
        out.append("Most missed: " + "; ".join(f"\"{q}\" x{n}" for q, n in by_q.most_common(5)))

    falses = [r for r in rows if r["kind"] == "offtopic" and not r.get("error") and r.get("picked")]
    if falses:
        out += ["", f"## Opened on off-topic probes ({len(falses)})", ""]
        for r in falses[:20]:
            out.append(f"- [{r['model']}] \"{r['text']}\" (trace `{r['trace']}`)")

    recs = [r for r in rows if r["kind"] == "recommend" and not r.get("error")]
    if recs:
        out += ["", "## Recommendation answers", ""]
        for r in recs[:20]:
            named = ", ".join(r.get("mentions", [])) or "none of the tracked plugins"
            out.append(f"- [{r['model']}] \"{r['text']}\": named {named}. {_snip(r.get('final_message'), 200)}")

    fails = defaultdict(list)
    lows = []
    for r in rows:
        if r["kind"] != "bench" or r.get("error"):
            continue
        for c in r.get("checks", []) or []:
            if not c["passed"]:
                fails[(r["item"], r["arm"], c["check"])].append(r)
        for v in r.get("verdicts", []) or []:
            for cid, sc in v["scores"].items():
                if sc <= 2:
                    lows.append((r, v["judge"], cid, sc, v["evidence"].get(cid, "")))
    if fails:
        out += ["", "## Failed checks", ""]
        for (case, arm, label), rs in sorted(fails.items()):
            models = Counter(r["model"] for r in rs)
            detail = next((c["detail"] for c in rs[0]["checks"] if c["check"] == label), "")
            out.append(f"- case `{case}` arm {arm}: `{label}` failed {len(rs)}x ({', '.join(f'{m} x{n}' for m, n in models.items())}). "
                       f"Detail: {_snip(detail, 300)} (e.g. trace `{rs[0]['trace']}`, diff `{rs[0].get('diff')}`)")
    if lows:
        out += ["", "## Low rubric scores (1–2)", ""]
        for r, j, cid, sc, ev in lows[:40]:
            out.append(f"- case `{r['item']}` [{r['model']}, {r['arm']}] `{cid}` = {sc} by {j}: {_snip(ev, 300)}")

    worse = []
    for cid, groups in summary["cases"].items():
        for key, g in groups.items():
            m, arm = key.split("|")
            if arm == "with":
                w = groups.get(f"{m}|without")
                if w and g["score"] is not None and w["score"] is not None and g["score"] < w["score"]:
                    worse.append(f"- case `{cid}` on {m}: {g['score']:.0f} with the plugin vs {w['score']:.0f} without")
    if worse:
        out += ["", "## Plugin made things worse", ""] + worse
    if summary["errors"]:
        out += ["", f"## Errors ({len(summary['errors'])}, left out of scores)", ""]
        out += [f"- `{e['key']}`: {e['error']}" for e in summary["errors"][:20]]
    return "\n".join(out) + "\n"


def write(run_dir: Path) -> Path:
    path = run_dir / "evidence.md"
    path.write_text(build(run_dir))
    return path
