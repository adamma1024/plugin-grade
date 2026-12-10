---
name: grade-run
description: Run a plugin benchmark across models with plugin-grade and summarize the report card. Shows the estimate, asks for a go, then runs sealed Codex sessions for discoverability, recommendations and test cases with and without the plugin. Use when the user says run the benchmark, grade it, score my plugin, or run plugin-grade.
---

# Run the benchmark

The CLI is `scripts/pgrade` in this plugin's root (two folders above this SKILL.md); `PGRADE` below is its absolute path. Needs `.plugin-grade/bench.toml`; if there is none, use the grade-setup skill first.

## Permissions

`pgrade run` starts nested `codex exec` sessions: it needs network access and writes sealed homes under the system temp folder. Run it outside the sandbox (request escalated permissions) and tell the user why in one line. Each nested session is sealed: account connectors, cloud plugins, browser and computer use are disabled, and only the plugins under test are installed. Never remove those flags.

## Steps

1. Run `PGRADE doctor` once per session. If it reports a problem, show it and stop.
2. Turn the user's words into options: models (`--models a,b`), trials (`--trials N`), parts (`--only geo,rec,bench`), cases (`--cases id1,id2`), a label (`--tag name`).
3. Run `PGRADE run <options>` without `--yes`. It prints the estimate and exits with code 3. Show the user the trial count, minutes and tokens, and ask for a go. Do not add `--yes` until they agree.
4. Run `PGRADE run <options> --yes`. It prints one line per finished trial; a long run can take many minutes.
   - Exit 2 means the run stopped early because a trial touched an MCP server outside the plugins under test (an isolation breach). Tell the user exactly which server; do not rerun until the cause is understood.
   - Errors (timeouts, Codex errors) are left out of scores and listed at the end of the report.
5. Summarize from `report.md` in the run folder, conclusion first:
   - one sentence with the main finding (e.g. "Strong models gain about 25 points; the small model never opens the plugin"),
   - the report card table as printed,
   - what is circled (below pass line) and what is a tie (interval crosses zero: say "no measurable difference", not "worse"),
   - the path to `report.html`.
6. Offer the grade-advise skill for the circled metrics.

Never round a tie into a win, and never compare models on gaps inside the printed intervals.
