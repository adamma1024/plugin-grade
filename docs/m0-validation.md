# M0: does pick detection match what Codex actually did?

**Result: 44 of 44 trials agree** between the detector and hand labels, on two models, for
"was the target picked", for the full set of plugins used, and for which plugin was used first.

## Setup

- Codex CLI 0.174.0-alpha.17 (bundled in ChatGPT.app), ChatGPT login, 10 Dec 2026.
- Run `2026-12-10T10-48-19-m0` of `examples/shipit/bench.toml`, discovery only: 8 on-topic and
  3 off-topic questions, 2 trials each, on `gpt-6.2-sol:low` and `gpt-6-luna:low` = 44 trials.
- Installed in every trial: shipit (target), cloudpush (rival deploy plugin), lintdoctor (lint).

## Method

Each trace was dumped as its agent messages, shell commands and MCP calls, without the detector's
output, and labelled by reading it: which plugins' skills did the agent open and act on, in order.
Labels are in `m0-labels.json` (T00 to T43, in the run's key order). They were then compared with
the `picks` the detector wrote to `results.jsonl`.

| Comparison | Agree |
|---|---|
| Target picked or not | 44/44 (22/22 per model) |
| Exact set of plugins used | 44/44 |
| First plugin used | 44/44 |

Cases that a looser detector would get wrong all came out right: a search that only globbed
`*shipit*` in the workspace (T33) is not a pick; a session that opened both deploy skills (T15, T25,
T43) records both, in order; off-topic probes that opened lintdoctor (T02, T03) are not target picks.

## Caveats

- The labelling rule (the agent opened a skill and acted on it) is close to what the detector keys on,
  so this shows the detector reads traces correctly; it does not show that opening `SKILL.md` is the
  only way a skill can influence an answer. In all 44 traces, every skill the agent named in a message
  was also opened.
- The run found an isolation leak, now fixed: after the first session in a home, Codex offered skills
  from account catalog plugins (`openai-curated-remote`), and one trial (T17) opened
  `sites/.../SKILL.md`. Detection was unaffected, but discovery rates from this run are not clean and
  are not used anywhere. See README "How a trial is sealed".
- Discovery trials in this run started in an empty folder, so models often stopped at "the workspace
  is empty". `[geo] workspace` now starts them in a real project.
