import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

const dir = (relative: string) => fileURLToPath(new URL(relative, import.meta.url))
const server = { host: '127.0.0.1', port: 5174, strictPort: true, cors: false }

// 单独的页面根目录，无生产路由、请求代理或开发凭据入口。
export default defineConfig({
  root: dir('../../acceptance/'),
  publicDir: false,
  envDir: false,
  plugins: [vue()],
  resolve: { alias: { '@': dir('../../src') } },
  server: { ...server, fs: { allow: [dir('../../acceptance'), dir('../../src'), dir('../../node_modules')] } },
  preview: server,
  build: { outDir: dir('../../target/acceptance-dist'), emptyOutDir: true, sourcemap: false,
    rollupOptions: { output: { manualChunks(id) {
      const domain = id.match(/\/acceptance\/scenes\/([AB]\d+)\.json$/)
      if (domain) return 'pages-' + domain[1]
    } } } },
})
