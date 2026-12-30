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
  plugins: [vue(), {
    name: 'admin-asset-paths',
    apply: 'build',
    generateBundle(_, bundle) {
      for (const path of Object.keys(bundle)) {
        if (path !== 'index.html' && !/^assets\/[a-zA-Z0-9_-]+\.(js|css)$/.test(path)) {
          this.error('Java 管理端无法提供此静态资源 ' + path)
        }
      }
    },
  }],
  esbuild: { legalComments: 'eof' },
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  build: {
    sourcemap: false,
    rollupOptions: {
      output: {
        // Vue 共享脚本可能含 .vue 等中间扩展名，统一匹配 Java 同源资源路径。
        chunkFileNames: chunk => 'assets/' + chunk.name.replace(/[^a-zA-Z0-9_-]/g, '-') + '-[hash].js',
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
