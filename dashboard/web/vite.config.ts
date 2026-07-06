import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from 'tailwindcss'
import autoprefixer from 'autoprefixer'

// Production build → dist/ (served by aiohttp). Dev server proxies the API +
// WebSocket to the Python backend on :3001.
export default defineConfig({
  plugins: [react()],
  css: { postcss: { plugins: [tailwindcss(), autoprefixer()] } },
  build: { outDir: 'dist', emptyOutDir: true },
  server: {
    proxy: {
      '/ws': { target: 'ws://localhost:3001', ws: true },
      '/hosts': 'http://localhost:3001',
      '/config': 'http://localhost:3001',
      '/api': 'http://localhost:3001',
    },
  },
})
