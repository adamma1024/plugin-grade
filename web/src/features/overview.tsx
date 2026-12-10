import { AlertTriangleIcon, CheckCircle2Icon, Loader2Icon } from 'lucide-react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Skeleton } from '@/components/ui/skeleton'
import type { PluginInfo, Report } from '@/lib/types'
import { RunButton, Section, type RunArea } from './shared'
import { Headline } from './report-view'

export function Overview({ info, infoError, report, onRun, running, hasBench }: {
  info: PluginInfo | null
  infoError: string | null
  report: Report | null
  onRun: RunArea
  running: boolean
  hasBench: boolean
}) {
  if (infoError)
    return (
      <Alert variant="destructive">
        <AlertDescription>{infoError}</AlertDescription>
      </Alert>
    )
  if (!info) return <Skeleton className="h-64" />
  const { listing, plugin } = info
  return (
    <div className="space-y-6">
      <Section
        title="Latest scores"
        description={report ? `Run ${report.run}` : 'Set up the areas, then run them all at once or one by one.'}
        action={
          <RunButton busy={running} disabled={!hasBench} onClick={() => onRun({ label: 'Full grade: every area', only: ['geo', 'rec', 'bench'] })}>
            Run everything
          </RunButton>
        }
      >
        {report ? <Headline summary={report.summary} /> : <p className="text-sm text-muted-foreground">No runs yet.</p>}
        {report?.advice && (
          <div className="mt-4 rounded-lg bg-muted p-4">
            <h4 className="mb-2 text-sm font-medium">Advice from the last review</h4>
            <pre className="text-sm whitespace-pre-wrap">{report.advice}</pre>
          </div>
        )}
      </Section>

      <Section
        title="Listing check"
        description="What Codex reads to decide whether to open your plugin: names, descriptions, keywords. No model calls."
        action={<Badge variant={listing.score >= 80 ? 'secondary' : 'destructive'} className="text-sm tabular-nums">{listing.score}/100</Badge>}
      >
        {listing.findings.length === 0 ? (
          <p className="flex items-center gap-2 text-sm">
            <CheckCircle2Icon className="size-4 text-emerald-600" /> All {listing.checks} checks pass.
          </p>
        ) : (
          <ul className="space-y-3">
            {listing.findings.map((f, i) => (
              <li key={i} className="flex gap-3 text-sm">
                <AlertTriangleIcon className="mt-0.5 size-4 shrink-0 text-amber-500" />
                <div>
                  <div className="font-medium">
                    {f.field && <span className="mr-2 font-mono text-xs text-muted-foreground">{f.field}</span>}
                    {f.why}
                  </div>
                  <div className="text-muted-foreground">Fix: {f.fix}</div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title={`Skills (${plugin.skills.length})`} description="Codex sees each skill's name and description before deciding to open it.">
        <ul className="divide-y">
          {plugin.skills.map((s) => (
            <li key={s.name} className="py-3 first:pt-0 last:pb-0">
              <div className="flex items-center gap-2">
                <span className="font-mono text-sm font-medium">{s.name}</span>
                <span className="text-xs text-muted-foreground">{s.tokens} tokens</span>
              </div>
              <p className="text-sm text-muted-foreground">{s.description || 'No description.'}</p>
            </li>
          ))}
        </ul>
        {plugin.mcp_servers.length > 0 && (
          <p className="mt-3 text-sm text-muted-foreground">MCP servers: {plugin.mcp_servers.join(', ')}</p>
        )}
      </Section>
    </div>
  )
}

export function Loading() {
  return (
    <div className="flex items-center gap-2 text-sm text-muted-foreground">
      <Loader2Icon className="size-4 animate-spin" /> Loading…
    </div>
  )
}
