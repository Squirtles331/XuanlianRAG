import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  base: '/admin/',
  plugins: [vue()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  build: {
    sourcemap: false,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('node_modules/@vue/') || id.includes('/vue-router/')) return 'vue'
          if (/web-vue\/es\/(table|date-picker|tree)\//.test(id)) return 'data-widgets'
          if (id.includes('@arco-design/web-vue')) return 'arco'
        },
      },
    },
  },
  test: { environment: 'node', include: ['tests/**/*.test.ts'], clearMocks: true },
})
