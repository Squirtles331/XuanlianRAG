/**
 * 目的：在本身份运行期识别已明确临时拒绝的问题，不保留原文或可重放正文。
 * 约束：使用浏览器标准 HMAC-SHA256 与随机不可导出密钥；签名覆盖操作/库/会话及去首尾空白正文。
 * 边界：仅内存、无日志/持久化；功能不可用或失败返回 null，调用方必须保持保护。
 */
export function createWriteFingerprint() {
  let key: Promise<CryptoKey> | null = null
  return {
    clear() { key = null },
    async sign(scope: string, text: string): Promise<string | null> {
      try {
        key ??= crypto.subtle.generateKey({ name: 'HMAC', hash: 'SHA-256' }, false, ['sign'])
        const signature = await crypto.subtle.sign('HMAC', await key, new TextEncoder().encode(JSON.stringify([scope, text.trim()])))
        return Array.from(new Uint8Array(signature), byte => byte.toString(16).padStart(2, '0')).join('')
      } catch { return null }
    },
  }
}
