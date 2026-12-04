import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, type Plugin } from 'vite'

// Content Security Policy for the production build (Phase 9). The access token lives in
// sessionStorage, so the main defence against token theft is "no injected script can run":
// only our own bundled files may execute, and nothing may be sent to other origins.
// Build only: the dev server needs inline scripts for hot reload.
// (frame-ancestors cannot be set from a <meta> tag; the hosting server must send it, Phase 11.)
const CSP = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self'",
  "img-src 'self' data:",
  "connect-src 'self'",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'self'",
].join('; ')

const cspMeta = (): Plugin => ({
  name: 'csp-meta',
  apply: 'build',
  transformIndexHtml: () => [
    { tag: 'meta', attrs: { 'http-equiv': 'Content-Security-Policy', content: CSP }, injectTo: 'head-prepend' },
  ],
})

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss(), cspMeta()],
  server: {
    port: 5173,
    strictPort: true,
    // Forward API calls to FastAPI so the browser sees one origin during development.
    proxy: {
      '/api': 'http://127.0.0.1:8000',
    },
  },
  // `npm run preview` serves the production build (with the CSP) and the same API proxy.
  preview: {
    port: 4173,
    strictPort: true,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
    },
  },
})
