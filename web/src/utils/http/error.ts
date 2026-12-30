const messages: Record<string, string> = {
  BAD_REQUEST: '请求参数无效，请重新打开页面。', UNAUTHENTICATED: '凭据已失效，请重新认证。',
  FORBIDDEN: '当前账号无权执行此操作。', NOT_FOUND: '资源不存在或当前账号不可访问。',
  SPACE_UNAVAILABLE: '此知识库当前不可问，请返回列表选择可用库。',
  REVISION_CONFLICT: '设置已被其他操作更新。已保存值未被覆盖。',
  IDEMPOTENCY_CONFLICT: '该提交标识已用于其他内容，请先核查历史。', REQUEST_IN_PROGRESS: '原请求仍在处理中，请先查看历史。',
  PARAM_INVALID: '输入不符合要求，请检查字段。', CAPACITY_LIMIT: '本轮容量或并发已满，请按提示等待或联系开发操作者。',
  UPSTREAM_ERROR: '检索服务返回的数据不符合契约。', UPSTREAM_UNAVAILABLE: '检索服务暂不可用，请检查本机服务及授权配置。',
  UPSTREAM_TIMEOUT: '请求超时，写入结果尚未确认。', INTERNAL_ERROR: '请求未完成，请使用追踪 ID 排查。',
  NETWORK_ERROR: '连接未完成，写入结果尚未确认。', INVALID_RESPONSE: '响应不符合契约，未展示业务内容。',
}
export class ApiError extends Error {
  readonly code: string
  readonly traceId: string
  readonly retryAt: number
  readonly status: number
  readonly retryAfterState: 'absent' | 'valid' | 'invalid'
  constructor(code: string, traceId = '', retryAt = 0, status = 0, retryAfterState: 'absent' | 'valid' | 'invalid' = 'absent') {
    super(messages[code] ?? '请求未完成，请使用追踪 ID 排查。')
    this.name = 'ApiError'
    this.code = code
    this.traceId = traceId
    this.retryAt = retryAt
    this.status = status
    this.retryAfterState = retryAfterState
  }
}
export const asApiError = (error: unknown) => error instanceof ApiError ? error : new ApiError('NETWORK_ERROR')
export const isAbort = (error: unknown) => error instanceof Error && error.name === 'AbortError'
