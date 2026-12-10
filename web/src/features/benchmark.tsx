import { useId, useState } from 'react'
import { ChevronRightIcon, PlusIcon, Trash2Icon, XIcon } from 'lucide-react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Textarea } from '@/components/ui/textarea'
import { MeanCell, RateBar } from '@/components/metrics'
import { TrialSheet, type TrialFilter } from '@/components/trial-sheet'
import { newKey } from '@/lib/bench'
import type { Bench, Case, CheckKind, CheckSpec, Report, RubricLine } from '@/lib/types'
import { Empty, RunButton, RunNote, Section, type RunArea, type SetBench } from './shared'

const CHECKS: { kind: CheckKind; label: string; hint: string }[] = [
  { kind: 'file_exists', label: 'File exists', hint: 'path or glob in the workspace' },
  { kind: 'grep', label: 'File contains', hint: 'regex in matching files' },
  { kind: 'not_grep', label: 'File does not contain', hint: 'regex must not match' },
  { kind: 'output_contains', label: 'Answer contains', hint: 'text in the final answer' },
  { kind: 'output_regex', label: 'Answer matches', hint: 'regex on the final answer' },
  { kind: 'run', label: 'Command passes', hint: 'shell command, exit 0 passes (sandboxed)' },
]

const ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/

export function Benchmark({ path, bench, setBench, report, reportRun, reportLoading, onRun, running }: {
  path: string
  bench: Bench
  setBench: SetBench
  report: Report | null
  reportRun: string | null
  reportLoading: boolean
  onRun: RunArea
  running: boolean
}) {
  const cases = bench.cases ?? []
  const setCases = (fn: (c: Case[]) => Case[]) => setBench((b) => ({ ...b, cases: fn(b.cases ?? []) }))
  const [trial, setTrial] = useState<TrialFilter | null>(null)
  const needsJudge = cases.some((c) => (c.rubric ?? []).length) && !(bench.judges ?? []).length
  const s = report?.summary
  const models = s ? Object.keys(s.models).filter((m) => s.models[m].score || s.models[m].score_without) : []
  const ids = cases.map((c) => c.id)

  return (
    <div className="space-y-6">
      <Section
        title="Test cases"
        description="Each case is a task Codex does twice: with your plugin and without it. Checks are pass/fail tests on the result; rubric lines are scored 1–5 by judge models that can't see which run had the plugin."
        action={
          <div className="flex gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() => setCases((c) => [...c, { _key: newKey(), id: nextId(c), prompt: '', checks: [], rubric: [] }])}
            >
              <PlusIcon /> Add case
            </Button>
            <RunButton busy={running} disabled={!cases.length} onClick={() => onRun({ label: 'Benchmark: all cases', only: ['bench'] })}>
              Run all cases
            </RunButton>
          </div>
        }
      >
        {needsJudge && (
          <Alert className="mb-4">
            <AlertDescription>Rubric lines need at least one judge model. Pick one in Settings.</AlertDescription>
          </Alert>
        )}
        {cases.length === 0 ? (
          <Empty>No cases yet. Add one: a task your plugin should make Codex better at.</Empty>
        ) : (
          <div className="space-y-3">
            {cases.map((c, i) => (
              <CaseEditor
                key={c._key ?? i}
                c={c}
                duplicate={ids.indexOf(c.id) !== i}
                result={s?.cases[c.id]}
                models={models}
                running={running}
                onChange={(next) => setCases((cs) => cs.map((x, j) => (j === i ? next : x)))}
                onDelete={() => setCases((cs) => cs.filter((_, j) => j !== i))}
                onRun={() => onRun({ label: `Benchmark: ${c.id}`, only: ['bench'], cases: [c.id] })}
                onSessions={() => reportRun && setTrial({ title: `Case ${c.id}`, path, run: reportRun, item: c.id, kind: 'bench' })}
              />
            ))}
          </div>
        )}
      </Section>

      <Section title="Results" action={<RunNote run={reportRun} loading={reportLoading} />}>
        {!s || !models.length ? (
          <Empty>Run the cases to compare Codex with and without your plugin.</Empty>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Model</TableHead>
                <TableHead>Score with plugin</TableHead>
                <TableHead>Without</TableHead>
                <TableHead>Lift</TableHead>
                <TableHead>All checks pass, every try</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {models.map((m) => {
                const r = s.models[m]
                return (
                  <TableRow key={m}>
                    <TableCell className="font-medium">{m}</TableCell>
                    <TableCell><MeanCell m={r.score} flagged={r.flags.includes('score')} /></TableCell>
                    <TableCell><MeanCell m={r.score_without} /></TableCell>
                    <TableCell><MeanCell m={r.lift} signed flagged={r.flags.includes('lift')} /></TableCell>
                    <TableCell>
                      {r.pass_k ? <RateBar rate={{ ...r.pass_k, lo: null, hi: null }} flagged={r.flags.includes('pass_k')} /> : '–'}
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        )}
        {s && models.some((m) => s.models[m].failed && (s.models[m].failed!.with || s.models[m].failed!.without)) && (
          <p className="mt-3 text-xs text-muted-foreground">Timeouts and context overflows count as 0, since the plugin may cause them.</p>
        )}
      </Section>
      <TrialSheet filter={trial} onClose={() => setTrial(null)} />
    </div>
  )
}

function CaseEditor({ c, duplicate, result, models, running, onChange, onDelete, onRun, onSessions }: {
  c: Case
  duplicate: boolean
  result?: Record<string, { score: number | null; checks: number | null; rubric: number | null; n: number }>
  models: string[]
  running: boolean
  onChange: (c: Case) => void
  onDelete: () => void
  onRun: () => void
  onSessions: () => void
}) {
  const [open, setOpen] = useState(!c.prompt)
  const uid = useId()
  const checks = c.checks ?? []
  const rubric = c.rubric ?? []
  const idBad = !ID_RE.test(c.id) || duplicate
  const empty = !checks.length && !rubric.length
  return (
    <Card className="gap-0 py-0">
      <Collapsible open={open} onOpenChange={setOpen}>
        <div className="flex items-center gap-3 p-4">
          <CollapsibleTrigger asChild>
            <button className="flex min-w-0 flex-1 items-center gap-3 text-left">
              <ChevronRightIcon className={`size-4 shrink-0 transition-transform ${open ? 'rotate-90' : ''}`} />
              <span className="font-mono text-sm font-medium">{c.id || '(no id)'}</span>
              <span className="truncate text-sm text-muted-foreground">{c.prompt || 'No prompt yet'}</span>
            </button>
          </CollapsibleTrigger>
          <Badge variant="outline">{checks.length} checks</Badge>
          <Badge variant="outline">{rubric.length} rubric</Badge>
          {result && models[0] && <CaseScore result={result} model={models[0]} />}
          <RunButton variant="outline" busy={running} disabled={idBad || !c.prompt.trim() || empty} onClick={onRun}>
            Run
          </RunButton>
        </div>
        <CollapsibleContent className="space-y-6 border-t p-4">
          <div className="grid gap-4 sm:grid-cols-[1fr_2fr]">
            <div className="space-y-1.5">
              <Label htmlFor={`${uid}-id`}>Case id</Label>
              <Input id={`${uid}-id`} value={c.id} aria-invalid={idBad} className="font-mono text-xs" onChange={(e) => onChange({ ...c, id: e.target.value })} />
              {idBad && <p className="text-xs text-destructive">{duplicate ? 'Used by another case.' : 'Letters, digits, . _ - only.'}</p>}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor={`${uid}-ws`}>Workspace (optional)</Label>
              <Input
                id={`${uid}-ws`}
                value={c.workspace ?? ''}
                placeholder="fixtures/demo-app — copied fresh for every try"
                className="font-mono text-xs"
                onChange={(e) => onChange({ ...c, workspace: e.target.value || undefined })}
              />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor={`${uid}-prompt`}>What the user asks Codex</Label>
            <Textarea id={`${uid}-prompt`} rows={3} value={c.prompt} placeholder="Deploy this app to staging and give me the link." onChange={(e) => onChange({ ...c, prompt: e.target.value })} />
          </div>
          <div className="flex flex-wrap items-end gap-6">
            <div className="space-y-1.5">
              <Label htmlFor={`${uid}-timeout`}>Time limit (seconds)</Label>
              <Input
                id={`${uid}-timeout`}
                type="number"
                min={30}
                max={7200}
                className="w-32"
                value={c.timeout_sec ?? ''}
                placeholder="bench default"
                onChange={(e) => onChange({ ...c, timeout_sec: e.target.value ? Number(e.target.value) : undefined })}
              />
            </div>
            <div className="flex items-center gap-3 pb-2">
              <Switch id={`${uid}-net`} checked={!!c.network} onCheckedChange={(v) => onChange({ ...c, network: v || undefined })} />
              <Label htmlFor={`${uid}-net`}>Codex may use the network</Label>
            </div>
          </div>

          <ChecksEditor checks={checks} onChange={(next) => onChange({ ...c, checks: next })} />
          <RubricEditor rubric={rubric} onChange={(next) => onChange({ ...c, rubric: next })} />
          {empty && <p className="text-sm text-destructive">Add at least one check or rubric line, or nothing can be scored.</p>}

          {result && (
            <div>
              <div className="mb-2 flex items-center justify-between">
                <h4 className="text-sm font-medium">Last results</h4>
                <Button variant="ghost" size="sm" onClick={onSessions}>See sessions</Button>
              </div>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Model</TableHead>
                    <TableHead>Run</TableHead>
                    <TableHead>Score</TableHead>
                    <TableHead>Checks passed</TableHead>
                    <TableHead>Rubric (1–5)</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {Object.entries(result).sort().map(([key, v]) => {
                    const [m, arm] = key.split('|')
                    return (
                      <TableRow key={key}>
                        <TableCell>{m}</TableCell>
                        <TableCell>{arm === 'with' ? 'with plugin' : 'without'}</TableCell>
                        <TableCell className="tabular-nums">{v.score == null ? '–' : Math.round(v.score)}</TableCell>
                        <TableCell className="tabular-nums">{v.checks == null ? '–' : `${Math.round(v.checks)}%`}</TableCell>
                        <TableCell className="tabular-nums">{v.rubric == null ? '–' : v.rubric.toFixed(1)}</TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table>
            </div>
          )}
          <div className="flex justify-end">
            <Button variant="ghost" size="sm" className="text-destructive" onClick={onDelete}>
              <Trash2Icon /> Delete case
            </Button>
          </div>
        </CollapsibleContent>
      </Collapsible>
    </Card>
  )
}

function CaseScore({ result, model }: { result: Record<string, { score: number | null }>; model: string }) {
  const w = result[`${model}|with`]?.score
  const wo = result[`${model}|without`]?.score
  if (w == null) return null
  return (
    <span className="text-xs tabular-nums text-muted-foreground">
      {Math.round(w)}
      {wo != null && ` vs ${Math.round(wo)}`}
    </span>
  )
}

function kindOf(c: CheckSpec): CheckKind {
  return Object.keys(c)[0] as CheckKind
}

function blank(kind: CheckKind): CheckSpec {
  return kind === 'grep' || kind === 'not_grep' ? ({ [kind]: { file: '', re: '' } } as CheckSpec) : ({ [kind]: '' } as CheckSpec)
}

function ChecksEditor({ checks, onChange }: { checks: CheckSpec[]; onChange: (c: CheckSpec[]) => void }) {
  const set = (i: number, c: CheckSpec) => onChange(checks.map((x, j) => (j === i ? c : x)))
  return (
    <div className="space-y-2">
      <div>
        <h4 className="text-sm font-medium">Checks</h4>
        <p className="text-xs text-muted-foreground">Pass/fail tests on the workspace and the final answer after each try.</p>
      </div>
      {checks.map((c, i) => {
        const kind = kindOf(c)
        const v = (c as Record<string, unknown>)[kind]
        const meta = CHECKS.find((x) => x.kind === kind)
        return (
          <div key={i} className="flex items-start gap-2">
            <Select value={kind} onValueChange={(k) => set(i, blank(k as CheckKind))}>
              <SelectTrigger className="w-48 shrink-0">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {CHECKS.map((x) => (
                  <SelectItem key={x.kind} value={x.kind}>{x.label}</SelectItem>
                ))}
              </SelectContent>
            </Select>
            {kind === 'grep' || kind === 'not_grep' ? (
              <>
                <Input
                  className="w-48 font-mono text-xs"
                  placeholder="file or glob"
                  value={(v as { file: string }).file}
                  onChange={(e) => set(i, { [kind]: { ...(v as { file: string; re: string }), file: e.target.value } } as CheckSpec)}
                />
                <Input
                  className="font-mono text-xs"
                  placeholder="regex"
                  value={(v as { re: string }).re}
                  onChange={(e) => set(i, { [kind]: { ...(v as { file: string; re: string }), re: e.target.value } } as CheckSpec)}
                />
              </>
            ) : (
              <Input
                className="font-mono text-xs"
                placeholder={meta?.hint}
                value={v as string}
                onChange={(e) => set(i, { [kind]: e.target.value } as CheckSpec)}
              />
            )}
            <Button variant="ghost" size="icon" aria-label="Remove check" onClick={() => onChange(checks.filter((_, j) => j !== i))}>
              <XIcon />
            </Button>
          </div>
        )
      })}
      <Button size="sm" variant="outline" onClick={() => onChange([...checks, blank('file_exists')])}>
        <PlusIcon /> Add check
      </Button>
    </div>
  )
}

function RubricEditor({ rubric, onChange }: { rubric: RubricLine[]; onChange: (r: RubricLine[]) => void }) {
  const set = (i: number, patch: Partial<RubricLine>) => onChange(rubric.map((x, j) => (j === i ? { ...x, ...patch } : x)))
  return (
    <div className="space-y-2">
      <div>
        <h4 className="text-sm font-medium">Rubric</h4>
        <p className="text-xs text-muted-foreground">What a good result does. Judges score each line 1–5 and cite evidence; describe what 1, 3 and 5 look like.</p>
      </div>
      {rubric.map((r, i) => (
        <div key={i} className="space-y-3 rounded-lg border p-3">
          <div className="flex items-start gap-2">
            <Input className="w-40 font-mono text-xs" placeholder="short-id" value={r.id} onChange={(e) => set(i, { id: e.target.value })} />
            <Input placeholder="What a good answer does" value={r.ask} onChange={(e) => set(i, { ask: e.target.value })} />
            <Input
              type="number"
              min={0.1}
              step={0.5}
              className="w-24"
              title="Weight"
              value={r.weight ?? 1}
              onChange={(e) => set(i, { weight: Number(e.target.value) || 1 })}
            />
            <Button variant="ghost" size="icon" aria-label="Remove rubric line" onClick={() => onChange(rubric.filter((_, j) => j !== i))}>
              <XIcon />
            </Button>
          </div>
          <div className="grid gap-2 sm:grid-cols-3">
            {(['1', '3', '5'] as const).map((k) => (
              <div key={k} className="space-y-1">
                <Label className="text-xs text-muted-foreground">Score {k} looks like</Label>
                <Textarea rows={2} className="text-xs" value={r[k] ?? ''} onChange={(e) => set(i, { [k]: e.target.value || undefined })} />
              </div>
            ))}
          </div>
        </div>
      ))}
      <Button size="sm" variant="outline" onClick={() => onChange([...rubric, { id: `line-${rubric.length + 1}`, ask: '' }])}>
        <PlusIcon /> Add rubric line
      </Button>
    </div>
  )
}

function nextId(cs: Case[]) {
  let n = cs.length + 1
  while (cs.some((c) => c.id === `case-${n}`)) n++
  return `case-${n}`
}
