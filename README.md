# plugin-grade

A Codex plugin that grades other Codex plugins across models. You talk to it in Codex; it runs the
plugin under test in sealed `codex exec` sessions and reports:

1. **Discoverability (GEO)**: how often Codex picks the plugin for the questions you care about, with
   rival plugins installed, how often it fires on off-topic requests, how often models recommend it,
   and a static listing check.
2. **Performance**: your own test cases, scored by deterministic checks and a blind judge panel, run
   with and without the plugin. The headline is **lift**: score with the plugin minus without, same
   model and cases, with a paired 95% interval.
3. **Advice**: failures grouped by cause, concrete diffs, and description A/B tests that only count
   if they win on held-out questions.

Everything is driven by plain words through five skills. Files are written for you and stay editable.

## Install

Python 3.11+ and the Codex CLI (on PATH, or the copy inside ChatGPT.app, which is found automatically).

```bash
codex plugin marketplace add /path/to/codex-plugin-grader
```

```bash
codex plugin add plugin-grade@plugin-grade
```

## Use

In Codex, in the folder of the plugin you want to grade:

- "Grade this plugin. Rivals: cloudpush. Use gpt-6.2-sol and gpt-6-luna." → `grade-setup` drafts
  `.plugin-grade/bench.toml` (questions, off-topic probes, cases, checks, rubrics), validates it and
  shows the estimate.
- "Run it." → `grade-run` asks for a go, runs the matrix and summarises the report card.
- "Why doesn't Codex pick it on the small model?" → `grade-advise` / `grade-geo` read the evidence,
  propose fixes and verify them on held-out questions.
- "Compare with yesterday's run." → `grade-report`.

`pgrade run` starts nested Codex sessions, which cannot run inside Codex's own sandbox: when Codex
asks to run it with escalated permissions, that is why. Every nested session is sealed (below).

The same CLI works headless:

```bash
plugin-grade/scripts/pgrade --bench .plugin-grade/bench.toml run --yes
```

Commands: `doctor`, `inspect`, `lint`, `validate`, `estimate`, `run`, `report`, `evidence`,
`compare`, `runs`. `run` without `--yes` prints the estimate and exits 3.

## How a trial is sealed

Each arm (`geo` = target + rivals, `with` = target, `bare` = none) gets a template `HOME` and
`CODEX_HOME` with only those plugins installed from a private local marketplace. Every trial and every
judge call runs in its own copy of that template, so no session sees state left by another.

- Account connectors, cloud plugins, bundled skills, browser and computer use, image generation,
  memories and web search are disabled with feature flags; the run refuses to start if the build
  cannot disable `apps` or `remote_plugin`.
- Codex 0.174 still downloads account catalog plugins (`openai-curated-remote`: sites, pages,
  google-drive, ...) into the cache during the first exec, and later sessions in that home are
  offered their skills. The folder is created read-only before any exec, so the download fails.
- Any MCP call to a server outside the plugins under test stops the run (exit 2). Any read of a
  plugin outside the private marketplace marks that trial as an isolation leak and leaves it out.
- With a ChatGPT login, `auth.json` is copied into each home; a refreshed token is carried to later
  copies and written back to your `auth.json` only if that file did not change meanwhile. Copies are
  deleted. With `CODEX_API_KEY`, nothing is copied.

- `run` checks execute code the agent may have written (`npm test`, `pytest`). They get a throwaway
  `HOME`, a scrubbed environment and, on macOS, `sandbox-exec`: no network except localhost, writes
  only in the workspace, the throwaway `HOME` and temp folders, and no reads of `~/.codex`, `~/.ssh`,
  `~/.aws` and other credential folders. On Linux there is no such sandbox yet; checks still get the
  throwaway `HOME` and scrubbed environment. Sealed Codex sessions also get only the
  environment variables Codex needs, not the user's shell secrets.
- Known login tokens are redacted from traces, judge traces and diffs before they are written.
- Ctrl-C cancels queued trials, stops running sessions, refuses to start new ones, syncs the login
  back and keeps partial results (cancelled trials are listed as skipped).

## What counts

- A timeout or running out of context counts against the plugin (score 0, not passed); Codex or account errors and isolation
  problems are left out and listed. The report shows both.
- Judges see the attempt with the target's name masked (outside URLs), rival names masked only as
  `name:skill`, and commands that open plugin files left out, so they cannot tell the arms apart.
- `pgrade compare` puts a 95% interval (Newcombe) on every rate change and says gain, tie or loss.
  The improvement skills report a fix only on a gain on held-out questions. See `docs/m3-description-ab.md`.

## How a pick is detected

Codex lists skills by description and opens a skill's `SKILL.md` when it decides to use it. A
`command_execution` event that reads `.../plugins/cache/pgrade/<plugin>/<version>/skills/<skill>/SKILL.md`
(absolute, or relative after `cd` into the cache) counts as a pick of that plugin, as does an MCP call
to a server the plugin declares. Listing or searching a plugin folder, or naming a skill in a message,
does not. See `docs/m0-validation.md` for
the check of this detector against hand labels.

## Tests

```bash
cd plugin-grade && python3 -m unittest discover -s tests
```

The suite includes an offline end-to-end run against `tests/fake_codex.py`, which also simulates the
catalog-plugin leak.

## Layout

- `plugin-grade/`: the plugin (skills, `scripts/pgrade`, `scripts/plugin_grade/`, tests).
- `examples/shipit/`: a worked example bench for a mock deploy plugin.
- `fixtures/marketplace/`: sample plugins used by the example (shipit, cloudpush, lintdoctor).
- `index.html`: the design document.
