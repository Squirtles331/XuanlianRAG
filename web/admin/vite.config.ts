import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

// 入口随同源 Java 安装包分发，在产物中保留所引入组件的许可全文。
const licenses = ['ContiNew-Admin-UI', 'vue-draggable-plus', 'Sortable'].map(name =>
  name + '\n' + readFileSync(new URL(`./licenses/${name}.txt`, import.meta.url), 'utf8').trimEnd(),
).join('\n\n')

export default defineConfig({
  base: '/admin/',
  plugins: [vue()],
  esbuild: { legalComments: 'eof' },
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  build: {
    sourcemap: false,
    rollupOptions: {
      output: {
        banner: chunk => chunk.isEntry ? `/*!\n${licenses}\n*/` : '',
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
