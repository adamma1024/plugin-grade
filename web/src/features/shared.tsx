import type { ReactNode } from 'react'
import { Loader2Icon, PlayIcon } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { useTool } from '@/lib/use-tool'
import type { Area, Bench, Report, RunEntry } from '@/lib/types'

export type SetBench = (fn: (b: Bench) => Bench) => void
export type RunArea = (req: { label: string; only: Area[]; cases?: string[]; split?: 'all' | 'train' | 'holdout' }) => void

/** The newest complete run that covered this area (a stopped one only if there is nothing else), and its report. */
export function useAreaReport(path: string, runs: RunEntry[] | undefined, area: Area | null) {
  const covering = runs?.filter((r) => !area || r.areas.includes(area)) ?? []
  const run = (covering.find((r) => !r.stopped) ?? covering[0])?.run ?? null
  const r = useTool<Report>('show_report', run ? { path, run } : null, run ? `${path}|${run}` : null)
  return { run, ...r }
}

export function Section({ title, description, action, children }: { title: string; description?: ReactNode; action?: ReactNode; children: ReactNode }) {
  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-4 space-y-0">
        <div className="space-y-1.5">
          <CardTitle>{title}</CardTitle>
          {description && <CardDescription>{description}</CardDescription>}
        </div>
        {action}
      </CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  )
}

export function RunButton({ onClick, disabled, busy, children, variant = 'default' }: {
  onClick: () => void
  disabled?: boolean
  busy?: boolean
  children: ReactNode
  variant?: 'default' | 'outline' | 'secondary'
}) {
  return (
    <Button onClick={onClick} disabled={disabled || busy} variant={variant} size="sm">
      {busy ? <Loader2Icon className="animate-spin" /> : <PlayIcon />}
      {children}
    </Button>
  )
}

export function RunNote({ run, loading }: { run: string | null; loading: boolean }) {
  if (loading) return <span className="text-xs text-muted-foreground">Loading results…</span>
  if (!run) return <span className="text-xs text-muted-foreground">Not run yet</span>
  return <span className="text-xs text-muted-foreground">From run {run}</span>
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">{children}</div>
}

export const PASS_DEFAULTS = { selection: 60, false_trigger: 10, rec_share: 20, score: 60, lift: 10, pass_k: 50 }
