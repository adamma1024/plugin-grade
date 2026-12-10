---
name: grade-report
description: Show, explain or compare plugin-grade results - list runs, print a report card, compare two runs (before and after a change), explain what each metric means, or open the plugin-grade web app (dashboard) to edit the bench and run areas from a page. Use when the user asks for the report, the scores, how two versions compare, what a number means, or for the dashboard, web app or a page to work in.
---

# Reports and comparisons

The CLI is `scripts/pgrade` in this plugin's root (two folders above this SKILL.md); `PGRADE` below is its absolute path. These commands only read local files, so they need no escalated permissions.

- `PGRADE runs`: finished runs with plugin hash, trial count and models.
- `PGRADE report [run]`: prints report.md and rewrites report.html (default: latest).
- `PGRADE compare <before> [after]`: metric changes per model (and pooled), with a 95% interval on each rate change and a gain / tie / loss verdict.

Metric meanings, for explaining:
- Selection: on-topic questions where Codex opened the plugin (read its SKILL.md or called its MCP tools). Wilson 95% range.
- False triggers: off-topic probes where it opened the plugin. Lower is better.
- Picked first: with rivals installed, share of picks where this plugin was opened first.
- Rec. share: answers to "which plugin would you recommend" that name it. Measures what the model knows, not Codex's directory ranking.
- Score with/without: case score 0-100 (checks passed and judged rubric, weighted by `[score]`), mean over trials with a 95% range.
- Lift: score with the plugin minus without, same model and cases. "tie" when the range crosses zero.
- pass^k: share of cases where every trial passed every check (reliability, not best-of).
- Failed: trials that timed out. They count (score 0, not passed), because a plugin can make the agent loop.
- Listing: share of static listing checks that pass (manifest fields, skill descriptions, overlap). No model calls.
- Errors: timeouts, Codex errors and isolation leaks (a trial read a plugin not under test), left out of all scores.

When comparing runs, check the plugin hash in each run's header first: the same hash means only the models or bench changed.

## Web app

When the user wants a page instead of the chat ("open the dashboard", "I'd rather edit it in a page"):
run `PGRADE serve --root <folder that holds the plugin> --open` in the background. It serves the page
and the grading tools on 127.0.0.1:8765 and prints a link; give the user that link. They press Connect with
Codex and Allow on the consent page (it signs in with their Codex login; no token to copy). The page edits `.plugin-grade/bench.toml` (questions, off-topic probes, rivals, cases, checks,
rubric lines), runs one area or case after showing the estimate, and shows each Codex session. The
server starts nested Codex sessions, so it needs the same escalated permissions as `PGRADE run`.
Saving from the page drops comments in bench.toml.

