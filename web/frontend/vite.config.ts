import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'
import { server, preview } from './config/vite/server'

export default defineConfig({
  plugins: [vue()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server,
  preview,
  build: { sourcemap: false },
  test: { environment: 'node', include: ['tests/**/*.test.ts'], clearMocks: true },
})
