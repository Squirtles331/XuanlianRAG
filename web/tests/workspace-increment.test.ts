import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useWorkspace } from '@/stores/modules/workspace'
import { deferred, failure, kb, message, other, page, response, session, sessionId, settings, space, trace } from './fixtures'

beforeEach(() => setActivePinia(createPinia()))
afterEach(() => vi.unstubAllGlobals())
async function setup() {
  const transport = vi.fn<typeof fetch>().mockResolvedValueOnce(response(page([space])))
  vi.stubGlobal('fetch', transport)
  const store = useWorkspace()
  await store.login('increment-fixture-only')
  store.context(kb, sessionId); store.space = { ...space }
  return { store, transport }
}

describe('KB-0211 G2 身份与作用域增量', () => {
  it('401 响应体未完成时即清全部业务态；体完成后只补安全 trace', async () => {
    const { store, transport } = await setup()
    store.messages = page([message]); store.sessions = page([session]); store.question = '草稿'
    store.settings = settings; store.draftTopK = '2'
    const body = deferred<unknown>(); const denied = failure('UNAUTHENTICATED', 401)
    vi.spyOn(denied, 'json').mockReturnValue(body.promise)
    transport.mockResolvedValueOnce(denied)
    const reading = store.loadDetail()
    await Promise.resolve(); await Promise.resolve()
    expect(store.authenticated).toBe(false)
    expect(store.kbId).toBe(''); expect(store.sessionId).toBe('')
    expect(store.messages.items).toEqual([]); expect(store.sessions.items).toEqual([])
    expect(store.spaces.items).toEqual([]); expect(store.settings).toBeNull()
    expect(store.question).toBe(''); expect(store.draftTopK).toBe(''); expect(store.pending).toBeNull()
    expect(Object.keys(store.busy)).toHaveLength(0)
    body.resolve({ code: 'UNAUTHENTICATED', message: 'ignored', data: null, traceId: trace })
    expect(await reading).toBe(false); expect(store.authError?.traceId).toBe(trace)
  })
  it('401 体延迟期间重新认证，旧体不清新身份或回填旧错误', async () => {
    const { store, transport } = await setup()
    const body = deferred<unknown>(); const denied = failure('UNAUTHENTICATED', 401)
    vi.spyOn(denied, 'json').mockReturnValue(body.promise)
    transport.mockResolvedValueOnce(denied)
    const reading = store.loadMessages(); await Promise.resolve(); await Promise.resolve()
    transport.mockResolvedValueOnce(response(page([])))
    expect(await store.login('new-increment-fixture-only')).toBe(true)
    body.resolve({ code: 'UNAUTHENTICATED', message: 'ignored', data: null, traceId: trace })
    expect(await reading).toBe(false); expect(store.authenticated).toBe(true)
    expect(store.authError).toBeNull(); expect(store.spacesLoaded).toBe(true)
  })
  it('旧请求 finally 不解除新上下文同通道的忙碌态', async () => {
    const { store, transport } = await setup()
    const old = deferred<Response>(); const current = deferred<Response>()
    transport.mockReturnValueOnce(old.promise).mockReturnValueOnce(current.promise)
    const before = store.loadDetail(); store.context(other)
    const after = store.loadDetail()
    old.resolve(response(space)); expect(await before).toBe(false)
    expect(store.busy.detail).toBe(true); expect(store.space).toBeNull()
    current.resolve(response({ ...space, kbId: other })); expect(await after).toBe(true)
    expect(store.space?.kbId).toBe(other); expect(store.busy.detail).toBe(false)
  })
  it('切会话丢弃旧消息；切库丢弃旧设置与草稿', async () => {
    const { store, transport } = await setup()
    const old = deferred<Response>(); transport.mockReturnValueOnce(old.promise)
    const reading = store.loadMessages(); store.context(kb, other)
    old.resolve(response(page([message]))); expect(await reading).toBe(false)
    expect(store.messages.items).toEqual([]); expect(store.sessionId).toBe(other)
    const settingsRead = deferred<Response>(); transport.mockReturnValueOnce(settingsRead.promise)
    const settingTask = store.loadSettings(); store.context(other)
    settingsRead.resolve(response(settings)); expect(await settingTask).toBe(false)
    expect(store.settings).toBeNull(); expect(store.draftTopK).toBe('')
  })
  it.each([['FORBIDDEN', 403], ['NOT_FOUND', 404]] as const)('%s 清失权设置草稿和业务内容', async (code, status) => {
    const { store, transport } = await setup()
    store.settings = settings; store.draftTopK = '2'; store.messages = page([message])
    transport.mockResolvedValueOnce(failure(code, status)); await store.loadSettings(true)
    expect(store.accessBlocked).toBe(true); expect(store.draftTopK).toBe('')
    expect(store.space).toBeNull(); expect(store.messages.items).toEqual([])
    expect(await store.saveSettings()).toBe(false)
  })
  it('PUT 403 仅撤配置权限；独立 GET 仍可展示已授权只读值', async () => {
    const { store, transport } = await setup()
    store.settings = settings; store.draftTopK = '2'
    transport.mockResolvedValueOnce(failure('FORBIDDEN', 403)).mockResolvedValueOnce(response(settings))
    expect(await store.saveSettings()).toBe(false)
    expect(store.draftTopK).toBe(''); expect(store.space?.canConfigure).toBe(false)
    expect(await store.loadSettings(true)).toBe(true); expect(store.settings).toEqual(settings)
    store.draftTopK = '3'; expect(await store.saveSettings()).toBe(false)
    expect(transport).toHaveBeenCalledTimes(3)
  })
})

describe('KB-0211 未知写入恢复增量', () => {
  it.each([page([]), page([message])])('历史成功不授予未提交证明 %#', async history => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504)).mockResolvedValueOnce(response(history))
    store.question = message.question; await store.ask(); await store.checkPendingHistory()
    expect(store.pending?.historyChecked).toBe(true)
    expect(store.pending?.notSubmittedConfirmed).toBe(false)
    expect(store.canRetryWrite(Date.now())).toBe(false)
    expect(await store.retryWrite(true)).toBe(false); expect(transport).toHaveBeenCalledTimes(3)
    expect(store.notice).toContain('不能独自确认')
  })
  it('创建会话未知结果同样保持待确认，无第二个 POST', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('REQUEST_IN_PROGRESS', 409)).mockResolvedValueOnce(response(page([])))
    expect(await store.createSession()).toBe(false); await store.checkPendingHistory()
    expect(await store.createSession()).toBe(false); expect(await store.retryWrite(true)).toBe(false)
    expect(transport.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1)
    expect(store.pending?.kind).toBe('session')
  })
  it('布尔声明不构成独立证明，编辑草稿不改原请求且不重发', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504)).mockResolvedValueOnce(response(page([])))
    store.question = message.question; await store.ask(); await store.checkPendingHistory()
    store.confirmPendingNotSubmitted(true); store.question = '新草稿不替换原正文'
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504))
    expect(await store.retryWrite(true)).toBe(false)
    expect(transport.mock.calls[3]).toBeUndefined()
    expect(transport.mock.calls[1]![1]!.body).toBe(JSON.stringify({ question: message.question }))
    expect(store.pending?.retries).toBe(0); expect(await store.retryWrite(true)).toBe(false)
  })
  it('结束恢复或切页返回不得用新键重发同一未知问题', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504))
    store.question = message.question; await store.ask(); store.dismissPending()
    expect(await store.ask()).toBe(false)
    store.context(other); store.context(kb, sessionId); store.space = { ...space }; store.question = message.question
    expect(await store.ask()).toBe(false); expect(transport).toHaveBeenCalledTimes(2)
    store.question = '明确的新问题'; expect(store.canAskQuestion).toBe(false)
    store.context(kb, other); store.space = { ...space }; store.question = '明确的新问题'
    expect(store.canAskQuestion).toBe(true)
  })
  it('会话创建未知时结束恢复不补建第二个会话', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('NETWORK_ERROR', 500))
    await store.createSession(); store.dismissPending()
    expect(await store.createSession()).toBe(false); expect(transport).toHaveBeenCalledTimes(2)
  })
  it('同键异参拒绝后即使勾选确认也禁止重放', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('IDEMPOTENCY_CONFLICT', 409)).mockResolvedValueOnce(response(page([])))
    store.question = message.question; await store.ask(); await store.checkPendingHistory(); store.confirmPendingNotSubmitted(true)
    expect(await store.retryWrite(true)).toBe(false); expect(transport).toHaveBeenCalledTimes(3)
  })
  it('NO_RESULTS 是服务端成功结果，不产生引用或错误', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(response({ ...message, resultStatus: 'NO_RESULTS', segments: [] }, 201))
    store.question = message.question; expect(await store.ask()).toBe(true)
    expect(store.messages.items[0]?.segments).toEqual([]); expect(store.errors.write).toBeUndefined()
    expect(store.pending).toBeNull()
  })
})

describe('KB-0211 设置回执与分页增量', () => {
  it('后续提问只有重新获权返回的历史和游标才能保留', async () => {
    const { store, transport } = await setup()
    const earlier = { ...message, messageId: trace, question: '先前问题' }
    store.messages = page([earlier], 'older-page')
    transport.mockResolvedValueOnce(response(message, 201)).mockResolvedValueOnce(response(page([message, earlier], 'older-page'))); store.question = message.question
    expect(await store.ask()).toBe(true)
    expect(store.messages.items).toEqual([message, earlier]); expect(store.messages.nextCursor).toBe('older-page')
  })
  it.each([
    [2, 2, 8, 3], [2, 2, 2, 3], [2, 7, 2, 2], [8, 2, 2, 2],
  ])('PUT %i/%i，GET %i/%i 不满足双重确认', async (putTopK, putRevision, getTopK, getRevision) => {
    const { store, transport } = await setup(); store.settings = settings; store.draftTopK = '2'
    transport.mockResolvedValueOnce(response({ ...settings, topK: putTopK, revision: putRevision }))
      .mockResolvedValueOnce(response({ ...settings, topK: getTopK, revision: getRevision }))
    expect(await store.saveSettings()).toBe(false); expect(store.draftTopK).toBe('2')
    expect(store.notice).not.toContain('已保存并回读确认')
    expect(transport.mock.calls[2]![1]!.method).toBe('GET')
  })
  it('回读成功后新问题显示实际 topK=2 与版本2快照', async () => {
    const { store, transport } = await setup(); store.settings = settings; store.draftTopK = '2'
    transport.mockResolvedValueOnce(response({ ...settings, topK: 2, revision: 2 }))
      .mockResolvedValueOnce(response({ ...settings, topK: 2, revision: 2 }))
      .mockResolvedValueOnce(response({ ...message, appliedTopK: 2, settingsRevision: 2 }, 201))
    expect(await store.saveSettings()).toBe(true); store.question = message.question
    expect(await store.ask()).toBe(true); expect(store.messages.items[0]).toMatchObject({ appliedTopK: 2, settingsRevision: 2 })
    expect(store.messages.items[0]!.segments.length).toBeLessThanOrEqual(2)
  })
  it.each(['0', '21', '1.5', '', '1e1'])('非法 topK %s 无 PUT', async value => {
    const { store, transport } = await setup(); store.settings = settings; store.draftTopK = value
    expect(await store.saveSettings()).toBe(false); expect(transport).toHaveBeenCalledTimes(1)
  })
  it('无配置权限或不可用库不发 PUT/POST', async () => {
    const { store, transport } = await setup(); store.settings = settings; store.draftTopK = '2'
    store.space = { ...space, canConfigure: false }; expect(await store.saveSettings()).toBe(false)
    store.space = { ...space, status: 'UNAVAILABLE', canAsk: false, canConfigure: false }
    expect(await store.saveSettings()).toBe(false); expect(await store.createSession()).toBe(false)
    store.question = '问题'; expect(await store.ask()).toBe(false); expect(transport).toHaveBeenCalledTimes(1)
  })
  it('三个列表按资源 ID 去重，保留服务端游标', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(response(page([space], 'next'))).mockResolvedValueOnce(response(page([space, { ...space, kbId: other }])))
    await store.loadSpaces(); await store.loadSpaces(true); expect(store.spaces.items).toHaveLength(2)
    transport.mockResolvedValueOnce(response(page([session], 'next'))).mockResolvedValueOnce(response(page([session])))
    await store.loadSessions(); await store.loadSessions(true); expect(store.sessions.items).toEqual([session])
    transport.mockResolvedValueOnce(response(page([message], 'next'))).mockResolvedValueOnce(response(page([message])))
    await store.loadMessages(); await store.loadMessages(true); expect(store.messages.items).toEqual([message])
    expect(store.messages.nextCursor).toBeNull()
  })
  it('同一身份资源的手动读取重试预算跨页面保留', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('UPSTREAM_UNAVAILABLE', 503)).mockResolvedValueOnce(failure('UPSTREAM_UNAVAILABLE', 503))
    await store.loadSessions(); await store.retryRead('sessions')
    store.context(other); store.context(kb)
    transport.mockResolvedValueOnce(failure('UPSTREAM_UNAVAILABLE', 503)); await store.loadSessions()
    expect(store.canRetryRead('sessions')).toBe(false); expect(await store.retryRead('sessions')).toBe(false)
    expect(transport).toHaveBeenCalledTimes(4)
  })
})
