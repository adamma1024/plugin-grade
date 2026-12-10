"""Rubric judging. Judges return one verdict per rubric line with evidence; code scores.

Judges are blind: they never see the model name or whether the plugin was on.
"""
from __future__ import annotations

import json
from pathlib import Path

from .bench import Case

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["criteria", "summary"],
    "properties": {
        "criteria": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "score", "evidence"],
                "properties": {
                    "id": {"type": "string"},
                    "score": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
                    "evidence": {"type": "string"},
                },
            },
        },
        "summary": {"type": "string"},
    },
}

MAX_DIFF = 60_000


def prompt(case: Case, final_message: str, diff: str, commands: list[dict], checks: list[dict]) -> str:
    rubric = []
    for c in case.rubric:
        anchors = "".join(f"\n    {k}: {v}" for k, v in sorted(c.anchors.items()))
        rubric.append(f"- id: {c.id} (weight {c.weight:g})\n  ask: {c.ask}{anchors}")
    cmd_lines = "\n".join(f"$ {c['command'][:300]}  -> exit {c.get('exit_code')}" for c in commands[-40:]) or "(none)"
    check_lines = "\n".join(f"- {'PASS' if c['passed'] else 'FAIL'} {c['check']}" for c in checks) or "(no checks)"
    if len(diff) > MAX_DIFF:
        diff = diff[:MAX_DIFF] + f"\n... diff cut at {MAX_DIFF} characters ..."
    return f"""You are grading one attempt by a coding agent. Grade only what is in front of you.

Score every rubric line from 1 to 5. Use the anchors when given (1 = the "1" anchor, 5 = the "5" anchor).
Quote or point to the exact evidence (a diff line, a command, a sentence of the reply) for each score.
If the evidence for a line is missing, score it 1 and say what is missing. Do not reward length or confidence.
Return one entry per rubric id, using the ids exactly as written.

TASK GIVEN TO THE AGENT
{case.prompt}

RUBRIC
{chr(10).join(rubric)}

AUTOMATED CHECKS (already run)
{check_lines}

COMMANDS THE AGENT RAN (last 40)
{cmd_lines}

FINAL REPLY OF THE AGENT
{final_message or '(empty)'}

CHANGES TO THE WORKSPACE (git diff)
{diff or '(no changes)'}
"""


def write_schema(path: Path) -> Path:
    path.write_text(json.dumps(SCHEMA))
    return path


def parse_verdict(text: str, case: Case) -> dict:
    """-> {"scores": {id: int}, "evidence": {id: str}, "summary": str} or raises ValueError."""
    data = json.loads(text)
    want = {c.id for c in case.rubric}
    scores, evidence = {}, {}
    for entry in data.get("criteria", []):
        cid = entry.get("id")
        if cid in want and isinstance(entry.get("score"), int) and 1 <= entry["score"] <= 5:
            scores[cid] = entry["score"]
            evidence[cid] = str(entry.get("evidence", ""))[:600]
    missing = want - scores.keys()
    if missing:
        raise ValueError(f"judge skipped rubric lines {sorted(missing)}")
    return {"scores": scores, "evidence": evidence, "summary": str(data.get("summary", ""))[:800]}


def rubric_score(case: Case, verdicts: list[dict]) -> float | None:
    """Mean judge score per line, weighted, scaled so 1 -> 0 and 5 -> 100."""
    if not case.rubric or not verdicts:
        return None
    total_w = sum(c.weight for c in case.rubric)
    acc = 0.0
    for c in case.rubric:
        vals = [v["scores"][c.id] for v in verdicts]
        acc += c.weight * ((sum(vals) / len(vals)) - 1) / 4
    return 100.0 * acc / total_w
