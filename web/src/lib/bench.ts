import type { Bench } from './types'

let n = 0
export const newKey = () => `k${Date.now().toString(36)}${(n++).toString(36)}`

/** Give each case a client-only key, so React keeps a card's state with its case when others are deleted. */
export function withKeys(b: Bench): Bench {
  return b.cases ? { ...b, cases: b.cases.map((c) => ({ ...c, _key: c._key ?? newKey() })) } : b
}

/**
 * What gets saved: client keys stripped, unset and empty fields dropped (the server's `_clean` does the same),
 * so "unsaved changes" clears when an edit is undone.
 */
export function forSave(v: unknown, key = ''): unknown {
  if (Array.isArray(v)) return v.map((x) => forSave(x)).filter((x) => x !== undefined && x !== '')
  if (v && typeof v === 'object') {
    const out: Record<string, unknown> = {}
    for (const [k, x] of Object.entries(v)) {
      if (k === '_key') continue
      const c = forSave(x, k)
      const empty = c === undefined || c === null || c === '' || (typeof c === 'object' && Object.keys(c as object).length === 0)
      if (empty && !(Array.isArray(c) && (k === 'questions' || k === 'models'))) continue
      out[k] = c
    }
    return out
  }
  return key === '' && v === undefined ? undefined : v
}

export const snapshot = (b: Bench) => JSON.stringify(forSave(b))
