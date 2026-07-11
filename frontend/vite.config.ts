import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      '/ws': { target: 'ws://localhost:3001', ws: true },
      '/hosts': 'http://localhost:3001',
      '/groups': 'http://localhost:3001',
      '/config': 'http://localhost:3001',
      '/api': 'http://localhost:3001',
    },
  },
})
