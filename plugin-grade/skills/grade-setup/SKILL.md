---
name: grade-setup
description: Set up a benchmark for a Codex plugin from plain words. Drafts .plugin-grade/bench.toml with the questions users ask, off-topic probes, rival plugins, test cases, checks and rubrics, then validates it. Use when the user wants to grade, test, benchmark, score or evaluate a Codex plugin or its skills, or asks how well Codex picks their plugin.
---

# Set up a plugin benchmark

The user talks; you write the files. They should never have to learn the bench format.

The CLI is `scripts/pgrade` in this plugin's root (two folders above this SKILL.md). Below, `PGRADE` means its absolute path. Read `references/bench-format.md` in the same root before writing a bench.

## Steps

1. Find the plugin. Use the folder the user names, else the current folder if it has `.codex-plugin/plugin.json` or `plugin.json`. Run `PGRADE inspect <plugin>` and read every SKILL.md it lists.
2. Draft, don't interrogate. From the plugin's own files, draft:
   - 12-20 on-topic questions phrased the way users type them (mix explicit and implicit; include the jobs a model would not guess from the plugin's name),
   - 4-6 near-miss off-topic probes,
   - a small project for discovery trials to start in (`[geo] workspace`), usually the same fixture as the first case, so "deploy this app" has an app,
   - 2-5 cases: a small fixture under `.plugin-grade/fixtures/<name>/`, a prompt, deterministic checks, and 1-3 rubric lines with "1", "3" and "5" anchors,
   - models: run `jq -r '.models[]|select(.visibility=="list")|.slug' ~/.codex/models_cache.json` and pick the user's usual model plus one small model (e.g. a "luna" model at `:low`); judges: the most capable listed model, not one under test when possible.
   Ask only what you cannot infer, in one short message: rivals they worry about, and anything a good result must or must never do.
3. Write `.plugin-grade/bench.toml` and the fixtures. Keep fixtures tiny and runnable offline. Checks must pass on a correct solution and fail on a wrong one: think through both before writing each check.
4. Run `PGRADE validate` and fix every error it prints. Run `PGRADE lint` and mention its findings; they cost nothing to fix.
5. Show the user a compact summary: questions (a few examples + count), off-topic probes, rivals, each case in one line with its checks and rubric lines, models and judges. Then `PGRADE estimate` and show trials, minutes and tokens.
6. Take edits in plain words ("drop the MySQL ones", "add a case about rollbacks") and apply them to the files, re-validating each time.
7. When they are happy, hand over to the grade-run skill.

Rival plugins: a folder path, or `name@marketplace` for a plugin already installed in their Codex (`ls ~/.codex/plugins/cache/<marketplace>/`). If none exist yet, offer to draft one or two plausible rivals as small local plugins under `.plugin-grade/rivals/`, clearly named as stand-ins.
