import { Badge } from '@/components/ui/badge'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'
import type { Mean, Rate } from '@/lib/types'

/** A percentage with its 95% interval drawn as a band on a 0–100 track. */
export function RateBar({ rate, flagged, invert }: { rate?: Rate; flagged?: boolean; invert?: boolean }) {
  if (!rate) return <span className="text-muted-foreground">–</span>
  const lo = rate.lo ?? rate.pct
  const hi = rate.hi ?? rate.pct
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <div className="flex min-w-36 items-center gap-2">
          <span className={cn('w-11 text-right font-medium tabular-nums', flagged && 'text-destructive')}>{Math.round(rate.pct)}%</span>
          <div className="relative h-2 flex-1 rounded-full bg-muted">
            <div
              className={cn('absolute h-2 rounded-full opacity-35', flagged ? 'bg-destructive' : invert ? 'bg-amber-500' : 'bg-primary')}
              style={{ left: `${lo}%`, width: `${Math.max(1, hi - lo)}%` }}
            />
            <div
              className={cn('absolute top-[-2px] h-3 w-0.5 rounded', flagged ? 'bg-destructive' : 'bg-foreground')}
              style={{ left: `calc(${rate.pct}% - 1px)` }}
            />
          </div>
          <span className="w-12 text-xs text-muted-foreground tabular-nums">n={rate.n}</span>
        </div>
      </TooltipTrigger>
      <TooltipContent>
        {rate.k} of {rate.n}. 95% interval {Math.round(lo)}–{Math.round(hi)}%
      </TooltipContent>
    </Tooltip>
  )
}

export function MeanCell({ m, signed, flagged }: { m?: Mean; signed?: boolean; flagged?: boolean }) {
  if (!m || m.mean == null) return <span className="text-muted-foreground">–</span>
  const v = Math.round(m.mean)
  let range = ''
  if (m.lo != null && m.hi != null) range = `[${fmtSigned(m.lo)}, ${fmtSigned(m.hi)}]`
  else if (m.half != null) range = `${Math.max(0, Math.round(m.mean - m.half))}–${Math.min(100, Math.round(m.mean + m.half))}`
  return (
    <span className="inline-flex items-baseline gap-1.5">
      <span className={cn('font-medium tabular-nums', flagged && 'text-destructive')}>{signed ? fmtSigned(v) : v}</span>
      {range && <span className="text-xs text-muted-foreground tabular-nums">{range}</span>}
      {m.verdict && <Verdict v={m.verdict} />}
    </span>
  )
}

export function Verdict({ v }: { v?: string }) {
  if (!v) return null
  const style =
    v === 'gain'
      ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-400'
      : v === 'loss'
        ? 'bg-destructive/15 text-destructive'
        : 'bg-muted text-muted-foreground'
  const label = v === 'gain' ? 'better' : v === 'loss' ? 'worse' : 'no clear change'
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Badge variant="secondary" className={cn('font-normal', style)}>
          {label}
        </Badge>
      </TooltipTrigger>
      <TooltipContent>
        {v === 'tie' ? 'The 95% interval includes 0: could be noise.' : 'The 95% interval excludes 0.'}
      </TooltipContent>
    </Tooltip>
  )
}

export function KN({ k, n }: { k: number; n: number }) {
  const pct = n ? (100 * k) / n : 0
  return (
    <div className="flex items-center gap-2">
      <div className="h-1.5 w-16 rounded-full bg-muted">
        <div className="h-1.5 rounded-full bg-primary" style={{ width: `${pct}%` }} />
      </div>
      <span className="text-xs tabular-nums text-muted-foreground">
        {k}/{n}
      </span>
    </div>
  )
}

export function fmtSigned(n: number) {
  const r = Math.round(n)
  return r > 0 ? `+${r}` : `${r}`
}
