import type { PreviewOptions, ServerOptions } from 'vite'

/**
 * 开发服务仅允许同源请求访问本机 Java BFF。代理地址固定，保留原 Host，
 * 不读取凭据环境变量，也不允许客户端选择上游或直接访问 Python。
 */
export const server: ServerOptions = {
  host: '127.0.0.1',
  port: 5173,
  strictPort: true,
  cors: false,
  // 保留 Vite 默认的文件限制，并将本地验收数据、日志与业务开发入口隔离。
  fs: { deny: ['.env', '.env.*', '*.{crt,pem}', '**/.git/**', '**/acceptance/**', '**/target/**', '**/deliverables/**'] },
  proxy: { '/api/v1/kb/': { target: 'http://127.0.0.1:8080', changeOrigin: false } },
}

export const preview: PreviewOptions = { host: '127.0.0.1', port: 4173, strictPort: true }
