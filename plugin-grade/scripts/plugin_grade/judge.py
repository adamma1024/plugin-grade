"""Rubric judging. Judges return one verdict per rubric line with evidence; code scores.

Judges are blind: they never see the model name or whether the plugin was on.
"""
from __future__ import annotations

import json
from dataclasses import replace
import re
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


CACHE_PATH = re.compile(r"\S*/plugins/cache/\S*")


URL = re.compile(r"https?://[^\s)\]>\"']+")


def blind(text: str, hide, soft=()) -> str:
    """Remove what would tell the judge which arm it is grading.

    hide: the target's name and aliases, masked as whole words (outside URLs, which the judge may need
    to check). soft: rival names, often common words (github, sites), masked only as `name:skill` or
    `name@market`. Plugin cache paths are masked too.
    """
    text = CACHE_PATH.sub("<path>", text)
    urls: list[str] = []

    def keep(m):
        urls.append(m.group(0))
        return f"\x00{len(urls) - 1}\x00"

    text = URL.sub(keep, text)
    for name in sorted({h for h in [*hide, *soft] if h}, key=len, reverse=True):
        text = re.sub(r"(?i)(?<![A-Za-z0-9])" + re.escape(name) + r"[:@][A-Za-z0-9._-]+", "<tool>", text)
    for name in sorted({h for h in hide if h}, key=len, reverse=True):
        text = re.sub(r"(?i)(?<![A-Za-z0-9])" + re.escape(name) + r"(?![A-Za-z0-9])", "<tool>", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: urls[int(m.group(1))], text)


def prompt(case: Case, final_message: str, diff: str, commands: list[dict], checks: list[dict], hide=(), soft=()) -> str:
    """hide: plugin names and aliases to mask, so the judge cannot tell with-plugin from without."""
    # Mask the same words everywhere, so the rubric still lines up with the reply and the diff.
    # Commands that only open plugin files exist only in the with-plugin arm, so they are left out.
    final_message = blind(final_message, hide, soft)
    diff = blind(diff, hide, soft)
    commands = [{**c, "command": blind(c.get("command", ""), hide, soft)} for c in commands
                if "/plugins/cache/" not in c.get("command", "") and "SKILL.md" not in c.get("command", "")]
    checks = [{**c, "check": blind(c.get("check", ""), hide, soft)} for c in checks]
    case = replace(case, prompt=blind(case.prompt, hide, soft),
                   rubric=[replace(c, ask=blind(c.ask, hide, soft), anchors={k: blind(v, hide, soft) for k, v in c.anchors.items()})
                           for c in case.rubric])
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
    if not isinstance(data, dict) or not isinstance(data.get("criteria", []), list):
        raise ValueError("judge reply is not an object with a criteria list")
    want = {c.id for c in case.rubric}
    scores, evidence = {}, {}
    for entry in data.get("criteria", []):
        if not isinstance(entry, dict):
            raise ValueError(f"judge criteria entry is not an object: {entry!r}"[:200])
        cid = entry.get("id")
        sc = entry.get("score")
        if cid in want and isinstance(sc, int) and not isinstance(sc, bool) and 1 <= sc <= 5:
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
