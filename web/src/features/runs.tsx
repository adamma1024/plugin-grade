import { useState } from 'react'
import { GitCompareIcon } from 'lucide-react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Verdict, fmtSigned } from '@/components/metrics'
import { useTool } from '@/lib/use-tool'
import type { CompareRow, Report, RunEntry } from '@/lib/types'
import { Empty, Section } from './shared'
import { ErrorList, Headline } from './report-view'

const METRIC: Record<string, string> = {
  selection: 'Opens it',
  false_trigger: 'False triggers',
  first_pick: 'Picked first',
  rec_share: 'Recommended',
  score: 'Score',
  lift: 'Lift',
  pass_k: 'Pass every try',
}
const AREA: Record<string, string> = { geo: 'discovery', rec: 'recommendations', bench: 'benchmark' }

export function Runs({ path, runs, loading }: { path: string; runs: RunEntry[] | undefined; loading: boolean }) {
  const [open, setOpen] = useState<string | null>(null)
  const [pick, setPick] = useState<string[]>([])
  const [cmp, setCmp] = useState<[string, string] | null>(null)
  if (loading && !runs) return <Skeleton className="h-48" />
  if (!runs?.length) return <Empty>No finished runs yet.</Empty>
  const toggle = (r: string) => setPick((p) => (p.includes(r) ? p.filter((x) => x !== r) : [...p, r].slice(-2)))
  return (
    <div className="space-y-6">
      <Section
        title="Run history"
        description="Tick two runs to compare them, e.g. before and after you changed a description."
        action={
          <Button size="sm" variant="outline" disabled={pick.length !== 2} onClick={() => {
            const [a, b] = [...pick].sort()
            setCmp([a, b])
          }}>
            <GitCompareIcon /> Compare
          </Button>
        }
      >
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="w-8" />
              <TableHead>Run</TableHead>
              <TableHead>Areas</TableHead>
              <TableHead>Models</TableHead>
              <TableHead>Sessions</TableHead>
              <TableHead>Plugin version</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {runs.map((r) => (
              <TableRow key={r.run} data-state={open === r.run ? 'selected' : undefined}>
                <TableCell>
                  <Checkbox checked={pick.includes(r.run)} onCheckedChange={() => toggle(r.run)} aria-label={`Select ${r.run}`} />
                </TableCell>
                <TableCell>
                  <button className="font-mono text-xs underline-offset-4 hover:underline" onClick={() => setOpen(open === r.run ? null : r.run)}>
                    {r.run}
                  </button>
                  {r.stopped && <Badge variant="outline" className="ml-2">stopped</Badge>}
                </TableCell>
                <TableCell className="text-xs">{r.areas.map((a) => AREA[a] ?? a).join(', ')}</TableCell>
                <TableCell className="text-xs">{r.models.join(', ')}</TableCell>
                <TableCell className="tabular-nums">
                  {r.jobs}
                  {r.errors > 0 && <span className="ml-1 text-xs text-muted-foreground">({r.errors} left out)</span>}
                </TableCell>
                <TableCell className="font-mono text-xs text-muted-foreground">{r.version} · {r.hash?.slice(0, 8)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Section>
      {cmp && <Compare path={path} before={cmp[0]} after={cmp[1]} />}
      {open && <RunReport path={path} run={open} />}
    </div>
  )
}

function RunReport({ path, run }: { path: string; run: string }) {
  const { data, error, loading } = useTool<Report>('show_report', { path, run }, `${path}|${run}`)
  return (
    <Section title={`Run ${run}`}>
      {loading && <Skeleton className="h-32" />}
      {error && <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}
      {data && (
        <div className="space-y-6">
          <Headline summary={data.summary} />
          <div>
            <h4 className="mb-2 text-sm font-medium">Sessions left out of the scores</h4>
            <ErrorList summary={data.summary} />
          </div>
        </div>
      )}
    </Section>
  )
}

function Compare({ path, before, after }: { path: string; before: string; after: string }) {
  const { data, error, loading } = useTool<{ rows: CompareRow[]; before_hash: string; after_hash: string }>(
    'compare_runs', { path, before, after }, `${path}|${before}|${after}`)
  return (
    <Section title="Comparison" description={`${before} → ${after}. "Better" or "worse" only when the 95% interval of the change excludes 0.`}>
      {loading && <Skeleton className="h-32" />}
      {error && <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}
      {data && data.before_hash === data.after_hash && (
        <Alert className="mb-4"><AlertDescription>The plugin's files are the same in both runs: differences are model noise.</AlertDescription></Alert>
      )}
      {data && (data.rows.length === 0 ? <Empty>These runs share no metric for the same model.</Empty> : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Model</TableHead>
              <TableHead>Metric</TableHead>
              <TableHead>Before</TableHead>
              <TableHead>After</TableHead>
              <TableHead>Change</TableHead>
              <TableHead>95% interval</TableHead>
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.rows.map((r, i) => (
              <TableRow key={i}>
                <TableCell className={r.model === 'all models' ? 'font-medium' : undefined}>{r.model}</TableCell>
                <TableCell>{METRIC[r.metric] ?? r.metric}</TableCell>
                <TableCell className="tabular-nums">{Math.round(r.before)}</TableCell>
                <TableCell className="tabular-nums">{Math.round(r.after)}</TableCell>
                <TableCell className="tabular-nums font-medium">{fmtSigned(r.delta)}</TableCell>
                <TableCell className="tabular-nums text-muted-foreground">{r.lo != null && r.hi != null ? `[${fmtSigned(r.lo)}, ${fmtSigned(r.hi)}]` : '–'}</TableCell>
                <TableCell><Verdict v={r.verdict} /></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      ))}
    </Section>
  )
}
