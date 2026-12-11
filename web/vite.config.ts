import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// OUT_DIR lets `pnpm build:plugin` write the bundle into the plugin, where `pgrade serve` serves it.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(__dirname, './src') } },
  build: { outDir: process.env.OUT_DIR || 'dist', emptyOutDir: true },
})
