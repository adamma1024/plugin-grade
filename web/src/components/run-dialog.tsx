import { Loader2Icon, PlayIcon } from 'lucide-react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import { useGrade } from '@/lib/grade-context'

const KIND: Record<string, string> = {
  select: 'discovery questions',
  offtopic: 'off-topic checks',
  recommend: 'recommendation questions',
  bench: 'benchmark attempts (with and without the plugin)',
  judge: 'rubric judgements',
}

/** Shows the estimate before any Codex session starts; nothing runs until the user confirms. */
export function RunDialog() {
  const { pending, confirmRun, cancelRun, run } = useGrade()
  const busy = run?.state === 'running'
  return (
    <Dialog open={!!pending} onOpenChange={(o) => !o && !pending?.starting && cancelRun()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{pending?.req.label}</DialogTitle>
          <DialogDescription>Each session is a real Codex run on your login, in a sealed copy of your Codex setup.</DialogDescription>
        </DialogHeader>
        {pending?.error && (
          <Alert variant="destructive">
            <AlertDescription>{pending.error}</AlertDescription>
          </Alert>
        )}
        {!pending?.estimate && !pending?.error && (
          <div className="space-y-2">
            <Skeleton className="h-5 w-2/3" />
            <Skeleton className="h-5 w-1/2" />
          </div>
        )}
        {pending?.estimate && (
          <div className="space-y-3">
            <div className="grid grid-cols-3 gap-3">
              <Stat label="Codex sessions" value={pending.estimate.total_runs.toLocaleString()} />
              <Stat label="About" value={`${pending.estimate.minutes} min`} />
              <Stat label="Tokens" value={`~${(pending.estimate.tokens / 1000).toFixed(0)}k`} />
            </div>
            <ul className="space-y-1 text-sm">
              {Object.entries(pending.estimate.runs).map(([k, n]) => (
                <li key={k} className="flex justify-between">
                  <span className="text-muted-foreground">{KIND[k] ?? k}</span>
                  <span className="tabular-nums">{n}</span>
                </li>
              ))}
            </ul>
            <p className="text-xs text-muted-foreground">Estimate from {pending.estimate.basis}.</p>
          </div>
        )}
        {busy && (
          <Alert>
            <AlertDescription>Another run is going. Stop it or wait for it to finish first.</AlertDescription>
          </Alert>
        )}
        <DialogFooter>
          <Button variant="ghost" onClick={cancelRun} disabled={pending?.starting}>
            Cancel
          </Button>
          <Button onClick={confirmRun} disabled={!pending?.estimate || pending.starting || busy}>
            {pending?.starting ? <Loader2Icon className="animate-spin" /> : <PlayIcon />}
            {pending?.starting ? 'Starting…' : 'Start'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border p-3">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="text-lg font-semibold tabular-nums">{value}</div>
    </div>
  )
}
