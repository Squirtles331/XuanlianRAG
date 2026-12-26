import { afterEach, describe, expect, it, vi } from 'vitest'
import { createClient } from '../src/api/client'
import { deferred, failure, kb, message, page, response, sessionId, space, trace } from './fixtures'

afterEach(() => vi.useRealTimers())
describe('同源请求层', () => {
  it('只发送浏览器凭据和白名单业务字段，禁缓存、cookie、重定向', async () => {
    const transport = vi.fn<typeof fetch>().mockResolvedValue(response(message, 201))
    const client = createClient(vi.fn(), transport)
    client.authenticate('isolated-test-only')
    await client.ask(kb, sessionId, '冷却检查', trace)
    const [url, init] = transport.mock.calls[0]!
    expect(url).toBe(`/api/v1/kb/knowledge-spaces/${kb}/sessions/${sessionId}/messages`)
    expect(init).toMatchObject({ method: 'POST', credentials: 'omit', cache: 'no-store', redirect: 'error', mode: 'same-origin', body: '{"question":"冷却检查"}' })
    expect(Object.keys(init!.headers!)).toEqual(['Authorization', 'Accept', 'Content-Type', 'Idempotency-Key'])
    expect(transport).toHaveBeenCalledTimes(1)
  })
  it('401 清凭据且后续请求不能继续访问', async () => {
    const unauthorized = vi.fn()
    const transport = vi.fn<typeof fetch>().mockResolvedValue(failure('UNAUTHENTICATED', 401))
    const client = createClient(unauthorized, transport); client.authenticate('test-only')
    await expect(client.spaces()).rejects.toMatchObject({ code: 'UNAUTHENTICATED' })
    await expect(client.spaces()).rejects.toMatchObject({ code: 'UNAUTHENTICATED' })
    expect(transport).toHaveBeenCalledTimes(1); expect(unauthorized).toHaveBeenCalledTimes(1)
  })
  it('401 只保留验证通过的 UUID trace，忽略响应原始文案', async () => {
    const unauthorized = vi.fn()
    const client = createClient(unauthorized, vi.fn<typeof fetch>().mockResolvedValue(failure('UNAUTHENTICATED', 401)))
    client.authenticate('fixture-only')
    await expect(client.spaces()).rejects.toMatchObject({ code: 'UNAUTHENTICATED', traceId: trace })
    expect(unauthorized.mock.calls[0]![0].message).not.toContain('服务端不可信文本')
    expect(unauthorized.mock.calls[0]![0].traceId).toBe(trace)
  })
  it.each(['not-json', JSON.stringify({ code: 'UNAUTHENTICATED', message: 'unsafe', data: null, traceId: 'unsafe-trace' })])('无效 401 体仍清身份，不回显未校验 trace %#', async body => {
    const unauthorized = vi.fn()
    const client = createClient(unauthorized, vi.fn<typeof fetch>().mockResolvedValue(new Response(body, { status: 401 })))
    client.authenticate('fixture-only')
    await expect(client.spaces()).rejects.toMatchObject({ code: 'UNAUTHENTICATED', traceId: '' })
    expect(unauthorized).toHaveBeenCalledTimes(1)
    await expect(client.spaces()).rejects.toMatchObject({ code: 'UNAUTHENTICATED' })
  })
  it('读取旧 401 响应体期间换身份，不得清除新身份', async () => {
    const body = deferred<unknown>(); const denied = failure('UNAUTHENTICATED', 401)
    vi.spyOn(denied, 'json').mockReturnValue(body.promise)
    const unauthorized = vi.fn()
    const transport = vi.fn<typeof fetch>().mockResolvedValueOnce(denied).mockResolvedValueOnce(response(page([space])))
    const client = createClient(unauthorized, transport); client.authenticate('fixture-one')
    const first = client.spaces(); const assertion = expect(first).rejects.toMatchObject({ name: 'AbortError' })
    await Promise.resolve(); client.authenticate('fixture-two')
    body.resolve({ code: 'UNAUTHENTICATED', message: 'ignored', data: null, traceId: trace })
    await assertion; expect(unauthorized).not.toHaveBeenCalled()
    expect((await client.spaces()).data.items).toEqual([space])
  })
  it('旧身份迟到的 401 不退出新身份', async () => {
    const waiting = deferred<Response>(); const unauthorized = vi.fn()
    const transport = vi.fn<typeof fetch>().mockReturnValueOnce(waiting.promise).mockResolvedValueOnce(response(page([space])))
    const client = createClient(unauthorized, transport); client.authenticate('test-one')
    const first = client.spaces(); const assertion = expect(first).rejects.toMatchObject({ name: 'AbortError' })
    client.authenticate('test-two'); waiting.resolve(failure('UNAUTHENTICATED', 401))
    await assertion
    expect((await client.spaces()).data.items).toHaveLength(1); expect(unauthorized).not.toHaveBeenCalled()
  })
  it('8 秒到期中止且不自动重试', async () => {
    vi.useFakeTimers()
    const transport = vi.fn<typeof fetch>().mockImplementation((_url, init) => new Promise((_resolve, reject) => {
      init?.signal?.addEventListener('abort', () => reject(new DOMException('测试取消', 'AbortError')))
    }))
    const client = createClient(vi.fn(), transport); client.authenticate('test-only')
    const promise = client.spaces(); const assertion = expect(promise).rejects.toMatchObject({ code: 'UPSTREAM_TIMEOUT' })
    await vi.advanceTimersByTimeAsync(8000); await assertion
    expect(transport).toHaveBeenCalledTimes(1)
  })
  it('错误正文不回显，保留安全追踪及 Retry-After', async () => {
    const client = createClient(vi.fn(), vi.fn<typeof fetch>().mockResolvedValue(failure('CAPACITY_LIMIT', 429, { 'Retry-After': '10' })))
    client.authenticate('test-only')
    const before = Date.now()
    await expect(client.spaces()).rejects.toMatchObject({ code: 'CAPACITY_LIMIT', traceId: trace, retryAt: expect.any(Number) })
    expect(before).toBeLessThanOrEqual(Date.now())
  })
  it('成功 HTTP 携带错误来源或其他库数据时拒绝渲染', async () => {
    const client = createClient(vi.fn(), vi.fn<typeof fetch>().mockResolvedValue(response({ ...message, segments: [{ text: '无来源' }] }, 201)))
    client.authenticate('test-only')
    await expect(client.ask(kb, sessionId, '测试', trace)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' })
  })
  it('保留游标并编码，不把游标变成额外查询参数', async () => {
    const transport = vi.fn<typeof fetch>().mockResolvedValue(response(page([])))
    const client = createClient(vi.fn(), transport); client.authenticate('test-only')
    await client.spaces('a&tenant=other')
    expect(transport.mock.calls[0]![0]).toBe('/api/v1/kb/knowledge-spaces?limit=20&cursor=a%26tenant%3Dother')
  })
})
