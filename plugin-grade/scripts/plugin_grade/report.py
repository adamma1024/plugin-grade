"""Write report.md and report.html from summary.json."""
from __future__ import annotations

import html
import json
from pathlib import Path

COLS = [
    ("selection", "Selection", "pct"),
    ("false_trigger", "False triggers", "pct"),
    ("first_pick", "Picked first", "pct"),
    ("rec_share", "Rec. share", "pct"),
    ("score", "Score with plugin", "mean"),
    ("score_without", "Score without", "mean"),
    ("lift", "Lift", "mean"),
    ("pass_k", "pass^k", "pct"),
]


def fmt(metric: str, d: dict | None) -> str:
    if not d:
        return "–"
    if "pct" in d:
        s = f"{d['pct']:.0f}%"
        if d.get("lo") is not None:
            s += f" ({d['lo']:.0f}–{d['hi']:.0f})"
        if "n" in d:
            s += f" n={d['n']}"
        return s
    if d.get("mean") is None:
        return "–"
    sign = "+" if metric == "lift" and d["mean"] > 0 else ""
    s = f"{sign}{d['mean']:.0f}"
    if d.get("lo") is not None and d.get("hi") is not None:
        s += f" [{d['lo']:+.0f}, {d['hi']:+.0f}]"
    elif d.get("half") is not None:
        # Scores live on 0-100, so show the interval clipped to it rather than an impossible ±.
        s += f" ({max(0, d['mean'] - d['half']):.0f}–{min(100, d['mean'] + d['half']):.0f})"
        if "n" in d:
            s += f" n={d['n']}"
    if metric == "lift":
        s += f" {d.get('verdict', '')}"
    return s


def present_cols(summary: dict) -> list[tuple]:
    return [c for c in COLS if any(c[0] in m for m in summary["models"].values())]


def errors_cell(r: dict) -> str:
    """Errors are left out of scores; agent failures (timeouts, context overflow) count as 0."""
    failed = r.get("failed") or {}
    parts = [str(r.get("errors", 0))]
    if any(failed.values()):
        parts.append(", ".join(f"{n} timed out or out of context ({arm})" for arm, n in failed.items() if n))
    return "; ".join(parts)


def markdown(summary: dict) -> str:
    meta = summary["meta"]
    cols = present_cols(summary)
    lines = [f"# plugin-grade: {meta['target']} {meta.get('target_version', '')}", "",
             f"Run `{meta['run_id']}` · plugin hash `{meta['target_hash']}` · models {', '.join(meta['models'])}"
             f" · judges {', '.join(meta['judges']) or 'none'} · {meta['jobs']} trials"
             + (f" · rivals {', '.join(meta['rivals'])}" if meta.get("rivals") else ""), ""]
    if meta.get("stopped"):
        lines += ["**Run stopped early** (see Errors). Numbers below cover only finished trials.", ""]
    lines += ["## Report card", "", "Marked ✗ = below the pass line. Ranges are 95% intervals; a lift whose interval crosses 0 is a tie.", ""]
    lines.append("| Model | " + " | ".join(c[1] for c in cols) + " | Tokens/run | Sec/run | Errors |")
    lines.append("|---" * (len(cols) + 4) + "|")
    for m, r in summary["models"].items():
        cells = [fmt(k, r.get(k)) + (" ✗" if k in r.get("flags", []) else "") for k, _, _ in cols]
        tok = f"{r['tokens'] / 1000:.0f}k" if r.get("tokens") is not None else "–"
        sec = f"{r['seconds']:.0f}" if r.get("seconds") is not None else "–"
        lines.append(f"| {m} | " + " | ".join(cells) + f" | {tok} | {sec} | {errors_cell(r)} |")
    if summary.get("listing"):
        li = summary["listing"]
        lines += ["", f"## Listing: {li['score']}/100", "",
                  "What Codex and the plugin directory read before any task runs. No model calls."]
        lines += [""] + [f"- **{f['field']}**: {f['why']} Fix: {f['fix']}" for f in li["findings"]] if li["findings"] else ["", "All listing checks pass."]
    if summary["questions"]:
        models = list(summary["models"])
        lines += ["", "## Discoverability by question", "", "Times the plugin was opened, of trials.", "",
                  "| Question | Kind | Split | " + " | ".join(models) + " |", "|---" * (3 + len(models)) + "|"]
        for q, d in summary["questions"].items():
            cells = [f"{d['by_model'].get(m, {}).get('k', 0)}/{d['by_model'].get(m, {}).get('n', 0)}" for m in models]
            kind = "on-topic" if d["kind"] == "select" else "off-topic"
            lines.append(f"| {q} | {kind} | {d.get('split', '')} | " + " | ".join(cells) + " |")
    if summary["cases"]:
        lines += ["", "## Benchmark by case", "", "| Case | Model | Arm | Score | Checks passed | Rubric | Trials |", "|---|---|---|---|---|---|---|"]
        for cid, groups in summary["cases"].items():
            for key in sorted(groups):
                m, arm = key.split("|")
                g = groups[key]
                f = lambda v: "–" if v is None else f"{v:.0f}"
                lines.append(f"| {cid} | {m} | {arm} | {f(g['score'])} | {f(g['checks'])}% | {f(g['rubric'])} | {g['n']} |")
    if summary.get("judges"):
        j = summary["judges"]
        lines += ["", "## Judges", "", f"{j['lines']} rubric lines graded by 2+ judges: exact agreement {j['exact_agree_pct']:.0f}%, "
                  f"mean spread {j['mean_spread']:.2f} points on the 1–5 scale."]
    if summary["errors"]:
        lines += ["", "## Errors (left out of scores)", ""]
        for e in summary["errors"][:50]:
            lines.append(f"- `{e['key']}`: {e['error']}")
    return "\n".join(lines) + "\n"


CSS = """
:root{color-scheme:light dark;--bg:light-dark(#fff,#120d0b);--ink:light-dark(#111,#f3eee9);--red:#ff4a1c;--pen:light-dark(#d93a10,#ff7a52);--mute:light-dark(#5e5a57,#b3aaa3);--line:light-dark(#e3dfdb,#3a2f2a)}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,sans-serif}
header{background:var(--red);color:#111;padding:28px max(5vw,16px)}h1{margin:0;font-size:36px;line-height:1.05}header p{margin:8px 0 0}
main{padding:20px max(5vw,16px);max-width:1240px}h2{font-size:24px;margin:28px 0 8px}.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th{text-align:left;font-size:13px;color:var(--mute);border-bottom:1.5px solid var(--ink);padding:6px 10px 6px 0}
td{border-bottom:1px solid var(--line);padding:8px 10px 8px 0;white-space:nowrap}td.q{white-space:normal;min-width:16em}
.bad{color:var(--pen);font-weight:600;outline:2px solid var(--pen);outline-offset:-2px;border-radius:999px;padding:2px 8px}.mute{color:var(--mute);font-size:13px}
"""


def html_report(summary: dict, advice_md: str | None = None) -> str:
    e = html.escape
    meta = summary["meta"]
    cols = present_cols(summary)
    out = [f"<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
           f"<title>plugin-grade: {e(meta['target'])}</title><style>{CSS}</style></head><body>",
           f"<header><h1>{e(meta['target'])} report card</h1><p>Run {e(meta['run_id'])} · {meta['jobs']} trials · models {e(', '.join(meta['models']))}"
           f" · judges {e(', '.join(meta['judges']) or 'none')}</p></header><main>"]
    if meta.get("stopped"):
        out.append("<p class=bad>Run stopped early; see errors.</p>")
    out.append("<h2>Report card</h2><p class=mute>Circled = below the pass line. Ranges are 95% intervals.</p><div class=scroll><table><tr><th>Model</th>"
               + "".join(f"<th>{e(c[1])}</th>" for c in cols) + "<th>Tokens/run</th><th>Errors</th></tr>")
    for m, r in summary["models"].items():
        tds = "".join(f"<td><span class={'bad' if k in r.get('flags', []) else ''}>{e(fmt(k, r.get(k)))}</span></td>" for k, _, _ in cols)
        tok = f"{r['tokens'] / 1000:.0f}k" if r.get("tokens") else "–"
        out.append(f"<tr><td><b>{e(m)}</b></td>{tds}<td>{tok}</td><td>{e(errors_cell(r))}</td></tr>")
    out.append("</table></div>")
    if summary.get("listing"):
        li = summary["listing"]
        out.append(f"<h2>Listing: {li['score']}/100</h2>")
        out.append("<ul>" + "".join(f"<li><b>{e(f['field'])}</b>: {e(f['why'])} Fix: {e(f['fix'])}</li>" for f in li["findings"]) + "</ul>"
                   if li["findings"] else "<p class=mute>All listing checks pass.</p>")
    if summary["questions"]:
        models = list(summary["models"])
        out.append("<h2>Discoverability by question</h2><div class=scroll><table><tr><th>Question</th><th>Kind</th>"
                   + "".join(f"<th>{e(m)}</th>" for m in models) + "</tr>")
        for q, d in summary["questions"].items():
            kind = "on-topic" if d["kind"] == "select" else "off-topic"
            cells = "".join(f"<td>{d['by_model'].get(m, {}).get('k', 0)}/{d['by_model'].get(m, {}).get('n', 0)}</td>" for m in models)
            out.append(f"<tr><td class=q>{e(q)}</td><td>{kind}</td>{cells}</tr>")
        out.append("</table></div>")
    if summary["cases"]:
        out.append("<h2>Benchmark by case</h2><div class=scroll><table><tr><th>Case</th><th>Model</th><th>Arm</th><th>Score</th><th>Checks</th><th>Rubric</th></tr>")
        f = lambda v: "–" if v is None else f"{v:.0f}"
        for cid, groups in summary["cases"].items():
            for key in sorted(groups):
                m, arm = key.split("|")
                g = groups[key]
                out.append(f"<tr><td>{e(cid)}</td><td>{e(m)}</td><td>{arm}</td><td>{f(g['score'])}</td><td>{f(g['checks'])}%</td><td>{f(g['rubric'])}</td></tr>")
        out.append("</table></div>")
    if advice_md:
        out.append(f"<h2>Advice</h2><pre style='white-space:pre-wrap'>{e(advice_md)}</pre>")
    if summary["errors"]:
        out.append("<h2>Errors</h2><ul>" + "".join(f"<li><code>{e(x['key'])}</code>: {e(x['error'] or '')}</li>" for x in summary["errors"][:50]) + "</ul>")
    out.append("</main></body></html>")
    return "\n".join(out)


def write(run_dir: Path) -> tuple[Path, Path]:
    summary = json.loads((run_dir / "summary.json").read_text())
    md = run_dir / "report.md"
    md.write_text(markdown(summary))
    advice = run_dir / "advice.md"
    h = run_dir / "report.html"
    h.write_text(html_report(summary, advice.read_text() if advice.exists() else None))
    return md, h
