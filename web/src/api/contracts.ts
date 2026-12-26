export interface Space { kbId: string; name: string; status: 'AVAILABLE' | 'UNAVAILABLE'; canAsk: boolean; canConfigure: boolean }
export interface Session { sessionId: string; kbId: string; createdAt: string }
export interface Settings { kbId: string; topK: number; revision: number }
export interface Source { documentId: string; documentVersion: number; chunkId: string; locator: string }
export interface Segment { text: string; source: Source }
export interface Message {
  messageId: string; sessionId: string; kbId: string; createdAt: string; question: string
  answerMode: 'EXTRACTIVE'; resultStatus: 'ANSWERED' | 'NO_RESULTS'
  appliedTopK: number; settingsRevision: number; segments: Segment[]
}
export interface Page<T> { items: T[]; nextCursor: string | null }
export interface Result<T> { data: T; traceId: string }
export const isUuid = (value: unknown): value is string => typeof value === 'string' && /^[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/i.test(value)
export const codePoints = (value: string) => Array.from(value).length
export const isInteger = (value: unknown, min = 1, max = Number.MAX_SAFE_INTEGER): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= min && value <= max
const text = (value: unknown, max: number): value is string => typeof value === 'string' && codePoints(value) >= 1 && codePoints(value) <= max
const record = (value: unknown): value is Record<string, unknown> => value !== null && typeof value === 'object' && !Array.isArray(value)
const utc = (value: unknown) => typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$/.test(value) && Number.isFinite(Date.parse(value))

export function validSpace(value: unknown): value is Space {
  return record(value) && isUuid(value.kbId) && text(value.name, 120)
    && ['AVAILABLE', 'UNAVAILABLE'].includes(String(value.status))
    && typeof value.canAsk === 'boolean' && typeof value.canConfigure === 'boolean'
    && (value.status === 'AVAILABLE' || (!value.canAsk && !value.canConfigure))
}
export function validSession(value: unknown, kbId: string): value is Session {
  return record(value) && isUuid(value.sessionId) && value.kbId === kbId && utc(value.createdAt)
}
export function validSettings(value: unknown, kbId: string): value is Settings {
  return record(value) && value.kbId === kbId && isInteger(value.topK, 1, 20) && isInteger(value.revision)
}
function validSegment(value: unknown): value is Segment {
  if (!record(value) || !text(value.text, 2000) || !record(value.source)) return false
  const source = value.source
  return isUuid(source.documentId) && isUuid(source.chunkId) && isInteger(source.documentVersion)
    && text(source.locator, 160) && !/^(?:[a-z]:[\\/]|\/|\\\\)/i.test(source.locator)
}
/**
 * 目的：在渲染前阻断串库、缺来源和伪成功响应。
 * 约束：保留服务端段落顺序，忽略兼容的未知可选字段，不修补非法结果。
 * 边界：NO_RESULTS 必须空段；ANSWERED 每段必须对应唯一完整来源。
 */
export function validMessage(value: unknown, kbId: string, sessionId: string): value is Message {
  if (!record(value) || !isUuid(value.messageId) || value.kbId !== kbId || value.sessionId !== sessionId
    || !utc(value.createdAt) || !text(value.question, 2000) || value.question !== value.question.trim()
    || value.answerMode !== 'EXTRACTIVE' || !isInteger(value.appliedTopK, 1, 20)
    || !isInteger(value.settingsRevision) || !Array.isArray(value.segments)) return false
  if (value.resultStatus === 'NO_RESULTS') return value.segments.length === 0
  return value.resultStatus === 'ANSWERED' && value.segments.length > 0
    && value.segments.length <= value.appliedTopK && value.segments.every(validSegment)
}
export function pageOf<T>(guard: (value: unknown) => value is T) {
  return (value: unknown): value is Page<T> => record(value) && Array.isArray(value.items)
    && value.items.length <= 100 && value.items.every(guard)
    && (value.nextCursor === null || text(value.nextCursor, 512))
}
export function parseTopK(value: string): number | null {
  if (!/^(?:[1-9]|1\d|20)$/.test(value)) return null
  return Number(value)
}
