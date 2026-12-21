import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

export default defineConfig({
  publicDir: 'design/assets',
  plugins: [react()],
  server: { proxy: { '/api': { target: process.env.GAZE_API_PROXY || 'http://127.0.0.1:8000', changeOrigin: true } } },
  test: { environment: 'jsdom', environmentOptions: { jsdom: { url: 'http://localhost/' } }, setupFiles: './src/test-setup.ts' },
})
