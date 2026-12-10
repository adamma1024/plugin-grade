import type { OAuthClientProvider } from '@modelcontextprotocol/sdk/client/auth.js'
import type { OAuthClientInformationMixed, OAuthClientMetadata, OAuthTokens } from '@modelcontextprotocol/sdk/shared/auth.js'

/** Where the server sends the browser back after the consent page. */
export const CALLBACK_PATH = '/oauth/callback'
const PENDING = 'plugin-grade.oauth-pending'

type Saved = { client?: OAuthClientInformationMixed; tokens?: OAuthTokens; verifier?: string; state?: string }

const key = (serverUrl: string) => `plugin-grade.oauth:${serverUrl}`

/**
 * OAuth client for the plugin-grade MCP server (MCP authorization spec): the SDK discovers the server, registers
 * this page, sends the browser to the consent page with PKCE and trades the code for tokens. Everything it keeps
 * (client id, tokens, verifier, state) is stored in this browser's localStorage, per server address.
 */
export class BrowserOAuthProvider implements OAuthClientProvider {
  readonly serverUrl: string

  constructor(serverUrl: string) {
    this.serverUrl = serverUrl
  }

  private load(): Saved {
    try {
      return JSON.parse(localStorage.getItem(key(this.serverUrl)) || '{}') as Saved
    } catch {
      return {}
    }
  }

  private save(patch: Partial<Saved>) {
    localStorage.setItem(key(this.serverUrl), JSON.stringify({ ...this.load(), ...patch }))
  }

  get redirectUrl() {
    return window.location.origin + CALLBACK_PATH
  }

  get clientMetadata(): OAuthClientMetadata {
    return {
      client_name: `Plugin Grade (${window.location.host})`,
      redirect_uris: [this.redirectUrl],
      grant_types: ['authorization_code', 'refresh_token'],
      response_types: ['code'],
      token_endpoint_auth_method: 'none',
      scope: 'grade',
    }
  }

  state() {
    const s = crypto.randomUUID()
    this.save({ state: s })
    return s
  }

  clientInformation() {
    return this.load().client
  }

  saveClientInformation(client: OAuthClientInformationMixed) {
    this.save({ client })
  }

  tokens() {
    return this.load().tokens
  }

  saveTokens(tokens: OAuthTokens) {
    this.save({ tokens })
  }

  saveCodeVerifier(verifier: string) {
    this.save({ verifier })
  }

  codeVerifier() {
    const v = this.load().verifier
    if (!v) throw new Error('The sign-in was started in another tab or the browser data was cleared. Connect again.')
    return v
  }

  redirectToAuthorization(url: URL) {
    sessionStorage.setItem(PENDING, this.serverUrl)
    window.location.assign(url.toString())
  }

  invalidateCredentials(scope: 'all' | 'client' | 'tokens' | 'verifier' | 'discovery') {
    const s = this.load()
    if (scope === 'all') return localStorage.removeItem(key(this.serverUrl))
    if (scope === 'client') delete s.client
    if (scope === 'tokens') delete s.tokens
    if (scope === 'verifier') delete s.verifier
    localStorage.setItem(key(this.serverUrl), JSON.stringify(s))
  }

  hasTokens() {
    return !!this.load().tokens?.access_token
  }

  /** The state sent with the authorization request, to check the one that comes back. */
  expectedState() {
    return this.load().state
  }

  /** Revoke the sign-in on the server (best effort) and forget it here. */
  async signOut() {
    const refresh = this.load().tokens?.refresh_token
    const client = this.load().client
    localStorage.removeItem(key(this.serverUrl))
    if (!refresh) return
    try {
      const body = new URLSearchParams({ token: refresh, ...(client ? { client_id: client.client_id } : {}) })
      await fetch(new URL('/revoke', this.serverUrl), { method: 'POST', body })
    } catch (e) {
      console.warn('plugin-grade: could not revoke the sign-in on the server', e)
    }
  }
}

/** The server a sign-in redirect was started for, if this page load is its return. */
export function pendingSignIn(): string | null {
  return window.location.pathname === CALLBACK_PATH ? sessionStorage.getItem(PENDING) : null
}

export function clearPendingSignIn() {
  sessionStorage.removeItem(PENDING)
  history.replaceState(null, '', '/')
}
