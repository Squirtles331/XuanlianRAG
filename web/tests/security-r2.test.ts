import { createPinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useWorkspace } from '../src/stores/workspace'
import { flushPage, mountPage } from './mountHarness'
import { deferred, failure, kb, message, other, page, response, session, sessionId, settings, space, trace } from './fixtures'

afterEach(() => vi.unstubAllGlobals())
async function setup() {
  const pinia = createPinia()
  const transport = vi.fn<typeof fetch>().mockResolvedValueOnce(response(page([space])))
  vi.stubGlobal('fetch', transport)
  const store = useWorkspace(pinia); await store.login('security-r2-fixture-only')
  store.context(kb, sessionId); store.space = { ...space }
  return { store, transport, pinia }
}
type State = Awaited<ReturnType<typeof setup>>
async function unknown(state: State, kind: 'question' | 'session') {
  state.transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504))
  state.store.question = message.question
  expect(await (kind === 'question' ? state.store.ask() : state.store.createSession())).toBe(false)
}
async function reauthorize(state: State, id = sessionId, targetKb = kb) {
  state.store.context(targetKb, id)
  state.transport.mockResolvedValueOnce(response({ ...space, kbId: targetKb }))
  expect(await state.store.loadDetail()).toBe(true)
}
const postCount = (state: State) => state.transport.mock.calls.filter(call => call[1]?.method === 'POST').length

describe('R2 G6-03 未知保护与敏感内容清理解耦', () => {
  const cases = (['question', 'session'] as const).flatMap(kind =>
    (['messages', 'other-session', 'sessions', 'detail', 'settings', 'spaces', 'other-kb'] as const)
      .flatMap(read => ([403, 404] as const).map(status => ({ kind, read, status }))))
  it.each(cases)('$kind 未知后 $read $status 不解除原范围', async ({ kind, read, status }) => {
    const state = await setup(); const { store, transport } = state
    await unknown(state, kind); store.dismissPending()
    expect(store.question).toBe(''); expect(store.pending).toBeNull()
    if (read === 'other-session') await reauthorize(state, other)
    else if (read === 'other-kb') await reauthorize(state, other, other)
    transport.mockResolvedValueOnce(new Response('<not-json>', { status }))
    if (read === 'messages' || read === 'other-session' || read === 'other-kb') await store.loadMessages()
    else if (read === 'sessions') await store.loadSessions()
    else if (read === 'detail') await store.loadDetail()
    else if (read === 'settings') await store.loadSettings()
    else await store.loadSpaces()
    expect(store.accessBlocked).toBe(true); expect(store.question).toBe(''); expect(store.pending).toBeNull()
    expect(JSON.stringify(store.$state)).not.toContain(message.question)
    await reauthorize(state); store.question = message.question
    expect(kind === 'question' ? store.canAskQuestion : store.canCreateSession).toBe(false)
    expect(await (kind === 'question' ? store.ask() : store.createSession())).toBe(false)
    expect(postCount(state)).toBe(1)
  })
  it.each([403, 404])('不同会话 POST %i 只能解除它自己，原未知范围仍锁定', async status => {
    const state = await setup(); const { store, transport } = state
    await unknown(state, 'question'); await reauthorize(state, other)
    store.question = message.question
    transport.mockResolvedValueOnce(new Response('', { status })); expect(await store.ask()).toBe(false)
    await reauthorize(state, other); store.question = message.question
    expect(store.canAskQuestion).toBe(true)
    await reauthorize(state); store.question = message.question
    expect(store.canAskQuestion).toBe(false); expect(await store.ask()).toBe(false)
    expect(postCount(state)).toBe(2)
  })
  it.each([403, 404])('不同会话明确拒绝不解除同库未知创建 %i', async status => {
    const state = await setup(); const { store, transport } = state
    await unknown(state, 'session'); await reauthorize(state)
    store.question = message.question; transport.mockResolvedValueOnce(new Response('', { status })); await store.ask()
    await reauthorize(state); expect(store.canCreateSession).toBe(false)
    expect(await store.createSession()).toBe(false); expect(postCount(state)).toBe(2)
  })
  it.each([403, 404])('同库无关 PUT %i 不能解除未知 POST', async status => {
    const state = await setup(); const { store, transport } = state
    await unknown(state, 'question'); store.dismissPending(); store.settings = settings; store.draftTopK = '2'
    transport.mockResolvedValueOnce(new Response('', { status })); expect(await store.saveSettings()).toBe(false)
    await reauthorize(state); store.question = message.question
    expect(await store.ask()).toBe(false); expect(postCount(state)).toBe(1)
  })
  it.each(['question', 'session'] as const)('明确属于本次的拒绝可释放 $kind；重新授权后真实新写成功', async kind => {
    const state = await setup(); const { store, transport } = state
    store.question = message.question
    transport.mockResolvedValueOnce(failure('FORBIDDEN', 403))
    expect(await (kind === 'question' ? store.ask() : store.createSession())).toBe(false)
    expect(store.question).toBe(''); expect(store.pending).toBeNull()
    await reauthorize(state); store.question = message.question
    transport.mockResolvedValueOnce(response(kind === 'question' ? message : session, 201))
    expect(await (kind === 'question' ? store.ask() : store.createSession())).toBe(true)
    expect(postCount(state)).toBe(2)
    const keys = transport.mock.calls.filter(call => call[1]?.method === 'POST').map(call => (call[1]?.headers as Record<string, string>)['Idempotency-Key'])
    expect(keys[0]).not.toBe(keys[1])
  })
  it('在途 POST 被无关读取拒绝取消，迟到的拒绝也不能证明提交结果', async () => {
    const state = await setup(); const { store, transport } = state
    const waiting = deferred<Response>(); transport.mockReturnValueOnce(waiting.promise)
    store.question = message.question; const writing = store.ask()
    transport.mockResolvedValueOnce(new Response('', { status: 404 })); await store.loadDetail()
    expect(store.question).toBe(''); expect(store.pending).toBeNull()
    waiting.resolve(new Response('', { status: 403 })); expect(await writing).toBe(false)
    await reauthorize(state); store.question = message.question
    expect(await store.ask()).toBe(false); expect(postCount(state)).toBe(1)
  })
  it('离页取消在途写入后迟到成功不清锁、不回填；同范围改正文也不能绕过', async () => {
    const state = await setup(); const { store, transport } = state
    const waiting = deferred<Response>(); transport.mockReturnValueOnce(waiting.promise)
    store.question = message.question; const writing = store.ask()
    await reauthorize(state, other); waiting.resolve(response(message, 201)); expect(await writing).toBe(false)
    expect(store.messages.items).toEqual([]); expect(store.canAskQuestion).toBe(true)
    await reauthorize(state); store.question = '改变正文仍属于未知会话范围'
    expect(store.canAskQuestion).toBe(false); expect(await store.ask()).toBe(false); expect(postCount(state)).toBe(1)
  })
  it('其他范围成功不会清先前未知范围，恢复面板清原文并展示暂停原因', async () => {
    const state = await setup(); const { store, transport, pinia } = state
    await unknown(state, 'question'); await reauthorize(state, other)
    store.question = message.question
    transport.mockResolvedValueOnce(response({ ...message, sessionId: other }, 201)); expect(await store.ask()).toBe(true)
    transport.mockResolvedValueOnce(response(space)).mockResolvedValueOnce(response(page([])))
    const mounted = await mountPage('WorkspaceView', `/spaces/${kb}/chat?sessionId=${sessionId}`, pinia)
    try {
      expect(mounted.text()).toContain('当前会话暂停提交新问题')
      expect(mounted.nodes().find(item => item.tag === 'button' && item.text === '提交问题 →')?.props.disabled).toBe(true)
      expect(mounted.nodes().find(item => item.tag === 'textarea')?.props.disabled).toBe(true)
      expect(store.question).toBe(''); expect(store.pending).toBeNull(); expect(postCount(state)).toBe(2)
    } finally { mounted.unmount() }
  })
})

describe('R2 G6-02 列表分页拒绝即时清理', () => {
  it.each([403, 404])('拒绝 %i 后重新认证仅用新列表，旧分页迟到不可回填', async status => {
    const { store, transport } = await setup(); store.spaces = page([space], 'old-next')
    const waiting = deferred<Response>(); transport.mockReturnValueOnce(waiting.promise)
    const oldPage = store.loadSpaces(true)
    transport.mockResolvedValueOnce(new Response('', { status })); await store.loadDetail()
    expect(store.spaces).toEqual(page([])); expect(store.spacesLoaded).toBe(false)
    const authorized = { ...space, kbId: other, name: '重新授权的夹具库' }
    transport.mockResolvedValueOnce(response(page([authorized])))
    expect(await store.login('new-security-r2-fixture-only')).toBe(true)
    waiting.resolve(response(page([space], 'old-next-again'))); expect(await oldPage).toBe(false)
    expect(store.spaces).toEqual(page([authorized])); expect(store.spacesLoaded).toBe(true)
    expect(store.errors.spaces).toBeUndefined(); expect(store.accessBlocked).toBe(false)
  })
  it.each([403, 404])('列表分页 %i 慢体到达前清旧行/游标/加载标记/筛选计数', async status => {
    const { store, transport, pinia } = await setup()
    store.spaces = page([space], 'sensitive-next'); store.spacesLoaded = true
    const mounted = await mountPage('SpacesView', '/spaces', pinia)
    try {
      expect(mounted.text()).toContain('匹配 1 个')
      const body = deferred<unknown>(); const denied = new Response('', { status })
      vi.spyOn(denied, 'json').mockReturnValue(body.promise); transport.mockResolvedValueOnce(denied)
      const reading = store.loadSpaces(true); await flushPage()
      expect(store.spaces).toEqual(page([])); expect(store.spacesLoaded).toBe(false)
      expect(store.accessBlocked).toBe(true); expect(store.busy.spaces).toBe(false)
      expect(mounted.text()).not.toContain(space.name); expect(mounted.text()).not.toContain('匹配 1 个')
      expect(mounted.text()).toContain('当前已加载 0 个 · 匹配 0 个')
      expect(await store.loadSpaces(true)).toBe(false); expect(await store.retryRead('spaces')).toBe(false)
      body.resolve({ code: 'OK', data: null, traceId: trace }); expect(await reading).toBe(false)
      expect(store.errors.spaces).toMatchObject({ code: status === 403 ? 'FORBIDDEN' : 'NOT_FOUND', traceId: trace })
      expect(store.spaces.nextCursor).toBeNull()
    } finally { mounted.unmount() }
  })
  it.each([[403, ''], [404, '<html>denied</html>'], [403, '{broken'], [404, JSON.stringify({ code: 'UPSTREAM_TIMEOUT', traceId: trace })]] as const)('分页 %i 的空/畸形/冲突体不能留旧列表 %#', async (status, body) => {
    const { store, transport } = await setup(); store.spaces = page([space], 'next')
    transport.mockResolvedValueOnce(new Response(body, { status })); expect(await store.loadSpaces(true)).toBe(false)
    expect(store.spaces).toEqual(page([])); expect(store.spacesLoaded).toBe(false)
    expect(store.errors.spaces?.code).toBe(status === 403 ? 'FORBIDDEN' : 'NOT_FOUND')
  })
})
