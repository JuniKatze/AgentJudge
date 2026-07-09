import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

// Component + unit tests run under jsdom; setup wires jest-dom matchers.
export default defineConfig({
  plugins: [react()],
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
  },
})
