---
name: grade-advise
description: Turn a plugin-grade run into ranked, evidence-backed improvement advice with concrete diffs, and verify fixes by re-running only the affected cases. Use when the user asks why their plugin scored low, how to improve it, what to change, or for advice after a benchmark.
---

# Advice from evidence

The CLI is `scripts/pgrade` in this plugin's root (two folders above this SKILL.md); `PGRADE` below is its absolute path.

Advice comes from what happened in the traces, not from opinions about the plugin.

## Steps

1. `PGRADE evidence [run]` (default: latest run). It writes and prints `evidence.md`: the plugin as shipped, the report card, questions where the plugin was not picked, off-topic triggers, failed checks, low rubric lines with judge evidence, cases where the plugin made things worse, and errors.
2. Open the traces and diffs it cites for the biggest failures (paths are relative to the run folder). Read the plugin's SKILL.md files and manifest.
3. Group failures by cause, largest first (listing findings in evidence.md count as causes too):
   - not picked (description does not name the job users ask for, or a rival's description claims it),
   - picked but wrong skill,
   - tool misuse (missing or unclear MCP tool descriptions or arguments),
   - instruction ignored (rule buried late in a long SKILL.md, or contradicted),
   - context cost (large SKILL.md loaded whole; move reference material to files loaded on demand),
   - environment errors (left out of scores; fix the bench, not the plugin).
4. Write `advice.md` in the run folder. Per item: a title that says the change, the evidence (counts and trace paths), a unified diff against the plugin's files, the expected effect, and status `unverified`. At most 5 items.
5. Offer to verify the top items. For each: copy the plugin to `.plugin-grade/variants/fix-<n>/`, apply the diff there (never to the user's plugin), run only what it should affect, e.g. `PGRADE run --plugin .plugin-grade/variants/fix-1 --only bench --cases deploy-staging --tag fix-1` or `--only geo --split holdout`, then `PGRADE compare <base run> <fix run>`. Mark the item `verified` only if compare's verdict is `gain` (the 95% interval on the change excludes 0); a `tie` is `no measurable effect`, and say how many more trials or questions would settle it.
6. Run `PGRADE report <run>` so the advice appears in report.html, and summarize the items for the user. Apply a change to their real plugin only when they ask.
