# plugin-grade web app

The single page for plugin-grade: edit a plugin's bench, run one area or case at a time on real Codex
sessions, watch progress and read the results. It talks to `pgrade serve` (the plugin-grade MCP
server on 127.0.0.1) with the MCP TypeScript SDK over Streamable HTTP.

```bash
pnpm install
pnpm dev            # http://localhost:5173, connects to http://127.0.0.1:8765/mcp
pnpm build          # type check + bundle into dist/ (what a static host deploys)
pnpm build:plugin   # bundle into ../plugin-grade/web/dist, served by `pgrade serve`
```

Start the server first: `../plugin-grade/scripts/pgrade serve --root <folder with plugins>`. Open the
link it prints and press **Connect with Codex**: the server's consent page asks you to Allow once, then
the tokens are kept in localStorage (`src/lib/oauth.ts`).

Layout: `src/lib/mcp.ts` (connection), `src/lib/grade-context.tsx` (run state and polling),
`src/features/*` (one file per tab), `src/components/*` (shared pieces), `src/components/ui/*`
(shadcn/ui).
