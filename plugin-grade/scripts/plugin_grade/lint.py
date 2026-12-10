"""Listing checks: what Codex and the plugin directory read before any task runs.

No model calls. Each finding names the field, says why it matters and how to fix it.
The score is the share of checks that pass, so it is comparable across plugins.
"""
from __future__ import annotations

import json
import re

from .plugin import Plugin

TRIGGER = re.compile(r"\b(use (it |this )?(when|for|to)|when the user|whenever)\b", re.I)
MAX_DESC = 1024      # Agent Skills limit for a skill description
MAX_LINES = 500      # Agent Skills guidance: keep SKILL.md under 500 lines, move reference to files
OVERLAP = 0.6        # word-set Jaccard above this means two skills compete for the same prompts


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2}


def check(p: Plugin) -> dict:
    data = json.loads(p.manifest_path.read_text()) if p.manifest_path else {}
    iface = data.get("interface") or (data.get("extensions", {}).get("com.openai", {}) or {}).get("interface") or {}
    findings: list[dict] = []
    total = 0

    def need(ok: bool, fid: str, field: str, why: str, fix: str):
        nonlocal total
        total += 1
        if not ok:
            findings.append({"id": fid, "field": field, "why": why, "fix": fix})

    need(bool(str(data.get("description", "")).strip()), "description", "description",
         "Shown in plugin lists and read when the plugin is suggested.", "Add one sentence naming the jobs it does.")
    need(bool(str(iface.get("displayName", "")).strip()), "display_name", "interface.displayName",
         "Users and models refer to the plugin by this name.", "Set interface.displayName.")
    need(bool(str(iface.get("shortDescription", "")).strip()), "short_description", "interface.shortDescription",
         "The one line shown in the plugin directory.", "Set interface.shortDescription to the main job in under 8 words.")
    need(bool(iface.get("category")), "category", "interface.category",
         "The directory groups and filters by category.", "Set interface.category, e.g. \"Developer Tools\".")
    need(bool(data.get("keywords")), "keywords", "keywords",
         "Directory search matches keywords.", "List 5-12 words users type for this job.")
    need(bool(iface.get("defaultPrompt")), "default_prompt", "interface.defaultPrompt",
         "Starter prompts show users what to ask, in words that match the skills.", "Add 2-3 example prompts.")
    need(bool(p.skills or p.mcp_servers), "no_entry", "skills / mcp",
         "Without skills or MCP servers Codex has nothing to pick.", "Add a skill under skills/<name>/SKILL.md.")

    for s in p.skills:
        where = f"skills/{s.path.parent.name}/SKILL.md"
        desc = s.description.strip()
        need(bool(desc), "skill_description", where,
             "Codex decides to use a skill from its description alone.", "Add description: to the front matter.")
        if not desc:
            continue
        need(len(desc) <= MAX_DESC, "skill_description_long", where,
             f"Descriptions over {MAX_DESC} characters are cut.", "Shorten to the jobs and the trigger phrase.")
        need(bool(TRIGGER.search(desc)), "skill_trigger", where,
             "Without a 'Use when ...' clause, models under-pick the skill on implicit requests.",
             "End the description with 'Use when the user asks to ...' and the words users type.")
        lines = s.path.read_text(errors="replace").count("\n") + 1
        need(lines <= MAX_LINES, "skill_long", where,
             f"{lines} lines are loaded whole on every use, which costs tokens and buries rules.",
             "Move reference material into files the skill opens on demand.")

    descs = [(s.name, _words(s.description)) for s in p.skills if s.description.strip()]
    if len(descs) > 1:
        clash = []
        for i in range(len(descs)):
            for j in range(i + 1, len(descs)):
                a, b = descs[i][1], descs[j][1]
                if a and b and len(a & b) / len(a | b) > OVERLAP:
                    clash.append(f"{descs[i][0]} / {descs[j][0]}")
        need(not clash, "skill_overlap", "skills",
             f"Skills with near-identical descriptions compete for the same prompts: {', '.join(clash)}.",
             "Say in each description what it does that the other does not.")

    score = 100.0 * (total - len(findings)) / total if total else 100.0
    return {"score": round(score), "checks": total, "findings": findings}
