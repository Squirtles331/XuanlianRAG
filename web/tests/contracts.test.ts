import { describe, expect, it } from 'vitest'
import { codePoints, pageOf, parseTopK, validMessage, validSettings, validSpace } from '../src/api/contracts'
import { kb, message, other, sessionId, settings, space } from './fixtures'

describe('冻结契约渲染边界', () => {
  it('保留逐段来源且接受兼容的可选扩展', () => {
    expect(validMessage({ ...message, optionalExtension: true }, kb, sessionId)).toBe(true)
  })
  it.each([
    { ...message, kbId: other }, { ...message, sessionId: other }, { ...message, segments: [{ text: '缺来源' }] },
    { ...message, answerMode: 'MODEL' }, { ...message, resultStatus: 'NO_RESULTS' },
    { ...message, resultStatus: 'ANSWERED', segments: [] }, { ...message, appliedTopK: 1, segments: [...message.segments, ...message.segments] },
    { ...message, createdAt: '2026-12-26T06:00:00+00:00' }, { ...message, settingsRevision: true },
    { ...message, question: ' 未规范问题 ' },
  ])('拒绝串作用域、非法枚举、缺来源及不完整结果 %#', value => {
    expect(validMessage(value, kb, sessionId)).toBe(false)
  })
  it('零命中只有空段才有效', () => {
    expect(validMessage({ ...message, resultStatus: 'NO_RESULTS', segments: [] }, kb, sessionId)).toBe(true)
  })
  it('未定义库状态和不可用但可问标志不能放行', () => {
    expect(validSpace(space)).toBe(true)
    expect(validSpace({ ...space, status: 'READY' })).toBe(false)
    expect(validSpace({ ...space, status: 'UNAVAILABLE' })).toBe(false)
  })
  it.each(['', '0', '21', '1.2', '1e1', '01', '-1', ' 2 ', 'true'])('拒绝非法 topK %s', value => expect(parseTopK(value)).toBeNull())
  it('设置边界及 Unicode 码点符合契约', () => {
    expect(parseTopK('1')).toBe(1); expect(parseTopK('20')).toBe(20)
    expect(validSettings(settings, kb)).toBe(true)
    expect(validSettings({ ...settings, topK: '5' }, kb)).toBe(false)
    expect(validSettings(settings, other)).toBe(false)
    expect(codePoints('😀冷却')).toBe(3)
  })
  it('拒绝非法分页且保留不透明游标', () => {
    expect(pageOf(validSpace)({ items: [space], nextCursor: 'opaque+/=' })).toBe(true)
    expect(pageOf(validSpace)({ items: Array(101).fill(space), nextCursor: null })).toBe(false)
    expect(pageOf(validSpace)({ items: [], nextCursor: '' })).toBe(false)
  })
})
