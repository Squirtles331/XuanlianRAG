import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

/**
 * 目的：将浏览器请求限定为同源 BFF，采用 ADR 核准的固定环回端口。
 * 约束：不接收客户端指定的上游，不转发到 Python，不读取任何凭据环境变量。
 * 边界：端口占用时失败；仅用于本机开发，不是生产部署配置。
 */
export default defineConfig({
  plugins: [vue()],
  server: {
    host: '127.0.0.1', port: 5173, strictPort: true,
    cors: false,
    proxy: { '/api/v1/kb/': { target: 'http://127.0.0.1:8080', changeOrigin: false } },
  },
  preview: { host: '127.0.0.1', port: 4173, strictPort: true },
  build: { sourcemap: false },
  test: { environment: 'node', include: ['tests/**/*.test.ts'], clearMocks: true },
})
