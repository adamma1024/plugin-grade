import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js'

export type Connection = { url: string; token: string }

const KEY = 'plugin-grade.connection'

/** Read `#mcp=...&token=...` (printed by `pgrade serve`), then fall back to what was saved. */
export function initialConnection(): Connection | null {
  const hash = new URLSearchParams(window.location.hash.slice(1))
  const token = hash.get('token')
  if (token) {
    const asked = hash.get('mcp')
    // regression: a crafted link could point the app at another server, which then received every saved bench.
    const url = asked && isLoopback(asked) ? asked : sameOriginUrl()
    const conn = { url, token }
    localStorage.setItem(KEY, JSON.stringify(conn))
    history.replaceState(null, '', window.location.pathname + window.location.search) // keep the token out of history
    return conn
  }
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) || 'null')
    if (saved && typeof saved.url === 'string' && typeof saved.token === 'string') return saved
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

export function forgetConnection() {
  localStorage.removeItem(KEY)
}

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

  static async connect(conn: Connection): Promise<GradeClient> {
    let url: URL
    try {
      url = new URL(conn.url)
    } catch {
      throw new Error(`"${conn.url}" is not a URL. It looks like http://127.0.0.1:8765/mcp`)
    }
    const transport = new StreamableHTTPClientTransport(url, {
      requestInit: { headers: { Authorization: `Bearer ${conn.token}` } },
    })
    const client = new Client({ name: 'plugin-grade-web', version: '0.2.0' })
    try {
      await client.connect(transport)
    } catch (e) {
      throw new Error(explain(e, conn.url))
    }
    return new GradeClient(client, conn)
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
  if (/401/.test(msg)) return 'The server refused the token. Copy the current token from the `pgrade serve` output.'
  if (/403/.test(msg)) return `The server refused this page (${window.location.origin}). Restart it with --origin ${window.location.origin}`
  if (/Failed to fetch|NetworkError|Load failed/i.test(msg))
    return `Can't reach ${url}. Start it with \`pgrade serve\` and check the port. If the browser asked about local network access, allow it.`
  return msg
}
