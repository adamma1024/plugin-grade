import { Alert, AlertDescription } from '@/components/ui/alert'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { MeanCell, RateBar } from '@/components/metrics'
import type { Summary } from '@/lib/types'

/** One row per model with every metric the run measured. */
export function Headline({ summary }: { summary: Summary }) {
  const models = Object.keys(summary.models)
  const has = (k: string) => models.some((m) => (summary.models[m] as Record<string, unknown>)[k])
  return (
    <div className="space-y-3">
      <div className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Model</TableHead>
              {has('selection') && <TableHead>Opens it</TableHead>}
              {has('false_trigger') && <TableHead>False triggers</TableHead>}
              {has('rec_share') && <TableHead>Recommended</TableHead>}
              {has('score') && <TableHead>Score</TableHead>}
              {has('lift') && <TableHead>Lift</TableHead>}
              <TableHead>Left out</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {models.map((m) => {
              const r = summary.models[m]
              return (
                <TableRow key={m}>
                  <TableCell className="font-medium">{m}</TableCell>
                  {has('selection') && <TableCell><RateBar rate={r.selection} flagged={r.flags.includes('selection')} /></TableCell>}
                  {has('false_trigger') && <TableCell><RateBar rate={r.false_trigger} flagged={r.flags.includes('false_trigger')} invert /></TableCell>}
                  {has('rec_share') && <TableCell><RateBar rate={r.rec_share} flagged={r.flags.includes('rec_share')} /></TableCell>}
                  {has('score') && <TableCell><MeanCell m={r.score} flagged={r.flags.includes('score')} /></TableCell>}
                  {has('lift') && <TableCell><MeanCell m={r.lift} signed flagged={r.flags.includes('lift')} /></TableCell>}
                  <TableCell className="tabular-nums text-muted-foreground">{r.errors} of {r.runs}</TableCell>
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
      </div>
      {summary.meta.stopped && (
        <Alert>
          <AlertDescription>This run was stopped early; only the sessions that finished are scored.</AlertDescription>
        </Alert>
      )}
    </div>
  )
}

export function ErrorList({ summary }: { summary: Summary }) {
  if (!summary.errors.length) return <p className="text-sm text-muted-foreground">No sessions were left out.</p>
  return (
    <ul className="space-y-1 text-sm">
      {summary.errors.slice(0, 50).map((e) => (
        <li key={e.key} className="flex gap-2">
          <span className="w-40 shrink-0 truncate font-mono text-xs text-muted-foreground">{e.model}</span>
          <span className="w-24 shrink-0 text-xs">{e.kind} {e.item}</span>
          <span className="text-xs text-destructive">{e.error}</span>
        </li>
      ))}
      {summary.errors.length > 50 && <li className="text-xs text-muted-foreground">…and {summary.errors.length - 50} more</li>}
    </ul>
  )
}
