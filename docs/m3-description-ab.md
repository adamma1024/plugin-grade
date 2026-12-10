# M3: a description fix that wins on questions it was not tuned on

**Result: rewriting Shipit's descriptions raised how often Codex opens it on held-out questions
from 72% to 97% (both models pooled; 95% interval on the change +7 to +42 points, a gain), with no
false triggers before or after.**

## What was changed

`examples/shipit/variants/desc-v1` is a copy of the Shipit fixture plugin with only three text fields
rewritten: the manifest `description`, `interface.shortDescription`, and the `deploy` skill's
`description`. The new skill description adds the words users used in the questions Shipit lost:
host, preview, redeploy, release, "a link others can open".

The candidate was written from the **train** questions of the full run (Shipit was opened on 53% of
on-topic questions; it lost "preview", "host this site", "share a link", "where can I put this site"
to the rival or to doing it by hand). The four **held-out** questions were not looked at.

## Runs

Codex CLI 0.174.0-alpha.17, 10 Dec 2026, rivals cloudpush and lintdoctor installed in every trial,
discovery trials start in `fixtures/demo-app`.

| Run | Split | Trials per question | gpt-6.2-sol:low | gpt-6-luna:low |
|---|---|---|---|---|
| `…10-55-57-full` (original) | all 16 | 2 | 53% | 53% |
| `…11-01-50-m3-v1-train` (variant) | train 12 | 2 | 100% | 88% |
| `…11-04-44-m3-base-holdout` (original) | holdout 4 | 4 | 69% | 75% |
| `…11-07-14-m3-v1-holdout` (variant) | holdout 4 | 4 | 100% | 94% |

`pgrade compare` on the two holdout runs (Newcombe 95% interval on each change):

| Model | Metric | Before | After | 95% interval | Verdict |
|---|---|---|---|---|---|
| gpt-6.2-sol:low | selection | 69 | 100 | +5 to +56 | gain |
| gpt-6-luna:low | selection | 75 | 94 | −8 to +44 | tie |
| all models | selection | 72 | 97 | +7 to +42 | gain |
| all models | picked before the rival | 74 | 97 | +5 to +42 | gain |
| all models | false triggers | 0 | 0 | −14 to +14 | tie |

The largest held-out change was "Give me a URL where my client can see this page": 2 of 8 before,
7 of 8 after.

## Caveats

- Shipit is a fixture plugin, and the rival is a fixture too; this shows the loop works end to end,
  not that these exact words help a real plugin.
- Four held-out questions is a small set. On the small model alone the change is a tie; a larger
  holdout or more trials would be needed to claim it per model.
- These numbers were re-scored with the stricter pick detector added after the code review (it only
  counts reads of `SKILL.md`); selection rates did not change, a few pick orders did.
