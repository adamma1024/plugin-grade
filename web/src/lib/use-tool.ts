import { useCallback, useEffect, useRef, useState } from 'react'
import { useGrade } from './grade-context'

/** Call a read-only tool when its arguments change. `key` null skips the call. */
export function useTool<T>(name: string, args: Record<string, unknown> | null, key: string | null) {
  const { client } = useGrade()
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const seq = useRef(0)
  const argsRef = useRef(args)
  argsRef.current = args

  const load = useCallback(async () => {
    if (key === null || !argsRef.current) return
    const mine = ++seq.current
    setLoading(true)
    setError(null)
    try {
      const r = await client.call<T>(name, argsRef.current)
      if (mine === seq.current) setData(r)
    } catch (e) {
      if (mine === seq.current) {
        setError(e instanceof Error ? e.message : String(e))
        setData(null)
      }
    } finally {
      if (mine === seq.current) setLoading(false)
    }
  }, [client, name, key])

  useEffect(() => {
    setData(null)
    void load()
  }, [load])

  return { data, error, loading, reload: load }
}
