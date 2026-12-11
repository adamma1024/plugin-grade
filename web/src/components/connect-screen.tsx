import { useState } from 'react'
import { Loader2Icon, PlugZapIcon } from 'lucide-react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { sameOriginUrl, type Connection } from '@/lib/mcp'

export function ConnectScreen({ initial, error, busy, onConnect }: {
  initial: Connection | null
  error: string | null
  busy: boolean
  onConnect: (c: Connection) => void
}) {
  const [url, setUrl] = useState(initial?.url ?? sameOriginUrl())
  const [token, setToken] = useState(initial?.token ?? '')
  const [useToken, setUseToken] = useState(!!initial?.token)
  // A hosted copy (e.g. on Vercel) still talks to the grader on this computer; the grader must allow its origin.
  const hosted = !['127.0.0.1', 'localhost', '[::1]'].includes(window.location.hostname)
  const command = `~/.codex/plugins/cache/plugin-grade/plugin-grade/*/scripts/pgrade serve --root ~/my-plugins${hosted ? ` --origin ${window.location.origin}` : ''}`
  const ready = !!url.trim() && (!useToken || !!token.trim())
  return (
    <div className="flex min-h-svh items-center justify-center bg-muted/30 p-6">
      <Card className="w-full max-w-lg">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-xl">
            <PlugZapIcon className="size-5" /> Plugin Grade
          </CardTitle>
          <CardDescription>Score a Codex plugin on real Codex runs, across models. Connect to the grader running on your computer.</CardDescription>
        </CardHeader>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            onConnect(useToken && token.trim() ? { url: url.trim(), token: token.trim() } : { url: url.trim() })
          }}
        >
          <CardContent className="space-y-4">
            <div className="space-y-1.5 rounded-lg bg-muted p-3 text-sm">
              <p className="font-medium">1. Start the grader in the folder with your plugins</p>
              <pre className="overflow-x-auto rounded bg-background px-2 py-1.5 font-mono text-xs">{command}</pre>
              <p className="font-medium">2. Connect, then press Allow</p>
              <p className="text-muted-foreground">
                The grader shows which Codex account it uses and asks you to allow this page. No token to copy: the
                sign-in is saved in this browser. The first time in a browser, open the pairing link the grader
                printed (it opens it for you with --open).
              </p>
              {hosted && (
                <p className="text-muted-foreground">
                  This page runs in your browser and only talks to the grader on your computer (127.0.0.1); nothing is sent to
                  this site. Use Chrome or Firefox and allow local network access if asked. Safari blocks it: use the page the
                  grader serves instead.
                </p>
              )}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="url">Server address</Label>
              <Input id="url" value={url} onChange={(e) => setUrl(e.target.value)} className="font-mono text-xs" />
            </div>
            {useToken ? (
              <div className="space-y-1.5">
                <Label htmlFor="token">Fixed token</Label>
                <Input id="token" value={token} onChange={(e) => setToken(e.target.value)} type="password" autoComplete="off" className="font-mono text-xs" />
                <button type="button" className="text-xs text-muted-foreground underline underline-offset-2" onClick={() => setUseToken(false)}>
                  Sign in with Codex instead
                </button>
              </div>
            ) : (
              <button type="button" className="text-xs text-muted-foreground underline underline-offset-2" onClick={() => setUseToken(true)}>
                Started the grader with --token? Use it instead
              </button>
            )}
            {error && (
              <Alert variant="destructive">
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}
          </CardContent>
          <CardFooter className="mt-4">
            <Button type="submit" className="w-full" disabled={busy || !ready}>
              {busy && <Loader2Icon className="animate-spin" />}
              {busy ? 'Connecting…' : useToken ? 'Connect' : 'Connect with Codex'}
            </Button>
          </CardFooter>
        </form>
      </Card>
    </div>
  )
}
