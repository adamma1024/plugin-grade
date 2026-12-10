---
name: grade-geo
description: Measure and improve how often Codex picks a plugin for the questions users ask (plugin GEO, discoverability, selection rate, recommendation share). Runs only the discoverability part and A/B tests rewritten plugin and skill descriptions on held-out questions. Use when the user asks whether Codex chooses, triggers, finds or recommends their plugin, or wants a better description.
---

# Discoverability and description A/B

The CLI is `scripts/pgrade` in this plugin's root (two folders above this SKILL.md); `PGRADE` below is its absolute path. Same permission rule as grade-run: nested Codex sessions need escalated permissions.

What is measured (per model):
- selection: share of on-topic questions where Codex opened the plugin (read its SKILL.md or called its MCP tools),
- false triggers: share of off-topic probes where it did,
- picked first: with rivals installed, share of picks where this plugin came first,
- recommendation share: share of "which plugin would you recommend" answers that name it.

Codex's own plugin directory ranking is not observable from here; say so if the user asks about it.

## Baseline

0. `PGRADE lint` first: missing keywords, short description or a "Use when ..." clause are free fixes.

1. Check `[geo]` in `.plugin-grade/bench.toml` has `holdout = 0.3` (add it if missing, so later changes are judged on unseen questions).
2. `PGRADE run --only geo,rec --tag geo-base` (estimate first, `--yes` after the user agrees). Summarize per model.

## Description A/B (when selection or false triggers are circled)

1. Run `PGRADE evidence` and read the "Not picked" and "Opened on off-topic" sections: which phrasings miss, and what the model did instead.
2. Write 3-5 variants. Each is a full copy of the plugin under `.plugin-grade/variants/<name>/` with only the plugin `description`, `interface.shortDescription` and the skill `description` lines changed. Name the jobs users type; keep each description under about 60 words; never add claims the plugin cannot back.
3. Score each on training questions only: `PGRADE run --only geo --split train --plugin .plugin-grade/variants/<name> --tag ab-<name>`.
4. Take the best one (and the original) to held-out questions: `PGRADE run --only geo --split holdout --plugin <variant> --tag holdout-<name>` and `PGRADE run --only geo --split holdout --tag holdout-orig`. Then `PGRADE compare holdout-orig-run holdout-variant-run` (run folder names are printed by each run and listed by `PGRADE runs`).
5. Report the winner only if compare says `gain` on held-out questions (the `all models` row pools models; a per-model `tie` means too few trials for that model, say so). Use 4 trials on holdout: few held-out questions need more trials each. Show the exact diff of the description lines. Change the user's plugin only when they say so.
