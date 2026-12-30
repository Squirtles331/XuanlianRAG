import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useWorkspace } from '@/stores/modules/workspace'
import { deferred, failure, kb, message, page, response, sessionId, settings, space, trace } from './fixtures'

beforeEach(() => setActivePinia(createPinia()))
afterEach(() => vi.unstubAllGlobals())
async function setup() {
  const transport = vi.fn<typeof fetch>().mockResolvedValueOnce(response(page([space])))
  vi.stubGlobal('fetch', transport)
  const store = useWorkspace()
  await store.login('review-r1-fixture-only')
  store.context(kb, sessionId); store.space = { ...space }
  return { store, transport }
}

describe('KB-0130 同一轮 R1 · A17 复现场景', () => {
  it('B2：历史 504 后成功提问必须撤掉旧历史错误', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504)).mockResolvedValueOnce(response(message, 201))
    await store.loadMessages(); store.question = message.question
    expect(await store.ask()).toBe(true)
    expect(store.messages.items).toEqual([message])
    expect(store.errors.messages).toBeUndefined()
  })
  it('B2：核查后再次刷新尚未完成，不接受同键重试且不消耗次数', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504)).mockResolvedValueOnce(response(page([])))
    store.question = message.question; await store.ask(); await store.checkPendingHistory(); store.confirmPendingNotSubmitted(true)
    const waiting = deferred<Response>()
    transport.mockReturnValueOnce(waiting.promise).mockResolvedValueOnce(response(message, 201))
    const reading = store.loadMessages()
    const available = store.canRetryWrite(Date.now())
    const accepted = await store.retryWrite(true)
    waiting.resolve(response(page([]))); await reading
    expect(available).toBe(false); expect(accepted).toBe(false)
    expect(store.pending?.retries).toBe(0)
    expect(await store.retryWrite(true)).toBe(false)
    expect(store.messages.items).toEqual([])
    expect(transport.mock.calls[4]).toBeUndefined()
    expect(transport.mock.calls[1]![1]!.body).toBe(JSON.stringify({ question: message.question }))
    expect(await store.retryWrite(true)).toBe(false)
  })
  it('H1：401 经页面卸载仍保留安全提示和已校验 trace', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('UNAUTHENTICATED', 401))
    await store.loadMessages(); store.context()
    expect(store.authenticated).toBe(false)
    expect(store.authError).toMatchObject({ code: 'UNAUTHENTICATED', traceId: trace })
    expect(JSON.stringify(store.$state)).not.toContain('review-r1-fixture-only')
  })
  it.each([['FORBIDDEN', 403], ['NOT_FOUND', 404]] as const)('H1：历史 %s 后清除失效会话并禁止提问/恢复', async (code, status) => {
    const { store, transport } = await setup()
    store.messages = page([message]); store.question = message.question
    transport.mockResolvedValueOnce(failure(code, status)); await store.loadMessages()
    expect(store.sessionId).toBe(''); expect(store.messages.items).toEqual([])
    expect(await store.ask()).toBe(false); expect(await store.createSession()).toBe(false)
    expect(await store.retryWrite(true)).toBe(false); expect(await store.retryRead('messages')).toBe(false)
    expect(transport).toHaveBeenCalledTimes(2)
  })
  it('H2：保存确认后重读 503，不得保留旧生效提示', async () => {
    const { store, transport } = await setup()
    store.settings = settings; store.draftTopK = '2'
    transport.mockResolvedValueOnce(response({ ...settings, topK: 2, revision: 2 }))
      .mockResolvedValueOnce(response({ ...settings, topK: 2, revision: 2 }))
      .mockResolvedValueOnce(failure('UPSTREAM_UNAVAILABLE', 503))
    await store.saveSettings(); expect(store.notice).toContain('回读确认')
    await store.loadSettings(true)
    expect(store.settings).toBeNull(); expect(store.settingsNeedsRead).toBe(true)
    expect(store.draftTopK).toBe('2'); expect(store.notice).not.toContain('后续该知识库检索将读取此设置')
    expect(store.notice).toContain('未确认')
  })
  it('B2：新意图写入进行中，历史刷新不能发出或覆盖写结果', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504)).mockResolvedValueOnce(response(page([])))
    store.context(kb, trace); store.space = { ...space }
    store.question = message.question; await store.ask(); await store.checkPendingHistory(); store.confirmPendingNotSubmitted(true)
    store.dismissPending(); store.context(kb, sessionId); store.space = { ...space }; store.question = '新的独立问题'
    const waiting = deferred<Response>(); transport.mockReturnValueOnce(waiting.promise)
    const writing = store.ask()
    const refreshed = await store.loadMessages()
    waiting.resolve(response(message, 201)); await writing
    expect(refreshed).toBe(false); expect(transport).toHaveBeenCalledTimes(4)
    expect(store.messages.items).toEqual([message]); expect(store.errors.messages).toBeUndefined()
  })
  it('H1：权限失败撤销同页旧请求，迟到历史不得恢复正文', async () => {
    const { store, transport } = await setup(); const waiting = deferred<Response>()
    transport.mockReturnValueOnce(waiting.promise).mockResolvedValueOnce(failure('FORBIDDEN', 403))
    const reading = store.loadMessages(); await store.loadSessions()
    waiting.resolve(response(page([message]))); expect(await reading).toBe(false)
    expect(store.accessBlocked).toBe(true); expect(store.sessionId).toBe('')
    expect(store.messages.items).toEqual([]); expect(store.canAskQuestion).toBe(false)
    expect(store.canCreateSession).toBe(false); expect(store.busy.messages).toBe(false)
  })
  it('H1：新身份认证主动清除旧认证提示及全部旧页面状态', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('UNAUTHENTICATED', 401)); await store.loadMessages(); store.context()
    expect(store.authError?.traceId).toBe(trace)
    transport.mockResolvedValueOnce(response(page([])))
    expect(await store.login('another-r1-fixture-only')).toBe(true)
    expect(store.authError).toBeNull(); expect(store.messages.items).toEqual([])
    expect(store.sessionId).toBe(''); expect(store.settings).toBeNull(); expect(store.question).toBe('')
  })
  it('H1：旧登录响应迟到不能清掉新身份的凭据', async () => {
    const { store, transport } = await setup(); const waiting = deferred<Response>()
    transport.mockReturnValueOnce(waiting.promise).mockResolvedValueOnce(response(page([])))
    const oldLogin = store.login('old-r1-fixture-only')
    expect(await store.login('new-r1-fixture-only')).toBe(true)
    waiting.resolve(failure('UNAUTHENTICATED', 401)); expect(await oldLogin).toBe(false)
    transport.mockResolvedValueOnce(response(page([space])))
    expect(await store.loadSpaces()).toBe(true); expect(store.authenticated).toBe(true)
    expect(store.authError).toBeNull(); expect(store.spaces.items).toEqual([space])
  })
  it('H2：外部修改后重读以当前版本提示，保留本页草稿且无自动 PUT', async () => {
    const { store, transport } = await setup()
    store.settings = settings; store.draftTopK = '2'; store.notice = '旧成功确认'
    transport.mockResolvedValueOnce(response({ ...settings, topK: 8, revision: 4 }))
    await store.loadSettings(true)
    expect(store.notice).toContain('Top K 8'); expect(store.notice).toContain('设置版本 4')
    expect(store.notice).not.toContain('旧成功'); expect(store.draftTopK).toBe('2')
    expect(store.settingsNeedsRead).toBe(false); expect(transport.mock.calls[1]![1]!.method).toBe('GET')
    expect(transport).toHaveBeenCalledTimes(2)
  })
  it('H2：冲突后成功重读只解除待确认，不自动覆盖草稿或写入', async () => {
    const { store, transport } = await setup(); store.settings = settings; store.draftTopK = '2'
    transport.mockResolvedValueOnce(failure('REVISION_CONFLICT', 409)).mockResolvedValueOnce(response({ ...settings, topK: 9, revision: 2 }))
    await store.saveSettings(); expect(store.settingsNeedsRead).toBe(true)
    await store.loadSettings(true)
    expect(store.errors.settings).toBeUndefined(); expect(store.settingsNeedsRead).toBe(false)
    expect(store.draftTopK).toBe('2'); expect(store.settings?.topK).toBe(9)
    expect(store.notice).toContain('设置版本 2'); expect(store.notice).toContain('草稿已保留')
    expect(transport).toHaveBeenCalledTimes(3)
  })
  it('H2：重新读取开始即撤掉旧确认，失败保留未保存草稿', async () => {
    const { store, transport } = await setup(); const waiting = deferred<Response>()
    store.settings = settings; store.draftTopK = '3'; store.notice = '已保存并回读确认；后续该知识库检索将读取此设置。'
    transport.mockReturnValueOnce(waiting.promise)
    const reading = store.loadSettings(true)
    expect(store.notice).toBe(''); expect(store.settings).toBeNull(); expect(store.settingsNeedsRead).toBe(true)
    waiting.resolve(failure('UPSTREAM_UNAVAILABLE', 503)); await reading
    expect(store.draftTopK).toBe('3'); expect(store.notice).toContain('未确认')
    expect(await store.saveSettings()).toBe(false)
  })
})
