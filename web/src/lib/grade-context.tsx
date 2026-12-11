import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { toast } from 'sonner'
import { ToolError, type GradeClient } from './mcp'
import type { Area, Estimate, RunStatus } from './types'

export type RunRequest = {
  path: string
  label: string
  only: Area[]
  cases?: string[]
  models?: string[]
  trials?: number
  split?: 'all' | 'train' | 'holdout'
}

type Pending = { req: RunRequest; estimate: Estimate | null; error: string | null; starting: boolean }

type Ctx = {
  client: GradeClient
  disconnect: () => void
  run: RunStatus | null
  runLabel: string
  /** bumps when a run finishes, so views reload their reports */
  finished: number
  pending: Pending | null
  requestRun: (req: RunRequest) => Promise<void>
  confirmRun: () => Promise<void>
  cancelRun: () => void
  stopRun: () => Promise<boolean>
  dismissRun: () => void
}

const GradeCtx = createContext<Ctx | null>(null)

export function useGrade() {
  const c = useContext(GradeCtx)
  if (!c) throw new Error('useGrade must be used inside <GradeProvider>')
  return c
}

const POLL_MS = 1500

export function GradeProvider({ client, onDisconnect, children }: { client: GradeClient; onDisconnect: () => void; children: ReactNode }) {
  const [run, setRun] = useState<RunStatus | null>(null)
  const [runLabel, setRunLabel] = useState('')
  const [finished, setFinished] = useState(0)
  const [pending, setPending] = useState<Pending | null>(null)
  const cursor = useRef(0)
  const runId = useRef<string | null>(null)

  // Pick up a run that is already going (e.g. after a page reload).
  useEffect(() => {
    client
      .call<RunStatus>('run_status', {})
      .then((st) => {
        if (st.state === 'running') {
          runId.current = st.run_id
          cursor.current = st.cursor
          setRun(st)
          setRunLabel('Run in progress')
        }
      })
      .catch(() => undefined) // "no run was started from this server" is the normal case
  }, [client])

  // regression: an interval overlapped slow requests (duplicate log lines, double "finished") and never
  // stopped after the server restarted. One request at a time; give up on a lost run; back off on errors.
  const polling = run?.state === 'running'
  useEffect(() => {
    if (!polling) return
    let alive = true
    let timer: ReturnType<typeof setTimeout>
    let failures = 0
    const finish = (st: RunStatus) => {
      setFinished((n) => n + 1)
      if (st.state === 'done') toast.success('Grading finished', { description: `${st.done} sessions` })
      else if (st.state === 'stopped') toast.warning('Grading stopped', { description: `${st.stop_reason ? st.stop_reason + '. ' : ''}What finished was scored.` })
      else toast.error('Grading failed', { description: st.error ?? undefined })
    }
    const tick = async () => {
      try {
        const st = await client.call<RunStatus>('run_status', { run_id: runId.current, since: cursor.current })
        if (!alive) return
        failures = 0
        cursor.current = st.cursor
        setRun((prev) => (prev ? { ...st, log: [...prev.log, ...st.log].slice(-1500) } : st))
        if (st.state !== 'running') return finish(st)
      } catch (e) {
        if (!alive) return
        const msg = e instanceof Error ? e.message : String(e)
        failures += 1
        if (e instanceof ToolError || failures >= 5) {
          const lost = e instanceof ToolError ? `The server no longer knows this run (was it restarted?). ${msg}` : msg
          setRun((prev) => (prev ? { ...prev, state: 'error', error: lost } : prev))
          toast.error('Lost track of the run', { description: lost })
          return
        }
      }
      timer = setTimeout(tick, POLL_MS * 2 ** failures)
    }
    timer = setTimeout(tick, POLL_MS)
    return () => {
      alive = false
      clearTimeout(timer)
    }
  }, [client, polling])

  const requestRun = useCallback(
    async (req: RunRequest) => {
      setPending({ req, estimate: null, error: null, starting: false })
      try {
        const r = await client.call<{ needs_confirmation: boolean; estimate: Estimate }>('start_run', toArgs(req))
        setPending((p) => (p && p.req === req ? { ...p, estimate: r.estimate } : p))
      } catch (e) {
        setPending((p) => (p && p.req === req ? { ...p, error: e instanceof Error ? e.message : String(e) } : p))
      }
    },
    [client],
  )

  const confirmRun = useCallback(async () => {
    if (!pending) return
    setPending({ ...pending, starting: true, error: null })
    try {
      const r = await client.call<{ run_id: string; total: number }>('start_run', { ...toArgs(pending.req), confirm: true })
      runId.current = r.run_id
      cursor.current = 0
      setRunLabel(pending.req.label)
      setRun({ run_id: r.run_id, run: r.run_id, state: 'running', done: 0, total: r.total, error: null, log: [], cursor: 0,
        started: new Date().toISOString(), finished: null, stop_reason: null, path: pending.req.path })
      setPending(null)
    } catch (e) {
      setPending({ ...pending, starting: false, error: e instanceof Error ? e.message : String(e) })
    }
  }, [client, pending])

  const stopRun = useCallback(async () => {
    if (!runId.current) return false
    try {
      await client.call('stop_run', { run_id: runId.current })
      toast.info('Stopping…', { description: 'Running sessions end; finished ones are still scored.' })
      return true
    } catch (e) {
      toast.error('Could not stop the run', { description: e instanceof Error ? e.message : String(e) })
      return false
    }
  }, [client])

  const value = useMemo<Ctx>(
    () => ({
      client,
      disconnect: onDisconnect,
      run,
      runLabel,
      finished,
      pending,
      requestRun,
      confirmRun,
      cancelRun: () => setPending(null),
      stopRun,
      dismissRun: () => setRun(null),
    }),
    [client, onDisconnect, run, runLabel, finished, pending, requestRun, confirmRun, stopRun],
  )
  return <GradeCtx.Provider value={value}>{children}</GradeCtx.Provider>
}

function toArgs(req: RunRequest) {
  const a: Record<string, unknown> = { path: req.path, only: req.only }
  if (req.cases?.length) a.cases = req.cases
  if (req.models?.length) a.models = req.models
  if (req.trials) a.trials = req.trials
  if (req.split && req.split !== 'all') a.split = req.split
  return a
}
