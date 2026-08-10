import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

const backendTarget = process.env.AGENTJUDGE_BACKEND_URL || 'http://localhost:3001'
const backendProxy = {
  target: backendTarget,
  changeOrigin: true,
  // The backend rejects cross-origin state changes. Keep the development proxy
  // indistinguishable from a same-origin deployment instead of weakening it.
  headers: { Origin: backendTarget },
}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      '/ws': { ...backendProxy, ws: true },
      '/api': backendProxy,
    },
  },
})
