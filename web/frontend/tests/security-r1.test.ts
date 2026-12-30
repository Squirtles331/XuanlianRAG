import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useWorkspace } from '@/stores/modules/workspace'
import { deferred, failure, kb, message, other, page, response, sessionId, settings, space, trace } from './fixtures'

beforeEach(() => setActivePinia(createPinia()))
afterEach(() => vi.unstubAllGlobals())
async function setup() {
  const transport = vi.fn<typeof fetch>().mockResolvedValueOnce(response(page([space])))
  vi.stubGlobal('fetch', transport)
  const store = useWorkspace(); await store.login('security-r1-fixture-only')
  store.context(kb, sessionId); store.space = { ...space }
  return { store, transport }
}

describe('R1 G6-01 当前授权消息集合', () => {
  it('新问答成功后必须重新读取历史，旧来源未返回即消失', async () => {
    const { store, transport } = await setup()
    const fresh = { ...message, messageId: trace, segments: [{ ...message.segments[0]!, text: '当前获权片段' }] }
    store.messages = page([message], 'previous-next')
    transport.mockResolvedValueOnce(response(fresh, 201)).mockResolvedValueOnce(response(page([fresh])))
    store.question = message.question; expect(await store.ask()).toBe(true)
    expect(store.messages.items).toEqual([fresh]); expect(store.messages.nextCursor).toBeNull()
    expect(JSON.stringify(store.messages)).not.toContain(message.segments[0]!.text)
    expect(transport.mock.calls.slice(1).map(call => call[1]?.method)).toEqual(['POST', 'GET'])
  })
  it('写入成功而授权回读失败，不用旧正文或最新写入回执替代当前授权页', async () => {
    const { store, transport } = await setup(); store.messages = page([message])
    transport.mockResolvedValueOnce(response({ ...message, messageId: trace }, 201)).mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504))
    store.question = message.question; expect(await store.ask()).toBe(true)
    expect(store.messages.items).toEqual([]); expect(store.errors.messages?.code).toBe('UPSTREAM_TIMEOUT')
    expect(store.pending).toBeNull(); expect(store.notice).toContain('历史重新核查失败')
  })
  it('翻页清除旧页引用；上一页也发真实 GET，不缓存原文回填', async () => {
    const { store, transport } = await setup()
    const earlier = { ...message, messageId: trace, segments: [] as typeof message.segments, resultStatus: 'NO_RESULTS' as const }
    transport.mockResolvedValueOnce(response(page([message], 'next-page')))
      .mockResolvedValueOnce(response(page([earlier])))
      .mockResolvedValueOnce(response(page([])))
    await store.loadMessages(); await store.loadMessages(true)
    expect(store.messages.items).toEqual([earlier]); expect(store.messageBack).toEqual([null])
    await store.previousMessages(); expect(store.messages.items).toEqual([])
    expect(store.messageBack).toEqual([])
    expect(transport.mock.calls[3]![0]).not.toContain('cursor=')
  })
  it('翻页在途先清旧内容，下一页503不恢复旧来源', async () => {
    const { store, transport } = await setup(); store.messages = page([message], 'next-page')
    const waiting = deferred<Response>(); transport.mockReturnValueOnce(waiting.promise)
    const task = store.loadMessages(true)
    expect(store.messages.items).toEqual([])
    waiting.resolve(failure('UPSTREAM_UNAVAILABLE', 503)); expect(await task).toBe(false)
    expect(store.messages.items).toEqual([]); expect(store.messages.nextCursor).toBeNull()
  })
})

describe('R1-B02/G6-02 拒绝状态优先于不可信正文', () => {
  it.each([403, 404])('HTTP %i 慢体到达前即清受影响内容与原问题', async status => {
    const { store, transport } = await setup(); store.messages = page([message]); store.question = message.question
    const body = deferred<unknown>(); const denied = new Response('', { status })
    vi.spyOn(denied, 'json').mockReturnValue(body.promise); transport.mockResolvedValueOnce(denied)
    const task = store.ask(); await Promise.resolve(); await Promise.resolve()
    expect(store.accessBlocked).toBe(true); expect(store.space).toBeNull()
    expect(store.question).toBe(''); expect(store.pending).toBeNull(); expect(store.messages.items).toEqual([])
    body.resolve({ code: 'OK', data: null, traceId: trace }); expect(await task).toBe(false)
    expect(store.errors.write).toMatchObject({ code: status === 403 ? 'FORBIDDEN' : 'NOT_FOUND', traceId: trace })
  })
  it.each([
    [403, ''], [404, ''], [403, '<html>denied</html>'], [404, '{broken'],
    [403, JSON.stringify({ code: 'OK', data: {}, traceId: 'unsafe' })],
    [404, JSON.stringify({ code: 'UPSTREAM_TIMEOUT', data: null, traceId: trace })],
  ] as const)('HTTP %i 的空/非JSON/冲突体安全失效 %#', async (status, body) => {
    const { store, transport } = await setup(); store.messages = page([message]); store.settings = settings; store.draftTopK = '2'
    transport.mockResolvedValueOnce(new Response(body, { status })); await store.loadSessions()
    expect(store.accessBlocked).toBe(true); expect(store.space).toBeNull()
    expect(store.messages.items).toEqual([]); expect(store.settings).toBeNull(); expect(store.draftTopK).toBe('')
    expect(store.errors.sessions?.code).toBe(status === 403 ? 'FORBIDDEN' : 'NOT_FOUND')
    expect(store.errors.sessions?.traceId).not.toBe('unsafe')
  })
  it('畸形 PUT403 仅撤配置，独立 GET 可显示重新授权的只读值', async () => {
    const { store, transport } = await setup(); store.settings = settings; store.draftTopK = '2'
    transport.mockResolvedValueOnce(new Response('denied', { status: 403 })).mockResolvedValueOnce(response(settings))
    expect(await store.saveSettings()).toBe(false); expect(store.space?.canConfigure).toBe(false)
    expect(store.draftTopK).toBe(''); expect(store.accessBlocked).toBe(false)
    expect(await store.loadSettings()).toBe(true); expect(store.settings).toEqual(settings)
    store.draftTopK = '3'; expect(await store.saveSettings()).toBe(false)
  })
  it('旧403迟到不清新身份；旧拒绝体迟到不回填新错误', async () => {
    const { store, transport } = await setup(); const waiting = deferred<Response>()
    transport.mockReturnValueOnce(waiting.promise).mockResolvedValueOnce(response(page([space])))
    const before = store.loadMessages(); await store.login('new-security-r1-fixture-only')
    waiting.resolve(new Response('denied', { status: 403 })); expect(await before).toBe(false)
    expect(store.authenticated).toBe(true); expect(store.accessBlocked).toBe(false); expect(store.spaces.items).toEqual([space])
  })
  it('拒绝慢体完成前切库，不能以旧trace污染新资源', async () => {
    const { store, transport } = await setup(); const body = deferred<unknown>(); const denied = new Response('', { status: 404 })
    vi.spyOn(denied, 'json').mockReturnValue(body.promise); transport.mockResolvedValueOnce(denied)
    const before = store.loadMessages(); await Promise.resolve(); await Promise.resolve(); store.context(other)
    body.resolve({ code: 'NOT_FOUND', data: null, traceId: trace }); expect(await before).toBe(false)
    expect(store.errors.messages).toBeUndefined(); expect(store.accessBlocked).toBe(false); expect(store.kbId).toBe(other)
  })
})

describe('R1-H01/G6-03 明确拒绝与未知结果分开', () => {
  it.each([403, 404])('明确 %i 清原问题和未知锁，重新独立获权后可发新意图', async status => {
    const { store, transport } = await setup(); store.question = message.question
    transport.mockResolvedValueOnce(new Response('', { status })); await store.ask()
    expect(store.question).toBe(''); expect(store.pending).toBeNull()
    store.context(kb, sessionId); transport.mockResolvedValueOnce(response(space)); await store.loadDetail()
    store.question = message.question; expect(store.canAskQuestion).toBe(true)
    transport.mockResolvedValueOnce(response(message, 201)); expect(await store.ask()).toBe(true)
  })
  it('已结束的未知原文在读拒绝时清理，但重新获权不能解除未知写入保护', async () => {
    const { store, transport } = await setup(); store.question = message.question
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504)); await store.ask(); store.dismissPending()
    transport.mockResolvedValueOnce(failure('NOT_FOUND', 404)); await store.loadSessions()
    store.context(kb, sessionId); store.space = { ...space }; store.question = message.question
    expect(store.canAskQuestion).toBe(false)
    expect(await store.ask()).toBe(false)
    expect(transport.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1)
  })
  it('空历史、布尔声明、修改公开pending均不能伪造独立证明', async () => {
    const { store, transport } = await setup(); store.question = message.question
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504)).mockResolvedValueOnce(response(page([])))
    await store.ask(); await store.checkPendingHistory(); store.confirmPendingNotSubmitted(true)
    if (store.pending) store.pending.notSubmittedConfirmed = true
    expect(store.canRetryWrite(Date.now())).toBe(false); expect(await store.retryWrite(true)).toBe(false)
    expect(transport.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1)
    expect(store.pending?.retries).toBe(0)
  })
  it('真正未知写入跨页仍锁定，退出重新认证清全部本地意图', async () => {
    const { store, transport } = await setup(); store.question = message.question
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504)); await store.ask(); store.dismissPending()
    store.context(kb, sessionId); store.space = { ...space }; store.question = message.question
    expect(store.canAskQuestion).toBe(false); store.logout()
    transport.mockResolvedValueOnce(response(page([space]))); await store.login('new-security-r1-fixture-only')
    store.context(kb, sessionId); store.space = { ...space }; store.question = message.question
    expect(store.canAskQuestion).toBe(true)
  })
})

describe('R1-B04 原游标和次数限制', () => {
  it('消息页失败后仅可同游标手动一次，普通分页不能绕过', async () => {
    const { store, transport } = await setup(); store.messages = page([message], 'next&scoped')
    transport.mockResolvedValueOnce(failure('UPSTREAM_UNAVAILABLE', 503)).mockResolvedValueOnce(failure('UPSTREAM_UNAVAILABLE', 503))
    await store.loadMessages(true); expect(await store.loadMessages(true)).toBe(false)
    await store.retryRead('messages'); expect(await store.retryRead('messages')).toBe(false)
    expect(transport.mock.calls[1]![0]).toBe(transport.mock.calls[2]![0])
    expect(String(transport.mock.calls[2]![0])).toContain('cursor=next%26scoped')
    expect(transport).toHaveBeenCalledTimes(3)
  })
  it.each(['spaces', 'sessions'] as const)('%s分页失败重试不偷换首页或绕过预算', async channel => {
    const { store, transport } = await setup()
    if (channel === 'spaces') store.spaces = page([space], 'next')
    else store.sessions = page([], 'next')
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504)).mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504))
    const load = channel === 'spaces' ? store.loadSpaces : store.loadSessions
    await load(true); expect(await load(true)).toBe(false); await store.retryRead(channel)
    expect(await store.retryRead(channel)).toBe(false)
    expect(transport.mock.calls[1]![0]).toBe(transport.mock.calls[2]![0]); expect(transport).toHaveBeenCalledTimes(3)
  })
})
