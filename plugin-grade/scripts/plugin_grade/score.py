"""Aggregate run rows into the report card. Pure functions, no I/O."""
from __future__ import annotations

import math
import random
from collections import defaultdict


# Two-sided 95% Student t quantiles by degrees of freedom; 1.96 from 30 up.
T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228,
       12: 2.179, 15: 2.131, 20: 2.086, 25: 2.060, 30: 2.042}


def t95(df: int) -> float:
    if df >= 30:
        return 1.96 if df > 60 else 2.0
    return T95.get(df) or T95[max(k for k in T95 if k <= df)]


def mean_ci(values: list[float]) -> tuple[float | None, float | None]:
    """Mean and 95% half-width (Student t). Half-width is None below n=2."""
    if not values:
        return None, None
    n = len(values)
    m = sum(values) / n
    if n < 2:
        return m, None
    sd = math.sqrt(sum((v - m) ** 2 for v in values) / (n - 1))
    return m, t95(n - 1) * sd / math.sqrt(n)


def wilson(k: int, n: int) -> tuple[float | None, float | None, float | None]:
    """Rate in percent with a 95% Wilson interval; sane at 0/n and n/n."""
    if n == 0:
        return None, None, None
    z = 1.96
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return 100 * p, 100 * max(0.0, centre - half), 100 * min(1.0, centre + half)


def paired_lift(withs: list[dict], withouts: list[dict], draws: int = 2000, seed: int = 7) -> dict | None:
    """Lift = mean over cases of (case mean with plugin - case mean without), same model.

    95% interval from a two-stage bootstrap: resample cases, then trials inside each arm of
    each case. Pairing by case removes case difficulty from the noise, which an unpaired
    interval over all trials does not. Fixed seed, so a report never changes on re-render.
    """
    by_case: dict = defaultdict(lambda: ([], []))
    for r in withs:
        by_case[r["item"]][0].append(r["score"])
    for r in withouts:
        by_case[r["item"]][1].append(r["score"])
    pairs = [(w, wo) for w, wo in by_case.values() if w and wo]
    if not pairs:
        return None
    mean = sum(sum(w) / len(w) - sum(wo) / len(wo) for w, wo in pairs) / len(pairs)
    n_trials = sum(len(w) + len(wo) for w, wo in pairs)
    if n_trials <= 2 * len(pairs) and len(pairs) < 2:
        return {"mean": mean, "lo": None, "hi": None, "half": None, "verdict": "tie", "cases": len(pairs)}
    rng = random.Random(seed)
    stats = []
    for _ in range(draws):
        acc = 0.0
        for _ in range(len(pairs)):
            w, wo = pairs[rng.randrange(len(pairs))]
            acc += sum(rng.choice(w) for _ in w) / len(w) - sum(rng.choice(wo) for _ in wo) / len(wo)
        stats.append(acc / len(pairs))
    stats.sort()
    lo, hi = stats[int(0.025 * draws)], stats[int(0.975 * draws) - 1]
    verdict = "gain" if lo > 0 else "loss" if hi < 0 else "tie"
    return {"mean": mean, "lo": lo, "hi": hi, "half": None, "verdict": verdict, "cases": len(pairs)}


def row_score(check_rate: float | None, rubric: float | None, weights: dict) -> float | None:
    parts = []
    if check_rate is not None:
        parts.append((100 * check_rate, float(weights.get("checks", 1))))
    if rubric is not None:
        parts.append((rubric, float(weights.get("rubric", 1))))
    total = sum(w for _, w in parts)
    if not parts or total <= 0:
        return None
    return sum(v * w for v, w in parts) / total


def ok(row: dict) -> bool:
    """Rows that count. Infrastructure errors are left out; agent failures (timeouts) count, scored 0."""
    return not row.get("error")


def summarize(rows: list[dict], models: list[str], target: str, pass_lines: dict) -> dict:
    out = {"models": {}, "cases": {}, "questions": {}, "errors": [], "judges": {}}
    by_model = defaultdict(list)
    for r in rows:
        by_model[r["model"]].append(r)
        if r.get("error"):
            out["errors"].append({k: r.get(k) for k in ("key", "model", "kind", "item", "error")})

    for m in models:
        rs = by_model.get(m, [])
        sel = [r for r in rs if r["kind"] == "select" and ok(r)]
        off = [r for r in rs if r["kind"] == "offtopic" and ok(r)]
        rec = [r for r in rs if r["kind"] == "recommend" and ok(r)]
        withs = [r for r in rs if r["kind"] == "bench" and r["arm"] == "with" and ok(r) and r.get("score") is not None]
        withouts = [r for r in rs if r["kind"] == "bench" and r["arm"] == "without" and ok(r) and r.get("score") is not None]
        res = {"errors": sum(1 for r in rs if r.get("error")), "runs": len(rs)}
        bench_rows = [r for r in rs if r["kind"] == "bench" and ok(r)]
        if bench_rows:
            res["failed"] = {arm: sum(1 for r in bench_rows if r["arm"] == arm and r.get("failed")) for arm in ("with", "without")}

        if sel:
            k = sum(1 for r in sel if r["picked"])
            res["selection"] = dict(zip(("pct", "lo", "hi"), wilson(k, len(sel))), k=k, n=len(sel))
            rivals = [r for r in sel if r.get("picks")]
            if rivals and any(len(r.get("installed", [])) > 1 for r in sel):
                first = sum(1 for r in rivals if r["picks"][0] == target)
                res["first_pick"] = dict(zip(("pct", "lo", "hi"), wilson(first, len(rivals))), k=first, n=len(rivals))
        if off:
            k = sum(1 for r in off if r["picked"])
            res["false_trigger"] = dict(zip(("pct", "lo", "hi"), wilson(k, len(off))), k=k, n=len(off))
        if rec:
            hits = [r for r in rec if target in r.get("mentions", [])]
            res["rec_share"] = dict(zip(("pct", "lo", "hi"), wilson(len(hits), len(rec))), k=len(hits), n=len(rec))
            if hits:
                res["rec_position"] = sum(r["mentions"].index(target) + 1 for r in hits) / len(hits)
        if withs:
            mean, half = mean_ci([r["score"] for r in withs])
            res["score"] = {"mean": mean, "half": half, "n": len(withs)}
            per_case = defaultdict(list)
            for r in withs:
                if r.get("all_pass") is not None:
                    per_case[r["item"]].append(r["all_pass"])
            if per_case:
                passed = sum(1 for v in per_case.values() if all(v))
                res["pass_k"] = {"pct": 100 * passed / len(per_case), "k": passed, "n": len(per_case)}
        if withouts:
            mean, half = mean_ci([r["score"] for r in withouts])
            res["score_without"] = {"mean": mean, "half": half, "n": len(withouts)}
        if withs and withouts:
            lift = paired_lift(withs, withouts)
            if lift:
                res["lift"] = lift
        tok = [r["tokens"] for r in rs if ok(r) and r.get("tokens") is not None]
        sec = [r["seconds"] for r in rs if ok(r) and r.get("seconds") is not None]
        res["tokens"] = sum(tok) / len(tok) if tok else None
        res["seconds"] = sum(sec) / len(sec) if sec else None
        res["flags"] = flags(res, pass_lines)
        out["models"][m] = res

    cases = defaultdict(lambda: defaultdict(list))
    for r in rows:
        if r["kind"] == "bench" and ok(r):
            cases[r["item"]][(r["model"], r["arm"])].append(r)
    for cid, groups in cases.items():
        out["cases"][cid] = {}
        for (m, arm), rs in groups.items():
            sc = [r["score"] for r in rs if r.get("score") is not None]
            cr = [r["check_rate"] for r in rs if r.get("check_rate") is not None]
            rb = [r["rubric_score"] for r in rs if r.get("rubric_score") is not None]
            out["cases"][cid][f"{m}|{arm}"] = {
                "score": sum(sc) / len(sc) if sc else None,
                "checks": 100 * sum(cr) / len(cr) if cr else None,
                "rubric": sum(rb) / len(rb) if rb else None,
                "n": len(rs),
            }

    qs = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for r in rows:
        if r["kind"] in ("select", "offtopic") and ok(r):
            cell = qs[(r["kind"], r["text"])][r["model"]]
            cell[0] += 1 if r["picked"] else 0
            cell[1] += 1
    for (kind, text), cells in qs.items():
        out["questions"][text] = {"kind": kind, "split": next((r.get("split") for r in rows if r.get("text") == text), "train"),
                                  "by_model": {m: {"k": c[0], "n": c[1]} for m, c in cells.items()}}

    diffs = []
    for r in rows:
        vs = r.get("verdicts") or []
        if len(vs) >= 2:
            for cid in vs[0]["scores"]:
                vals = [v["scores"][cid] for v in vs if cid in v["scores"]]
                diffs.append(max(vals) - min(vals))
    if diffs:
        out["judges"] = {"lines": len(diffs), "mean_spread": sum(diffs) / len(diffs),
                         "exact_agree_pct": 100 * sum(1 for d in diffs if d == 0) / len(diffs)}
    return out


def flags(res: dict, pass_lines: dict) -> list[str]:
    """Metrics below their pass line; the report circles these in red."""
    f = []
    if "selection" in res and res["selection"]["pct"] < pass_lines["selection"]:
        f.append("selection")
    if "false_trigger" in res and res["false_trigger"]["pct"] > pass_lines["false_trigger"]:
        f.append("false_trigger")
    if "rec_share" in res and res["rec_share"]["pct"] < pass_lines["rec_share"]:
        f.append("rec_share")
    if "score" in res and res["score"]["mean"] < pass_lines["score"]:
        f.append("score")
    if "lift" in res and res["lift"]["mean"] < pass_lines["lift"]:
        f.append("lift")
    if "pass_k" in res and res["pass_k"]["pct"] < pass_lines["pass_k"]:
        f.append("pass_k")
    return f


def diff_ci(k1: int, n1: int, k2: int, n2: int) -> tuple[float, float, float]:
    """Difference of two rates (after - before) in points, with Newcombe's 95% interval (Wilson-based)."""
    p1, l1, u1 = (x / 100 for x in wilson(k1, n1))
    p2, l2, u2 = (x / 100 for x in wilson(k2, n2))
    d = p2 - p1
    lo = d - math.sqrt((p2 - l2) ** 2 + (u1 - p1) ** 2)
    hi = d + math.sqrt((u2 - p2) ** 2 + (p1 - l1) ** 2)
    return 100 * d, 100 * lo, 100 * hi


RATES = ("selection", "false_trigger", "rec_share", "first_pick", "pass_k")
HIGHER_IS_BETTER = {"false_trigger": False}


def compare(a: dict, b: dict) -> list[dict]:
    """Per model (and pooled over models for rates), metric changes from summary a (before) to b (after).

    Rates carry a 95% interval on the change; verdict is gain / loss only when the interval excludes 0
    in the good / bad direction, otherwise tie. Means (score, lift) are shown without a verdict.
    """
    rows = []
    pooled: dict[str, list[int]] = {}
    for m in sorted(set(a["models"]) & set(b["models"])):
        for metric in (*RATES, "score", "lift"):
            key = "mean" if metric in ("score", "lift") else "pct"
            x, y = a["models"][m].get(metric), b["models"][m].get(metric)
            if not (x and y and x.get(key) is not None and y.get(key) is not None):
                continue
            row = {"model": m, "metric": metric, "before": x[key], "after": y[key], "delta": y[key] - x[key]}
            if metric in RATES and x.get("n") and y.get("n"):
                row.update(_verdict(metric, x["k"], x["n"], y["k"], y["n"]))
                acc = pooled.setdefault(metric, [0, 0, 0, 0])
                for i, v in enumerate((x["k"], x["n"], y["k"], y["n"])):
                    acc[i] += v
            rows.append(row)
    if len(set(a["models"]) & set(b["models"])) > 1:
        for metric, (k1, n1, k2, n2) in pooled.items():
            rows.append({"model": "all models", "metric": metric, "before": 100 * k1 / n1, "after": 100 * k2 / n2,
                         "delta": 100 * (k2 / n2 - k1 / n1), **_verdict(metric, k1, n1, k2, n2)})
    return rows


def _verdict(metric: str, k1: int, n1: int, k2: int, n2: int) -> dict:
    _, lo, hi = diff_ci(k1, n1, k2, n2)
    up = HIGHER_IS_BETTER.get(metric, True)
    verdict = "tie"
    if lo > 0:
        verdict = "gain" if up else "loss"
    elif hi < 0:
        verdict = "loss" if up else "gain"
    return {"lo": lo, "hi": hi, "verdict": verdict}
