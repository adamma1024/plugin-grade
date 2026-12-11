import { CheckIcon, ChevronRightIcon, XIcon } from 'lucide-react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import { useTool } from '@/lib/use-tool'
import type { Trial } from '@/lib/types'

export type TrialFilter = { title: string; path: string; run: string; text?: string; item?: string; model?: string; arm?: string; kind?: string }

/** The Codex sessions behind one number: what the agent did, what it answered, how it was scored. */
export function TrialSheet({ filter, onClose }: { filter: TrialFilter | null; onClose: () => void }) {
  const args = filter ? { path: filter.path, run: filter.run, text: filter.text, item: filter.item, model: filter.model, arm: filter.arm, kind: filter.kind } : null
  const { data, error, loading } = useTool<{ trials: Trial[] }>('get_trial', args, filter ? JSON.stringify(args) : null)
  return (
    <Sheet open={!!filter} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="overflow-y-auto data-[side=right]:w-full data-[side=right]:sm:max-w-2xl">
        <SheetHeader>
          <SheetTitle className="pr-6">{filter?.title}</SheetTitle>
          <SheetDescription>Run {filter?.run}</SheetDescription>
        </SheetHeader>
        <div className="space-y-3 px-4 pb-6">
          {loading && [0, 1, 2].map((i) => <Skeleton key={i} className="h-16" />)}
          {error && (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
          {data && data.trials.length === 0 && <p className="text-sm text-muted-foreground">No sessions match.</p>}
          {data?.trials.map((t) => <TrialCard key={t.key} t={t} />)}
        </div>
      </SheetContent>
    </Sheet>
  )
}

function TrialCard({ t }: { t: Trial }) {
  return (
    <Collapsible className="rounded-lg border">
      <CollapsibleTrigger className="group flex w-full items-center gap-3 p-3 text-left text-sm hover:bg-muted/50">
        <ChevronRightIcon className="size-4 shrink-0 transition-transform group-data-[state=open]:rotate-90" />
        <Outcome t={t} />
        <span className="min-w-0 flex-1 truncate">
          {t.model} · {armLabel(t.arm)} · try {t.trial}
        </span>
        {t.seconds != null && <span className="text-xs text-muted-foreground tabular-nums">{Math.round(t.seconds)}s</span>}
      </CollapsibleTrigger>
      <CollapsibleContent className="space-y-3 border-t p-3 text-sm">
        {t.error && <p className="text-destructive">{t.error}</p>}
        {t.failed && <p className="text-destructive">Counted as 0: {t.failed}</p>}
        {t.picks && (
          <p>
            <span className="text-muted-foreground">Plugins it opened: </span>
            {t.picks.length ? t.picks.join(' → ') : 'none'}
          </p>
        )}
        {t.mentions && (
          <p>
            <span className="text-muted-foreground">Plugins it named: </span>
            {t.mentions.length ? t.mentions.join(', ') : 'none'}
          </p>
        )}
        {t.checks && t.checks.length > 0 && (
          <div>
            <div className="mb-1 text-muted-foreground">Checks</div>
            <ul className="space-y-1">
              {t.checks.map((c, i) => (
                <li key={i} className="flex gap-2">
                  {c.passed ? <CheckIcon className="size-4 text-emerald-600" /> : <XIcon className="size-4 text-destructive" />}
                  <span className="font-mono text-xs">{c.check}</span>
                  {c.detail && <span className="text-xs text-muted-foreground">{c.detail}</span>}
                </li>
              ))}
            </ul>
          </div>
        )}
        {t.verdicts?.map((v, i) => (
          <div key={i}>
            <div className="mb-1 text-muted-foreground">Judge {v.judge ?? i + 1}</div>
            <ul className="space-y-1">
              {Object.entries(v.scores).map(([id, s]) => (
                <li key={id}>
                  <Badge variant="outline" className="mr-2 tabular-nums">
                    {s}/5
                  </Badge>
                  <span className="font-medium">{id}</span>
                  {v.evidence?.[id] && <span className="text-muted-foreground"> — {v.evidence[id]}</span>}
                </li>
              ))}
            </ul>
          </div>
        ))}
        {t.final_message && (
          <div>
            <div className="mb-1 text-muted-foreground">Final answer</div>
            <pre className="max-h-64 overflow-auto rounded-md bg-muted p-2 text-xs whitespace-pre-wrap">{t.final_message}</pre>
          </div>
        )}
        {t.commands && t.commands.length > 0 && (
          <div>
            <div className="mb-1 text-muted-foreground">Commands ({t.commands.length})</div>
            <ul className="space-y-1">
              {t.commands.map((c, i) => (
                <li key={i} className="rounded bg-muted px-2 py-1 font-mono text-[11px] break-all">
                  <span className={c.exit_code ? 'text-destructive' : 'text-muted-foreground'}>$ </span>
                  {c.command}
                </li>
              ))}
            </ul>
          </div>
        )}
      </CollapsibleContent>
    </Collapsible>
  )
}

function Outcome({ t }: { t: Trial }) {
  if (t.error) return <Badge variant="outline" className="text-muted-foreground">left out</Badge>
  if (t.kind === 'select' || t.kind === 'offtopic')
    return t.picked ? <Badge className="bg-emerald-600 text-white">opened it</Badge> : <Badge variant="secondary">did not</Badge>
  if (t.kind === 'recommend')
    return t.mentions?.length ? <Badge variant="secondary">named {t.mentions.length}</Badge> : <Badge variant="secondary">none named</Badge>
  if (t.score != null) return <Badge variant="outline" className="tabular-nums">{Math.round(t.score)}</Badge>
  return null
}

export function armLabel(arm: string) {
  return arm === 'with' ? 'with plugin' : arm === 'without' ? 'without plugin' : arm === 'geo' ? 'all plugins installed' : 'no plugins'
}
