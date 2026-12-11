import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { ListEditor } from '@/components/list-editor'
import { RateBar } from '@/components/metrics'
import { TrialSheet, type TrialFilter } from '@/components/trial-sheet'
import type { Bench, Report } from '@/lib/types'
import { Empty, RunButton, RunNote, Section, type RunArea, type SetBench } from './shared'

export function Recommend({ path, bench, setBench, report, reportRun, reportLoading, onRun, running }: {
  path: string
  bench: Bench
  setBench: SetBench
  report: Report | null
  reportRun: string | null
  reportLoading: boolean
  onRun: RunArea
  running: boolean
}) {
  const geo = bench.geo ?? { questions: [] }
  const rec = geo.recommend ?? []
  const fallback = geo.questions.filter((q) => q.trim()).slice(0, 3)
  const [trial, setTrial] = useState<TrialFilter | null>(null)
  const s = report?.summary
  const models = s ? Object.keys(s.models).filter((m) => s.models[m].rec_share) : []
  return (
    <div className="space-y-6">
      <Section
        title="Recommendation questions"
        description="Asked to each model with no plugins installed: which Codex plugins would you recommend? The score is how often your plugin is named."
        action={
          <RunButton busy={running} disabled={!rec.length && !fallback.length} onClick={() => onRun({ label: 'Recommendations: do models name the plugin?', only: ['rec'] })}>
            Run recommendations
          </RunButton>
        }
      >
        <ListEditor
          items={rec}
          onChange={(recommend) => setBench((b) => ({ ...b, geo: { ...(b.geo ?? { questions: [] }), recommend } }))}
          placeholder="e.g. Deploy a small web app to a staging environment"
          addLabel="Add question"
        />
        {!rec.length && fallback.length > 0 && (
          <p className="mt-3 text-sm text-muted-foreground">Empty, so the first {fallback.length} discovery question(s) are used.</p>
        )}
        {!rec.length && !fallback.length && <p className="mt-3 text-sm text-muted-foreground">Add questions here or on the Discovery tab.</p>}
      </Section>
      <Section title="Results" action={<RunNote run={reportRun} loading={reportLoading} />}>
        {!s || !models.length ? (
          <Empty>Run recommendations to see how often models name your plugin. A new plugin usually scores 0% until it is known on the web.</Empty>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Model</TableHead>
                <TableHead>Names your plugin</TableHead>
                <TableHead>Average position when named</TableHead>
                <TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {models.map((m) => {
                const r = s.models[m]
                return (
                  <TableRow key={m}>
                    <TableCell className="font-medium">{m}</TableCell>
                    <TableCell><RateBar rate={r.rec_share} flagged={r.flags.includes('rec_share')} /></TableCell>
                    <TableCell className="tabular-nums">{r.rec_position ? r.rec_position.toFixed(1) : '–'}</TableCell>
                    <TableCell className="text-right">
                      <Button variant="ghost" size="sm" onClick={() => reportRun && setTrial({ title: `What ${m} recommended`, path, run: reportRun, model: m, kind: 'recommend' })}>
                        See answers
                      </Button>
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        )}
      </Section>
      <TrialSheet filter={trial} onClose={() => setTrial(null)} />
    </div>
  )
}
