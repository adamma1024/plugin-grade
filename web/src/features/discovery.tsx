import { useState } from 'react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { ListEditor } from '@/components/list-editor'
import { KN, RateBar } from '@/components/metrics'
import { TrialSheet, type TrialFilter } from '@/components/trial-sheet'
import type { Bench, Geo, Report } from '@/lib/types'
import { Empty, RunButton, RunNote, Section, type RunArea, type SetBench } from './shared'

export function Discovery({ path, bench, setBench, report, reportRun, reportLoading, onRun, running }: {
  path: string
  bench: Bench
  setBench: SetBench
  report: Report | null
  reportRun: string | null
  reportLoading: boolean
  onRun: RunArea
  running: boolean
}) {
  const geo: Geo = bench.geo ?? { questions: [] }
  const setGeo = (patch: Partial<Geo>) => setBench((b) => ({ ...b, geo: { ...(b.geo ?? { questions: [] }), ...patch } }))
  const [trial, setTrial] = useState<TrialFilter | null>(null)
  const questions = geo.questions.filter((q) => q.trim())
  const s = report?.summary
  const models = s ? Object.keys(s.models).filter((m) => s.models[m].selection || s.models[m].false_trigger) : []
  const qrows = s ? Object.entries(s.questions) : []

  return (
    <div className="space-y-6">
      <Section
        title="Questions your users ask"
        description="Codex gets each question in a project with your plugin and its rivals installed. The score is how often it opens your plugin."
        action={
          <RunButton
            busy={running}
            disabled={!questions.length}
            onClick={() => onRun({ label: 'Discovery: does Codex pick the plugin?', only: ['geo'] })}
          >
            Run discovery
          </RunButton>
        }
      >
        <ListEditor items={geo.questions} onChange={(questions) => setGeo({ questions })} placeholder="e.g. Deploy this app to staging" addLabel="Add question" />
      </Section>

      <div className="grid gap-6 lg:grid-cols-2">
        <Section title="Off-topic requests" description="Requests your plugin should NOT answer. Opening it here is a false trigger.">
          <ListEditor items={geo.off_topic ?? []} onChange={(off_topic) => setGeo({ off_topic })} placeholder="e.g. Fix the lint errors" />
        </Section>
        <Section title="Rival plugins" description="Folders of plugins installed next to yours, so Codex has to choose.">
          <ListEditor items={geo.competitors ?? []} onChange={(competitors) => setGeo({ competitors })} placeholder="../rival-plugin" mono addLabel="Add folder" />
        </Section>
      </div>

      <Section title="Discovery setup">
        <div className="grid gap-4 sm:grid-cols-3">
          <div className="space-y-1.5">
            <Label htmlFor="ws">Project the questions start in</Label>
            <Input id="ws" className="font-mono text-xs" placeholder="fixtures/demo-app" value={geo.workspace ?? ''} onChange={(e) => setGeo({ workspace: e.target.value || undefined })} />
            <p className="text-xs text-muted-foreground">Relative to .plugin-grade/. Read-only during the run.</p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="holdout">Held-out share</Label>
            <Input
              id="holdout"
              type="number"
              min={0}
              max={0.9}
              step={0.05}
              value={geo.holdout ?? 0}
              onChange={(e) => setGeo({ holdout: clamp(Number(e.target.value), 0, 0.9) })}
            />
            <p className="text-xs text-muted-foreground">Questions kept aside to check that description edits generalize.</p>
          </div>
          <div className="flex items-start gap-3 pt-6">
            <Switch id="web" checked={!!geo.web_search} onCheckedChange={(v) => setGeo({ web_search: v || undefined })} />
            <Label htmlFor="web" className="leading-snug">
              Allow web search
              <span className="block text-xs font-normal text-muted-foreground">Off keeps runs comparable.</span>
            </Label>
          </div>
        </div>
      </Section>

      <Section title="Results" action={<RunNote run={reportRun} loading={reportLoading} />}>
        {!s || !models.length ? (
          <Empty>Run discovery to see how often each model opens your plugin.</Empty>
        ) : (
          <div className="space-y-6">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Model</TableHead>
                  <TableHead>Opens it (on-topic)</TableHead>
                  <TableHead>Picked first among rivals</TableHead>
                  <TableHead>False triggers</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {models.map((m) => {
                  const r = s.models[m]
                  return (
                    <TableRow key={m}>
                      <TableCell className="font-medium">{m}</TableCell>
                      <TableCell><RateBar rate={r.selection} flagged={r.flags.includes('selection')} /></TableCell>
                      <TableCell><RateBar rate={r.first_pick} /></TableCell>
                      <TableCell><RateBar rate={r.false_trigger} flagged={r.flags.includes('false_trigger')} invert /></TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
            {s.errors.some((e) => e.kind === 'select' || e.kind === 'offtopic') && (
              <Alert>
                <AlertDescription>
                  {s.errors.filter((e) => e.kind === 'select' || e.kind === 'offtopic').length} sessions were left out (errors or isolation leaks). See them in Runs.
                </AlertDescription>
              </Alert>
            )}
            <div>
              <h4 className="mb-2 text-sm font-medium">By question</h4>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Question</TableHead>
                    {models.map((m) => <TableHead key={m}>{m}</TableHead>)}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {qrows.map(([text, q]) => (
                    <TableRow
                      key={text}
                      className="cursor-pointer"
                      onClick={() => reportRun && setTrial({ title: text, path, run: reportRun, text })}
                    >
                      <TableCell className="max-w-md">
                        <div className="flex items-center gap-2">
                          <span className="truncate">{text}</span>
                          {q.kind === 'offtopic' && <Badge variant="outline">off-topic</Badge>}
                          {q.split === 'holdout' && <Badge variant="secondary">held out</Badge>}
                        </div>
                      </TableCell>
                      {models.map((m) => (
                        <TableCell key={m}>{q.by_model[m] ? <KN {...q.by_model[m]} /> : '–'}</TableCell>
                      ))}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <p className="mt-2 text-xs text-muted-foreground">Click a question to see each Codex session.</p>
            </div>
          </div>
        )}
      </Section>
      <TrialSheet filter={trial} onClose={() => setTrial(null)} />
    </div>
  )
}

function clamp(n: number, lo: number, hi: number) {
  return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : lo
}
