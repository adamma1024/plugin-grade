import { useCallback, useEffect, useRef, useState } from 'react'
import { TooltipProvider } from '@/components/ui/tooltip'
import { Toaster } from '@/components/ui/sonner'
import { ConnectScreen } from '@/components/connect-screen'
import { RunDialog } from '@/components/run-dialog'
import { RunDock } from '@/components/run-dock'
import { Sidebar } from '@/features/sidebar'
import { PluginWorkspace } from '@/features/workspace'
import { GradeProvider } from '@/lib/grade-context'
import { GradeClient, forgetConnection, initialConnection, saveConnection, type Connection } from '@/lib/mcp'

const LAST = 'plugin-grade.last-plugin'

export default function App() {
  const [initial] = useState(initialConnection)
  const [client, setClient] = useState<GradeClient | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const tried = useRef(false)

  const connect = useCallback(async (c: Connection) => {
    setBusy(true)
    setError(null)
    try {
      const gc = await GradeClient.connect(c)
      saveConnection(c)
      setClient(gc)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }, [])

  useEffect(() => {
    if (initial && !tried.current) {
      tried.current = true
      void connect(initial)
    }
  }, [initial, connect])

  // regression: pasting a new `#token=` link into an open tab changes only the hash, which does not reload the page.
  useEffect(() => {
    const onHash = () => {
      if (!new URLSearchParams(window.location.hash.slice(1)).get('token')) return
      const c = initialConnection()
      if (c) {
        void client?.close()
        setClient(null)
        void connect(c)
      }
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [client, connect])

  const disconnect = useCallback(() => {
    void client?.close()
    forgetConnection()
    setClient(null)
  }, [client])

  return (
    <TooltipProvider delayDuration={200}>
      {client ? (
        <GradeProvider client={client} onDisconnect={disconnect}>
          <Shell />
          <RunDialog />
          <RunDock />
        </GradeProvider>
      ) : (
        <ConnectScreen initial={initial} error={error} busy={busy} onConnect={connect} />
      )}
      <Toaster position="top-center" />
    </TooltipProvider>
  )
}

function Shell() {
  const [selected, setSelected] = useState<string | null>(() => localStorage.getItem(LAST))
  const dirty = useRef(false)
  const onDirtyChange = useCallback((d: boolean) => {
    dirty.current = d
  }, [])
  const select = (p: string) => {
    if (p === selected) return
    if (dirty.current && !window.confirm('Leave this plugin? Unsaved bench changes will be lost.')) return
    localStorage.setItem(LAST, p)
    setSelected(p)
  }
  return (
    <div className="flex min-h-svh">
      <Sidebar selected={selected} onSelect={select} />
      <main className="h-svh min-w-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-6xl p-8 pb-40">
          {selected ? (
            <PluginWorkspace key={selected} path={selected} onDirtyChange={onDirtyChange} />
          ) : (
            <div className="flex h-[60vh] items-center justify-center text-sm text-muted-foreground">Pick a plugin on the left.</div>
          )}
        </div>
      </main>
    </div>
  )
}
