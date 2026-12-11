export type Area = 'geo' | 'rec' | 'bench'

export type CheckSpec =
  | { file_exists: string }
  | { grep: { file: string; re: string } }
  | { not_grep: { file: string; re: string } }
  | { run: string }
  | { output_contains: string }
  | { output_regex: string }

export type CheckKind = 'file_exists' | 'grep' | 'not_grep' | 'run' | 'output_contains' | 'output_regex'

export type RubricLine = { id: string; ask: string; weight?: number; '1'?: string; '2'?: string; '3'?: string; '4'?: string; '5'?: string }

export type Case = {
  /** client-only, never saved */
  _key?: string
  id: string
  prompt: string
  workspace?: string
  timeout_sec?: number
  network?: boolean
  checks?: CheckSpec[]
  rubric?: RubricLine[]
}

export type Geo = {
  questions: string[]
  off_topic?: string[]
  recommend?: string[]
  competitors?: string[]
  holdout?: number
  web_search?: boolean
  workspace?: string
}

export type Bench = {
  plugin: string
  models: string[]
  judges?: string[]
  trials?: number
  parallel?: number
  timeout_sec?: number
  geo?: Geo
  cases?: Case[]
  score?: { checks?: number; rubric?: number }
  pass?: Partial<Record<'selection' | 'false_trigger' | 'rec_share' | 'score' | 'lift' | 'pass_k', number>>
  providers?: Record<string, unknown>
  [k: string]: unknown
}

export type ModelInfo = { slug: string; name: string; efforts: string[] }

export type PluginEntry = {
  path: string
  name: string
  display_name: string
  version: string
  description: string
  skills: number
  has_bench: boolean
  runs: number
}

export type Finding = { id: string; field?: string; why: string; fix: string; severity?: string }
export type Listing = { score: number; checks: number; findings: Finding[] }

export type PluginInfo = {
  plugin: {
    name: string
    version: string
    display_name: string
    description: string
    path: string
    mcp_servers: string[]
    skills: { name: string; description: string; tokens: number }[]
  }
  listing: Listing
}

export type Rate = { pct: number; lo: number | null; hi: number | null; k: number; n: number }
export type Mean = { mean: number | null; half?: number | null; lo?: number | null; hi?: number | null; n?: number; verdict?: string; cases?: number }

export type ModelResult = {
  errors: number
  runs: number
  failed?: { with: number; without: number }
  selection?: Rate
  first_pick?: Rate
  false_trigger?: Rate
  rec_share?: Rate
  rec_position?: number
  score?: Mean
  score_without?: Mean
  lift?: Mean
  pass_k?: { pct: number; k: number; n: number }
  tokens?: number | null
  seconds?: number | null
  flags: string[]
}

export type Summary = {
  models: Record<string, ModelResult>
  cases: Record<string, Record<string, { score: number | null; checks: number | null; rubric: number | null; n: number }>>
  questions: Record<string, { kind: 'select' | 'offtopic'; split: string; by_model: Record<string, { k: number; n: number }> }>
  errors: { key: string; model: string; kind: string; item: string; error: string }[]
  judges: { lines?: number; mean_spread?: number; exact_agree_pct?: number }
  listing?: Listing
  meta: {
    run_id: string
    target: string
    target_version: string
    target_hash: string
    models: string[]
    judges: string[]
    jobs: number
    rivals: string[]
    started: string
    finished?: string
    stopped?: boolean
    options?: { only: Area[]; split: string; tag: string }
  }
}

export type RunEntry = {
  run: string
  target: string
  version: string
  hash: string
  models: string[]
  jobs: number
  started: string
  finished?: string
  stopped: boolean
  tag: string
  areas: Area[]
  errors: number
}

export type Report = { view: 'report'; run: string; summary: Summary; runs: RunEntry[]; advice: string | null }

export type Estimate = { runs: Record<string, number>; total_runs: number; minutes: number; tokens: number; basis: string }

export type RunStatus = {
  run_id: string
  run: string
  state: 'running' | 'done' | 'stopped' | 'error'
  done: number
  total: number
  error: string | null
  log: string[]
  cursor: number
  started: string
  finished: string | null
  stop_reason: string | null
  path: string
}

export type CompareRow = { model: string; metric: string; before: number; after: number; delta: number; lo?: number; hi?: number; verdict?: string }

export type Trial = {
  key: string
  kind: string
  model: string
  arm: string
  trial: number
  item: string
  text: string
  split?: string
  error: string | null
  failed?: string
  picked?: boolean
  picks?: string[]
  installed?: string[]
  mentions?: string[]
  score?: number
  check_rate?: number
  rubric_score?: number
  checks?: { check: string; kind: string; passed: boolean; detail: string }[]
  verdicts?: { judge?: string; scores: Record<string, number>; evidence?: Record<string, string>; summary?: string }[]
  final_message?: string
  commands?: { command: string; exit_code: number | null; output: string }[]
  seconds?: number
  tokens?: number
}
