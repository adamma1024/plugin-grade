import { useEffect, useRef, useState } from 'react'
import { ChevronDownIcon, ChevronUpIcon, Loader2Icon, SquareIcon, XIcon } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Progress } from '@/components/ui/progress'
import { ScrollArea } from '@/components/ui/scroll-area'
import { useGrade } from '@/lib/grade-context'
import { cn } from '@/lib/utils'

/** Live progress of the current run, pinned to the bottom right on every page. */
export function RunDock() {
  const { run, runLabel, stopRun, dismissRun } = useGrade()
  const [open, setOpen] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [now, setNow] = useState(Date.now())
  const logEnd = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (run?.state !== 'running') return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [run?.state])
  useEffect(() => {
    if (run?.state !== 'running') setStopping(false)
  }, [run?.state])
  useEffect(() => {
    if (open) logEnd.current?.scrollIntoView({ block: 'end' })
  }, [open, run?.log.length])

  if (!run) return null
  const pct = run.total ? (100 * run.done) / run.total : 0
  // regression: background tabs throttle timers, so a finished run takes its end time from the server.
  const end = run.finished ? new Date(run.finished).getTime() : now
  const secs = Math.max(0, Math.round((end - new Date(run.started).getTime()) / 1000))
  const running = run.state === 'running'
  const last = run.log.filter((l) => l.trim()).at(-1)
  return (
    <div className="fixed right-4 bottom-4 z-40 w-[26rem] max-w-[calc(100vw-2rem)] rounded-xl border bg-popover p-4 text-popover-foreground shadow-lg">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2 font-medium">
            {running && <Loader2Icon className="size-4 animate-spin" />}
            <span className="truncate">{runLabel}</span>
          </div>
          <div className="text-xs text-muted-foreground">
            {stateText(run.state)} · {run.done}/{run.total} sessions · {fmtDuration(secs)}
          </div>
        </div>
        <div className="flex shrink-0 gap-1">
          <Button variant="ghost" size="icon" aria-label={open ? 'Hide log' : 'Show log'} onClick={() => setOpen(!open)}>
            {open ? <ChevronDownIcon /> : <ChevronUpIcon />}
          </Button>
          {!running && (
            <Button variant="ghost" size="icon" aria-label="Close" onClick={dismissRun}>
              <XIcon />
            </Button>
          )}
        </div>
      </div>
      <Progress value={pct} className="mt-3" />
      {!open && last && <p className="mt-2 truncate font-mono text-xs text-muted-foreground">{last}</p>}
      {open && (
        <ScrollArea className="mt-3 h-64 rounded-md border bg-muted/40">
          <pre className="p-2 font-mono text-[11px] leading-relaxed whitespace-pre-wrap">
            {run.log.join('\n') || 'Waiting for the first session…'}
            <div ref={logEnd} />
          </pre>
        </ScrollArea>
      )}
      {run.state === 'stopped' && run.stop_reason && <p className="mt-2 text-xs text-muted-foreground">Stopped: {run.stop_reason}</p>}
      {run.error && <p className="mt-2 text-xs text-destructive">{run.error}</p>}
      {running && (
        <div className="mt-3 flex justify-end">
          <Button
            size="sm"
            variant="outline"
            disabled={stopping}
            onClick={async () => {
              setStopping(true)
              if (!(await stopRun())) setStopping(false) // regression: a failed stop left the button stuck
            }}
          >
            {stopping ? <Loader2Icon className="animate-spin" /> : <SquareIcon />}
            {stopping ? 'Stopping…' : 'Stop'}
          </Button>
        </div>
      )}
      <div className={cn('sr-only')} aria-live="polite">
        {stateText(run.state)} {run.done} of {run.total}
      </div>
    </div>
  )
}

function stateText(s: string) {
  return s === 'running' ? 'Running' : s === 'done' ? 'Finished' : s === 'stopped' ? 'Stopped' : 'Failed'
}

function fmtDuration(s: number) {
  const m = Math.floor(s / 60)
  return m ? `${m}m ${s % 60}s` : `${s}s`
}
