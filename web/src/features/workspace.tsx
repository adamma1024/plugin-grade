import { useCallback, useEffect, useState } from 'react'
import { Loader2Icon, RotateCcwIcon, SaveIcon } from 'lucide-react'
import { toast } from 'sonner'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useGrade } from '@/lib/grade-context'
import { useTool } from '@/lib/use-tool'
import { forSave, snapshot, withKeys } from '@/lib/bench'
import type { Bench, ModelInfo, PluginInfo, RunEntry } from '@/lib/types'
import { Benchmark } from './benchmark'
import { Discovery } from './discovery'
import { Overview } from './overview'
import { Recommend } from './recommend'
import { Runs } from './runs'
import { Settings } from './settings'
import { useAreaReport, type RunArea } from './shared'

type Loaded = { path: string; exists: boolean; bench: Bench; models_available: ModelInfo[]; error: string | null }

export function PluginWorkspace({ path, onDirtyChange }: { path: string; onDirtyChange: (d: boolean) => void }) {
  const { client, finished, requestRun, run } = useGrade()
  const [tab, setTab] = useState('overview')
  const [bench, setBenchState] = useState<Bench | null>(null)
  const [saved, setSaved] = useState('')
  const [exists, setExists] = useState(false)
  const [models, setModels] = useState<ModelInfo[]>([])
  const [loadError, setLoadError] = useState<string | null>(null)
  const [benchError, setBenchError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const info = useTool<PluginInfo>('inspect_plugin', { path }, path)
  const runsQ = useTool<{ runs: RunEntry[] }>('list_runs', { path }, `${path}|${finished}`)
  const runs = runsQ.data?.runs
  const all = useAreaReport(path, runs, null)
  const geoR = useAreaReport(path, runs, 'geo')
  const recR = useAreaReport(path, runs, 'rec')
  const benchR = useAreaReport(path, runs, 'bench')

  const load = useCallback(async () => {
    setBenchState(null)
    setLoadError(null)
    try {
      const r = await client.call<Loaded>('load_bench', { path })
      setBenchState(withKeys(r.bench))
      setSaved(r.exists ? snapshot(r.bench) : '')
      setExists(r.exists)
      setModels(r.models_available)
      setBenchError(r.error)
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : String(e))
    }
  }, [client, path])

  useEffect(() => {
    void load()
    setTab('overview')
  }, [load])

  const dirty = !!bench && snapshot(bench) !== saved
  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange])
  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  const setBench = useCallback((fn: (b: Bench) => Bench) => setBenchState((b) => (b ? fn(b) : b)), [])

  const save = useCallback(async (): Promise<boolean> => {
    if (!bench) return false
    setSaving(true)
    try {
      await client.call('save_bench', { path, bench: forSave(bench) })
      setSaved(snapshot(bench))
      setExists(true)
      setBenchError(null)
      return true
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      setBenchError(msg)
      toast.error('Not saved', { description: msg })
      return false
    } finally {
      setSaving(false)
    }
  }, [bench, client, path])

  const onRun: RunArea = useCallback(
    async (req) => {
      if ((dirty || !exists) && !(await save())) return
      if (dirty || !exists) toast.success('Saved bench.toml')
      void requestRun({ ...req, path })
    },
    [dirty, exists, save, requestRun, path],
  )

  const running = run?.state === 'running'
  if (loadError)
    return (
      <Alert variant="destructive">
        <AlertTitle>Can't open this plugin</AlertTitle>
        <AlertDescription>{loadError}</AlertDescription>
      </Alert>
    )

  const p = info.data?.plugin
  const props = { path, bench: bench!, setBench, onRun, running }
  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          {p ? (
            <>
              <h1 className="flex items-center gap-2 text-2xl font-semibold tracking-tight">
                {p.display_name || p.name}
                <Badge variant="outline" className="font-mono font-normal">{p.version}</Badge>
              </h1>
              <p className="text-sm text-muted-foreground">{p.description}</p>
              <p className="mt-1 truncate font-mono text-xs text-muted-foreground">{path}</p>
            </>
          ) : (
            <Skeleton className="h-14 w-80" />
          )}
        </div>
        <div className="flex items-center gap-2">
          {dirty && <span className="text-sm text-muted-foreground">Unsaved changes</span>}
          {!exists && bench && !dirty && <span className="text-sm text-muted-foreground">New bench: not saved yet</span>}
          <Button variant="ghost" size="sm" disabled={!dirty || saving} onClick={load}>
            <RotateCcwIcon /> Discard
          </Button>
          <Button size="sm" disabled={(!dirty && exists) || saving || !bench} onClick={async () => (await save()) && toast.success('Saved bench.toml')}>
            {saving ? <Loader2Icon className="animate-spin" /> : <SaveIcon />}
            Save
          </Button>
        </div>
      </header>

      {benchError && (
        <Alert variant="destructive">
          <AlertTitle>bench.toml has a problem</AlertTitle>
          <AlertDescription>{benchError}</AlertDescription>
        </Alert>
      )}

      {!bench ? (
        <Skeleton className="h-96" />
      ) : (
        <Tabs value={tab} onValueChange={setTab}>
          <TabsList className="max-w-full justify-start overflow-x-auto">
            <TabsTrigger value="overview">Overview</TabsTrigger>
            <TabsTrigger value="discovery">Discovery</TabsTrigger>
            <TabsTrigger value="recommend">Recommendations</TabsTrigger>
            <TabsTrigger value="benchmark">Benchmark</TabsTrigger>
            <TabsTrigger value="settings">Settings</TabsTrigger>
            <TabsTrigger value="runs">Runs{runs?.length ? ` (${runs.length})` : ''}</TabsTrigger>
          </TabsList>
          <TabsContent value="overview" className="mt-6">
            <Overview info={info.data} infoError={info.error} report={all.data} onRun={onRun} running={running} hasBench={!!(bench.geo?.questions.some((q) => q.trim()) || bench.cases?.length)} />
          </TabsContent>
          <TabsContent value="discovery" className="mt-6">
            <Discovery {...props} report={geoR.data} reportRun={geoR.run} reportLoading={geoR.loading} />
          </TabsContent>
          <TabsContent value="recommend" className="mt-6">
            <Recommend {...props} report={recR.data} reportRun={recR.run} reportLoading={recR.loading} />
          </TabsContent>
          <TabsContent value="benchmark" className="mt-6">
            <Benchmark {...props} report={benchR.data} reportRun={benchR.run} reportLoading={benchR.loading} />
          </TabsContent>
          <TabsContent value="settings" className="mt-6">
            <Settings bench={bench} setBench={setBench} models={models} />
          </TabsContent>
          <TabsContent value="runs" className="mt-6">
            <Runs path={path} runs={runs} loading={runsQ.loading} />
          </TabsContent>
        </Tabs>
      )}
    </div>
  )
}
