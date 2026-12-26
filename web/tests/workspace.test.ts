import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useWorkspace } from '../src/stores/workspace'
import { ApiError } from '../src/api/client'
import { deferred, failure, kb, message, other, page, response, session, sessionId, settings, space } from './fixtures'

beforeEach(() => setActivePinia(createPinia()))
afterEach(() => vi.unstubAllGlobals())
async function setup() {
  const transport = vi.fn<typeof fetch>().mockResolvedValueOnce(response(page([space])))
  vi.stubGlobal('fetch', transport)
  const store = useWorkspace(); await store.login('isolated-test-only')
  store.context(kb, sessionId); store.space = { ...space }
  return { store, transport }
}
describe('真实接口状态编排（隔离夹具）', () => {
  it('空列表 200 认证成功，退出清除所有页面及凭据', async () => {
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValue(response(page([]))))
    const store = useWorkspace()
    expect(await store.login('isolated-test-only')).toBe(true)
    expect(store.authenticated).toBe(true)
    store.question = '不可残留'; store.logout()
    expect(store.authenticated).toBe(false); expect(store.question).toBe(''); expect(store.spaces.items).toEqual([])
    expect(JSON.stringify(store.$state)).not.toContain('isolated-test-only')
  })
  it('切库时迟到数据不能回填新库', async () => {
    const { store, transport } = await setup(); const waiting = deferred<Response>()
    transport.mockReturnValueOnce(waiting.promise)
    const task = store.loadMessages(); store.context(other)
    waiting.resolve(response(page([message])))
    expect(await task).toBe(false); expect(store.kbId).toBe(other); expect(store.messages.items).toEqual([])
  })
  it('切身份时清除草稿、引用载体、设置和挂起写入', async () => {
    const { store, transport } = await setup()
    store.messages = page([message]); store.settings = settings; store.draftTopK = '3'; store.question = '旧问题'
    transport.mockResolvedValueOnce(response(page([])))
    await store.login('different-test-only')
    expect(store.messages.items).toEqual([]); expect(store.settings).toBeNull(); expect(store.question).toBe(''); expect(store.draftTopK).toBe('')
  })
  it('空白和超限问题不触发请求，成功仅渲染服务端完整记录', async () => {
    const { store, transport } = await setup()
    store.question = '  '; expect(await store.ask()).toBe(false)
    store.question = '😀'.repeat(2001); expect(await store.ask()).toBe(false)
    expect(transport).toHaveBeenCalledTimes(1)
    transport.mockResolvedValueOnce(response(message, 201)); store.question = ' 冷却检查 '
    expect(await store.ask()).toBe(true); expect(store.messages.items).toEqual([message]); expect(store.pending).toBeNull()
  })
  it('并发重复提交被阻止', async () => {
    const { store, transport } = await setup(); const waiting = deferred<Response>()
    transport.mockReturnValueOnce(waiting.promise); store.question = '冷却检查'
    const task = store.ask(); expect(await store.ask()).toBe(false)
    waiting.resolve(response(message, 201)); await task
    expect(transport).toHaveBeenCalledTimes(2)
  })
  it('超时无伪历史；核查后没有独立证明仍禁止重发', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504)); store.question = '冷却检查'
    expect(await store.ask()).toBe(false); expect(store.messages.items).toEqual([])
    expect(await store.retryWrite(true)).toBe(false)
    transport.mockResolvedValueOnce(response(page([]))); await store.checkPendingHistory(); store.confirmPendingNotSubmitted(true)
    expect(await store.retryWrite(false)).toBe(false)
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504)); await store.retryWrite(true)
    expect(transport.mock.calls[3]).toBeUndefined()
    expect(transport.mock.calls[1]![1]!.body).toBe('{"question":"冷却检查"}')
    expect(store.pending?.retries).toBe(0); expect(await store.retryWrite(true)).toBe(false)
  })
  it('创建会话使用空 body 和新幂等键，失败不伪造会话', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(response(session, 201))
    expect(await store.createSession()).toBe(true)
    expect(store.sessions.items).toEqual([session]); expect(transport.mock.calls[1]![1]!.body).toBe('{}')
  })
  it('设置 PUT 后 GET 确认，展示实际版本', async () => {
    const { store, transport } = await setup()
    store.settings = settings; store.draftTopK = '2'
    transport.mockResolvedValueOnce(response({ ...settings, topK: 2, revision: 2 })).mockResolvedValueOnce(response({ ...settings, topK: 2, revision: 2 }))
    expect(await store.saveSettings()).toBe(true)
    expect(store.settings).toEqual({ ...settings, topK: 2, revision: 2 }); expect(store.notice).toContain('回读确认')
    expect(transport.mock.calls[1]![1]!.body).toBe('{"topK":2,"expectedRevision":1}')
    expect(transport.mock.calls[2]![1]!.method).toBe('GET')
  })
  it('版本冲突保留草稿并锁住保存，用户重读后才可再次决定', async () => {
    const { store, transport } = await setup(); store.settings = settings; store.draftTopK = '2'
    transport.mockResolvedValueOnce(failure('REVISION_CONFLICT', 409))
    expect(await store.saveSettings()).toBe(false); expect(store.draftTopK).toBe('2'); expect(store.settingsNeedsRead).toBe(true)
    expect(await store.saveSettings()).toBe(false); expect(transport).toHaveBeenCalledTimes(2)
    transport.mockResolvedValueOnce(response({ ...settings, topK: 8, revision: 2 })); await store.loadSettings(true)
    expect(store.draftTopK).toBe('2'); expect(store.settings?.topK).toBe(8); expect(store.settingsNeedsRead).toBe(false)
  })
  it('保存回读失败只能标待确认，不宣称生效', async () => {
    const { store, transport } = await setup(); store.settings = settings; store.draftTopK = '2'
    transport.mockResolvedValueOnce(response({ ...settings, topK: 2, revision: 2 })).mockResolvedValueOnce(failure('UPSTREAM_UNAVAILABLE', 503))
    expect(await store.saveSettings()).toBe(false); expect(store.settingsNeedsRead).toBe(true); expect(store.notice).toContain('待确认')
    expect(await store.saveSettings()).toBe(false)
  })
  it('无权限历史不能残留先前正文', async () => {
    const { store, transport } = await setup(); store.messages = page([message])
    transport.mockResolvedValueOnce(failure('FORBIDDEN', 403)); await store.loadMessages()
    expect(store.messages.items).toEqual([]); expect(store.errors.messages?.code).toBe('FORBIDDEN')
  })
  it('读取历史时不允许新提问，避免旧页覆盖新结果', async () => {
    const { store, transport } = await setup(); const waiting = deferred<Response>()
    transport.mockReturnValueOnce(waiting.promise)
    const reading = store.loadMessages(); store.question = '冷却检查'
    expect(await store.ask()).toBe(false)
    waiting.resolve(response(page([message]))); await reading
    expect(transport).toHaveBeenCalledTimes(2)
  })
  it('429 必须等待 Retry-After，且容量满而无等待值不能重放', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('CAPACITY_LIMIT', 429, { 'Retry-After': '60' })); store.question = '冷却检查'
    await store.ask(); transport.mockResolvedValueOnce(response(page([]))); await store.checkPendingHistory(); store.confirmPendingNotSubmitted(true)
    expect(store.canRetryWrite(Date.now())).toBe(false)
    expect(store.canRetryWrite(Date.now() + 61000)).toBe(false)
    store.errors.write = new ApiError('CAPACITY_LIMIT')
    expect(store.canRetryWrite(Date.now() + 61000)).toBe(false)
  })
  it('GET 最多手动重试一次，无权错误不得重试', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504)).mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504))
    await store.loadSessions(); await store.retryRead('sessions')
    expect(await store.retryRead('sessions')).toBe(false); expect(transport).toHaveBeenCalledTimes(3)
    transport.mockResolvedValueOnce(failure('FORBIDDEN', 403)); await store.loadMessages()
    expect(await store.retryRead('messages')).toBe(false); expect(transport).toHaveBeenCalledTimes(4)
  })
  it('列表后续页采用服务端游标，未读完时不臆造总数', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(response(page([space], 'second'))).mockResolvedValueOnce(response(page([{ ...space, kbId: other }])))
    await store.loadSpaces(); await store.loadSpaces(true)
    expect(store.spaces.items.map(item => item.kbId)).toEqual([kb, other]); expect(store.spaces.nextCursor).toBeNull()
    expect(await store.loadSpaces(true)).toBe(false); expect(transport).toHaveBeenCalledTimes(3)
  })
  it('设置超时需重读，保留草稿，不盲目重复 PUT', async () => {
    const { store, transport } = await setup(); store.settings = settings; store.draftTopK = '20'
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504))
    await store.saveSettings(); expect(await store.saveSettings()).toBe(false)
    expect(store.draftTopK).toBe('20'); expect(store.settingsNeedsRead).toBe(true); expect(transport).toHaveBeenCalledTimes(2)
  })
})
