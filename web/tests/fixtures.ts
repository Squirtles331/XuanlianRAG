import type { Message, Session, Settings, Space } from '../src/api/contracts'
export const kb = '00000000-0000-4000-8000-000000000001'
export const sessionId = '00000000-0000-4000-8000-000000000002'
export const trace = '00000000-0000-4000-8000-000000000003'
export const other = '00000000-0000-4000-8000-000000000004'
export const space: Space = { kbId: kb, name: '测试夹具知识库', status: 'AVAILABLE', canAsk: true, canConfigure: true }
export const session: Session = { kbId: kb, sessionId, createdAt: '2026-12-26T06:00:00Z' }
export const settings: Settings = { kbId: kb, topK: 5, revision: 1 }
export const message: Message = {
  kbId: kb, sessionId, messageId: other, createdAt: '2026-12-26T06:01:00Z', question: '冷却检查',
  answerMode: 'EXTRACTIVE', resultStatus: 'ANSWERED', appliedTopK: 5, settingsRevision: 1,
  segments: [{ text: '单元测试虚构原文，仅用于隔离测试。', source: { documentId: kb, documentVersion: 1, chunkId: other, locator: '第 1 行' } }],
}
export const page = <T>(items: T[], nextCursor: string | null = null) => ({ items, nextCursor })
export function response(data: unknown, status = 200) {
  return new Response(JSON.stringify({ code: 'OK', message: 'success', data, traceId: trace }), { status, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } })
}
export function failure(code: string, status: number, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify({ code, message: '服务端不可信文本应被本地安全文案替代', data: null, traceId: trace }), { status, headers })
}
export function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(done => { resolve = done })
  return { promise, resolve }
}
