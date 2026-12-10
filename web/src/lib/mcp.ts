import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js'
import { UnauthorizedError } from '@modelcontextprotocol/sdk/client/auth.js'
import { BrowserOAuthProvider } from './oauth'

/** token: an optional fixed token (`pgrade serve --token`); without it the page signs in with OAuth. */
export type Connection = { url: string; token?: string }

const KEY = 'plugin-grade.connection'

let linkNeedsConfirm = false

/** False when the page was opened with a link to a server address this browser has not used: ask first. */
export function mayAutoConnect() {
  return !linkNeedsConfirm
}

/** Read `#mcp=...` (and an optional `&token=`) printed by `pgrade serve`, then fall back to what was saved. */
export function initialConnection(): Connection | null {
  const hash = new URLSearchParams(window.location.hash.slice(1))
  const token = hash.get('token') || undefined
  const asked = hash.get('mcp')
  if (token || asked) {
    // regression: a crafted link could point the app at another server, which then received every saved bench.
    const url = asked && isLoopback(asked) ? asked : sameOriginUrl()
    const conn: Connection = token ? { url, token } : { url }
    // regression (review): a link could name a hostile listener on another local port. Only connect by
    // itself to the usual address or one this browser used before; otherwise just fill in the form.
    let before: string | null = null
    try {
      before = (JSON.parse(localStorage.getItem(KEY) || 'null') as Connection | null)?.url ?? null
    } catch {
      before = null
    }
    linkNeedsConfirm = !token && url !== sameOriginUrl() && url !== before
    if (!linkNeedsConfirm) localStorage.setItem(KEY, JSON.stringify(conn))
    history.replaceState(null, '', window.location.pathname + window.location.search) // keep the token out of history
    return conn
  }
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) || 'null')
    if (saved && typeof saved.url === 'string') return typeof saved.token === 'string' && saved.token ? saved : { url: saved.url }
  } catch {
    /* a corrupt entry is the same as none */
  }
  return null
}

function isLoopback(raw: string) {
  try {
    const u = new URL(raw)
    return (u.protocol === 'http:' || u.protocol === 'https:') && ['127.0.0.1', 'localhost', '[::1]'].includes(u.hostname)
  } catch {
    return false
  }
}

export function sameOriginUrl() {
  const local = ['127.0.0.1', 'localhost', '[::1]'].includes(window.location.hostname)
  return local && window.location.port && window.location.port !== '5173'
    ? `${window.location.origin}/mcp`
    : 'http://127.0.0.1:8765/mcp'
}

export function saveConnection(c: Connection) {
  localStorage.setItem(KEY, JSON.stringify(c))
}

export async function forgetConnection(c: Connection | null) {
  localStorage.removeItem(KEY)
  if (c && !c.token) await new BrowserOAuthProvider(c.url).signOut()
}

/** Thrown when the browser is leaving for the consent page; nothing to show. */
export class Redirecting extends Error {}

export class ToolError extends Error {}

export class GradeClient {
  private client: Client
  private conn: Connection

  private constructor(client: Client, conn: Connection) {
    this.client = client
    this.conn = conn
  }

  get url() {
    return this.conn.url
  }

  private static transport(conn: Connection, freshSignIn = true) {
    let url: URL
    try {
      url = new URL(conn.url)
    } catch {
      throw new Error(`"${conn.url}" is not a URL. It looks like http://127.0.0.1:8765/mcp`)
    }
    if (conn.token) {
      return new StreamableHTTPClientTransport(url, { requestInit: { headers: { Authorization: `Bearer ${conn.token}` } } })
    }
    const provider = new BrowserOAuthProvider(conn.url)
    // A fresh sign-in registers again, so a server whose sign-in data was wiped never sees a stale client id.
    // regression: not on the way back from the consent page, where the code belongs to the client just registered.
    if (freshSignIn && !provider.hasTokens()) provider.invalidateCredentials('client')
    return new StreamableHTTPClientTransport(url, { authProvider: provider })
  }

  /** Connect; with OAuth and no valid sign-in this sends the browser to the consent page and throws Redirecting. */
  static async connect(conn: Connection): Promise<GradeClient> {
    const transport = GradeClient.transport(conn)
    const client = new Client({ name: 'plugin-grade-web', version: '0.3.0' })
    try {
      await client.connect(transport)
    } catch (e) {
      if (e instanceof UnauthorizedError && !conn.token) throw new Redirecting('signing in')
      throw new Error(explain(e, conn.url))
    }
    return new GradeClient(client, conn)
  }

  /** Back from the consent page: check the state, trade the code for tokens, then connect. */
  static async finishSignIn(url: string, params: URLSearchParams): Promise<GradeClient> {
    const provider = new BrowserOAuthProvider(url)
    const error = params.get('error')
    if (error) {
      throw new Error(error === 'access_denied' ? 'You chose Cancel on the consent page. Connect again when you are ready.'
        : `Sign-in failed: ${params.get('error_description') || error}`)
    }
    const code = params.get('code')
    if (!code) throw new Error('The consent page came back without a code. Connect again.')
    // RFC 9207: the answer must come from the server this page asked, not another one in the middle.
    if (params.get('iss') !== new URL(url).origin) {
      throw new Error(`The sign-in answer came from ${params.get('iss') || 'an unnamed server'}, not ${new URL(url).origin}. Connect again.`)
    }
    if (!params.get('state') || params.get('state') !== provider.expectedState()) {
      throw new Error('The sign-in answer does not match the request this page sent (state). Connect again.')
    }
    const transport = GradeClient.transport({ url }, false)
    try {
      await transport.finishAuth(code)
    } catch (e) {
      throw new Error(`Sign-in failed: ${e instanceof Error ? e.message : String(e)}`)
    }
    return GradeClient.connect({ url })
  }

  /** Call a tool and return its structured result; tool errors become ToolError with the server's words. */
  async call<T = Record<string, unknown>>(name: string, args: Record<string, unknown> = {}, timeoutMs = 120_000): Promise<T> {
    let r
    try {
      r = await this.client.callTool({ name, arguments: args }, undefined, { timeout: timeoutMs })
    } catch (e) {
      throw new Error(explain(e, this.conn.url))
    }
    const text = Array.isArray(r.content)
      ? r.content.map((c: { type: string; text?: string }) => (c.type === 'text' ? c.text : '')).join('\n')
      : ''
    if (r.isError) throw new ToolError(text || `${name} failed`)
    return (r.structuredContent ?? {}) as T
  }

  async close() {
    await this.client.close().catch(() => undefined)
  }
}

function explain(e: unknown, url: string): string {
  const msg = e instanceof Error ? e.message : String(e)
  if (/401|invalid_token|Unauthorized/i.test(msg)) return 'The server refused the sign-in. Connect again (and check the token if you used one).'
  if (/403/.test(msg)) return `The server refused this page (${window.location.origin}). Restart it with --origin ${window.location.origin}`
  if (/Failed to fetch|NetworkError|Load failed/i.test(msg))
    return `Can't reach ${url}. Start it with \`pgrade serve\` and check the port. If the browser asked about local network access, allow it.`
  return msg
}
