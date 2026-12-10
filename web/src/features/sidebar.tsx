import { useState } from 'react'
import { FolderOpenIcon, LogOutIcon, PackageIcon, RefreshCwIcon } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { useGrade } from '@/lib/grade-context'
import { useTool } from '@/lib/use-tool'
import type { PluginEntry } from '@/lib/types'
import { cn } from '@/lib/utils'

export function Sidebar({ selected, onSelect, className }: { selected: string | null; onSelect: (path: string) => void; className?: string }) {
  const { client, disconnect, finished } = useGrade()
  const [manual, setManual] = useState('')
  const { data, error, loading, reload } = useTool<{ plugins: PluginEntry[] }>('list_plugins', {}, `plugins|${finished}`)
  return (
    <aside className={cn('flex h-svh w-72 shrink-0 flex-col border-r bg-sidebar text-sidebar-foreground', className)}>
      <div className="flex items-center justify-between p-4">
        <div className="flex items-center gap-2 font-semibold">
          <PackageIcon className="size-5" /> Plugin Grade
        </div>
        <Button variant="ghost" size="icon" aria-label="Refresh" onClick={() => reload()}>
          <RefreshCwIcon className={cn(loading && 'animate-spin')} />
        </Button>
      </div>
      <div className="px-4 pb-2 text-xs font-medium text-muted-foreground">Plugins</div>
      <div className="min-h-0 flex-1 overflow-y-auto px-2">
        {loading && !data && <div className="space-y-2 px-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-12" />)}</div>}
        {error && <p className="px-2 text-sm text-destructive">{error}</p>}
        {data && data.plugins.length === 0 && (
          <p className="px-2 text-sm text-muted-foreground">No plugins found in the server's folders. Open one by path below, or restart with --root.</p>
        )}
        <ul className="space-y-1">
          {data?.plugins.map((p) => (
            <li key={p.path}>
              <button
                onClick={() => onSelect(p.path)}
                className={cn(
                  'w-full rounded-md px-2 py-2 text-left hover:bg-sidebar-accent',
                  selected === p.path && 'bg-sidebar-accent font-medium',
                )}
              >
                <div className="flex items-center gap-2">
                  <span className="truncate text-sm">{p.display_name || p.name}</span>
                  {p.runs > 0 && <Badge variant="secondary" className="ml-auto text-[10px]">{p.runs} runs</Badge>}
                  {!p.has_bench && <Badge variant="outline" className="ml-auto text-[10px] font-normal">no bench</Badge>}
                </div>
                <div className="truncate font-mono text-[11px] text-muted-foreground">{p.path}</div>
              </button>
            </li>
          ))}
        </ul>
      </div>
      <form
        className="space-y-2 border-t p-3"
        onSubmit={(e) => {
          e.preventDefault()
          if (manual.trim()) onSelect(manual.trim())
        }}
      >
        <div className="flex gap-2">
          <Input value={manual} onChange={(e) => setManual(e.target.value)} placeholder="Open plugin folder…" className="font-mono text-xs" />
          <Button type="submit" size="icon" variant="outline" aria-label="Open folder" disabled={!manual.trim()}>
            <FolderOpenIcon />
          </Button>
        </div>
      </form>
      <div className="flex items-center justify-between border-t p-3 text-xs text-muted-foreground">
        <span className="flex min-w-0 items-center gap-1.5">
          <span className="size-2 shrink-0 rounded-full bg-emerald-500" />
          <span className="truncate font-mono">{client.url.replace(/^https?:\/\//, '')}</span>
        </span>
        <Button variant="ghost" size="sm" onClick={disconnect}>
          <LogOutIcon /> Disconnect
        </Button>
      </div>
    </aside>
  )
}
