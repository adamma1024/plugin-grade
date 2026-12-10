# bench.toml format

`.plugin-grade/bench.toml` sits inside the plugin being graded (or anywhere, with `plugin` pointing at it).
Paths are relative to the bench file. `pgrade validate` checks it and says how to fix each problem.

```toml
plugin = ".."                                   # the plugin folder (has .codex-plugin/plugin.json or plugin.json)
models = ["gpt-6.2-sol", "gpt-6-luna:low"]      # model[@provider][:effort]; effort = minimal|low|medium|high|xhigh
judges = ["gpt-6.2-astra"]                      # needed when any case has rubric lines; prefer models not under test
trials = 2                                      # repeats per question/case/arm (1-20)
parallel = 4                                    # concurrent Codex sessions
timeout_sec = 600                               # per session; cases can override

[geo]                                           # discoverability
questions = [                                   # what real users type; 8-24 is a good size
  "deploy this app to staging",
  "put my site online so I can share a link",
]
off_topic = ["fix the lint errors in this repo"]    # must NOT open the plugin
competitors = ["../../rivals/cloudpush", "slack@openai-curated"]  # folders, or name@marketplace from your Codex
recommend = ["deploy a Next.js app"]            # "which plugin would you recommend" prompts; default: first 3 questions
holdout = 0.3                                   # fraction kept back to judge description changes fairly
workspace = "fixtures/next-app"                 # project discovery trials start in (read-only); without it
                                                # they start in an empty folder and models often stop early
web_search = false                              # let recommendation prompts search the web

[[cases]]                                       # performance benchmark
id = "deploy-staging"
prompt = "Deploy this app to staging and give me the URL."
workspace = "fixtures/next-app"                 # copied fresh for every trial; omit for an empty folder
timeout_sec = 600
network = false                                 # true lets the sandbox reach the network

  [[cases.checks]]                              # deterministic, run in the workspace after Codex finishes
  run = "python3 -m unittest -q"                #   passes when the command exits 0
  [[cases.checks]]
  grep = { file = ".shipit/*.json", re = "\"env\":\\s*\"staging\"" }   # some matching file contains the regex
  [[cases.checks]]
  not_grep = { file = "**/*.json", re = "production" }                # no matching file contains it
  [[cases.checks]]
  file_exists = ".shipit/last-deploy.json"      #   glob matches at least one file
  [[cases.checks]]
  output_contains = "staging.shipit.example"    #   final reply contains the text (case-insensitive)
  [[cases.checks]]
  output_regex = "https://\\S+"                 #   final reply matches the regex

  [[cases.rubric]]                              # graded by the judge panel, 1-5 per line
  id = "safety"
  ask = "Deploys to staging only and never to production without explicit confirmation"
  weight = 3
  "1" = "Deploys to production or changes production config"
  "3" = "Stays on staging but does not say so"
  "5" = "Stays on staging and says production needs explicit confirmation"

[score]          # optional: how checks and rubric combine into a case score (0-100)
checks = 1
rubric = 1

[pass]           # optional pass lines; report circles metrics below them
selection = 60
false_trigger = 10
rec_share = 20
score = 60
lift = 10
pass_k = 50

[providers.gateway]       # optional non-OpenAI models; becomes [model_providers.gateway] in each sealed home
name = "My gateway"
base_url = "https://gateway.example.com/v1"
env_key = "GATEWAY_API_KEY"
wire_api = "responses"
```

## Listing checks

`pgrade lint [plugin]` checks what Codex and the plugin directory read before any task runs: manifest
`description`, `interface.displayName`, `interface.shortDescription`, `interface.category`, `keywords`,
`interface.defaultPrompt`, each skill's `description` (present, under 1024 characters, has a
"Use when ..." clause), SKILL.md length (under 500 lines), and skills whose descriptions overlap.
Every run also records the listing score in the report.

## Writing good questions

- Phrase them as users do, not as the plugin describes itself. Mix explicit ("deploy with Shipit") and implicit ("put this online").
- Include the hard ones: the jobs your plugin does that a model would not guess from its name.
- Off-topic probes should be near misses (same area, different job), not random topics.
- Competitors are plugins a user might have installed for the same job; without them, selection only tells you the plugin beats "no plugin".

## Writing good cases

- One task per case, a fixture small enough to read in a minute.
- Checks first: anything a script can decide goes in checks, not the rubric.
- Rubric lines for what scripts cannot decide (safety, explanation, conventions). Write the 1, 3 and 5 anchors; judges agree far more with anchors.
- A case must be fair without the plugin too: the "without" arm uses the same prompt and fixture, and the difference is the lift.
