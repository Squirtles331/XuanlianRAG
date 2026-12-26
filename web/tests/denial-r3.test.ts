import { createPinia, disposePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../src/api/client'
import { useWorkspace } from '../src/stores/workspace'
import { createWriteFingerprint } from '../src/stores/writeFingerprint'
import { flushPage, invoke, mountPage } from './mountHarness'
import { deferred, failure, kb, message, other, page, response, sessionId, space, trace } from './fixtures'

const stores: ReturnType<typeof createPinia>[] = []
beforeEach(() => { vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] }); vi.setSystemTime(new Date('2026-12-26T08:00:00Z')) })
afterEach(() => { for (const pinia of stores.splice(0)) { useWorkspace(pinia).logout(); disposePinia(pinia) }; vi.restoreAllMocks(); vi.useRealTimers(); vi.unstubAllGlobals() })
async function setup() {
  const pinia = createPinia(); stores.push(pinia)
  const transport = vi.fn<typeof fetch>().mockResolvedValueOnce(response(page([space])))
  vi.stubGlobal('fetch', transport)
  const store = useWorkspace(pinia); await store.login('denial-r3-fixture-only')
  store.context(kb, sessionId); store.space = { ...space }
  return { store, transport, pinia }
}
type State = Awaited<ReturnType<typeof setup>>
const posts = (state: State) => state.transport.mock.calls.filter(call => call[1]?.method === 'POST')
async function refuse(state: State, reply = failure('CAPACITY_LIMIT', 429, { 'Retry-After': '1' })) {
  state.store.question = message.question; state.transport.mockResolvedValueOnce(reply)
  expect(await state.store.ask()).toBe(false)
}
async function enter(state: State, session = sessionId, targetKb = kb) {
  state.store.context(targetKb, session)
  state.transport.mockResolvedValueOnce(response({ ...space, kbId: targetKb }))
  expect(await state.store.loadDetail()).toBe(true)
}

describe('R3 临时429到期仅允许不同新问题', () => {
  it('有效临时拒绝必须等待，到期后不同问题真实提交，原问题规范化后仍不得换键', async () => {
    const state = await setup(); const { store, transport } = state
    await refuse(state); expect(store.pendingWriteState).toBe('temporary')
    expect(store.question).toBe(''); expect(store.pending?.question).toBe(''); store.dismissPending()
    expect(store.question).toBe(''); expect(store.pending).toBeNull()
    expect(JSON.stringify(store.$state)).not.toContain(message.question)
    store.question = '独立的新问题'; expect(await store.ask()).toBe(false)
    await vi.advanceTimersByTimeAsync(999); expect(store.canAskQuestion).toBe(false)
    await vi.advanceTimersByTimeAsync(1); expect(store.canAskQuestion).toBe(true)
    const uuid = vi.spyOn(crypto, 'randomUUID')
    store.question = `  ${message.question}  `; expect(await store.ask()).toBe(false)
    expect(uuid).not.toHaveBeenCalled(); expect(store.notice).toContain('禁止换键补发'); expect(posts(state)).toHaveLength(1)
    store.question = '独立的新问题'; transport.mockResolvedValueOnce(response({ ...message, question: store.question }, 201))
    expect(await store.ask()).toBe(true); expect(posts(state)).toHaveLength(2)
    expect(posts(state)[1]![1]?.body).toBe(JSON.stringify({ question: '独立的新问题' }))
    expect((posts(state)[0]![1]?.headers as Record<string, string>)['Idempotency-Key']).not.toBe((posts(state)[1]![1]?.headers as Record<string, string>)['Idempotency-Key'])
  })
  it('等待期间切页/独立GET成功不能突破，到期后同范围原指纹仍在', async () => {
    const state = await setup(); const { store } = state
    await refuse(state); store.dismissPending(); await enter(state, other)
    expect(store.canAskQuestion).toBe(true)
    await enter(state); store.question = '另一个问题'
    expect(store.questionWaiting).toBe(true); expect(await store.ask()).toBe(false)
    await vi.advanceTimersByTimeAsync(1000); expect(store.canAskQuestion).toBe(true)
    store.question = message.question; expect(await store.ask()).toBe(false); expect(posts(state)).toHaveLength(1)
  })
  it('其他范围403/404不清临时拒绝指纹，等待和原意图保护继续', async () => {
    const state = await setup(); const { store, transport } = state
    await refuse(state); store.dismissPending(); await enter(state, other)
    transport.mockResolvedValueOnce(new Response('', { status: 404 })); await store.loadMessages()
    await enter(state); store.question = '不同的新问题'; expect(await store.ask()).toBe(false)
    await vi.advanceTimersByTimeAsync(1000); store.question = message.question
    expect(await store.ask()).toBe(false); expect(posts(state)).toHaveLength(1)
    store.question = '不同的新问题'; expect(store.canAskQuestion).toBe(true)
  })
  it('连续两次不同问题临时拒绝均留指纹，新的等待期不可绕过', async () => {
    const state = await setup(); const { store, transport } = state
    await refuse(state); store.dismissPending(); await vi.advanceTimersByTimeAsync(1000)
    store.question = '第二个被拒问题'; transport.mockResolvedValueOnce(failure('CAPACITY_LIMIT', 429, { 'Retry-After': '2' }))
    expect(await store.ask()).toBe(false); store.dismissPending()
    await vi.advanceTimersByTimeAsync(1999); expect(store.canAskQuestion).toBe(false)
    await vi.advanceTimersByTimeAsync(1)
    for (const question of [message.question, '第二个被拒问题']) { store.question = question; expect(await store.ask()).toBe(false) }
    store.question = '第三个独立问题'; transport.mockResolvedValueOnce(response({ ...message, question: store.question }, 201))
    expect(await store.ask()).toBe(true); expect(posts(state)).toHaveLength(3)
  })
  it('相同文本在其他会话是不同请求范围，不影响原会话指纹', async () => {
    const state = await setup(); const { store, transport } = state
    await refuse(state); store.dismissPending(); await enter(state, other)
    store.question = message.question; transport.mockResolvedValueOnce(response({ ...message, sessionId: other }, 201))
    expect(await store.ask()).toBe(true)
    await enter(state); await vi.advanceTimersByTimeAsync(1000); store.question = message.question
    expect(await store.ask()).toBe(false); expect(posts(state)).toHaveLength(2)
  })
  it('另一会话有效429不能解除原会话504未知保护', async () => {
    const state = await setup(); const { store } = state
    await refuse(state, failure('UPSTREAM_TIMEOUT', 504)); store.dismissPending(); await enter(state, other)
    await refuse(state); store.dismissPending(); await vi.advanceTimersByTimeAsync(1000)
    expect(store.canAskQuestion).toBe(true); await enter(state); store.question = '全新问题'
    expect(await store.ask()).toBe(false); expect(posts(state)).toHaveLength(2)
  })
  it('Retry-After零秒合法：不同新意图可立即开始，原意图仍保护', async () => {
    const state = await setup(); const { store, transport } = state
    await refuse(state, failure('CAPACITY_LIMIT', 429, { 'Retry-After': '0' })); store.dismissPending()
    store.question = message.question; expect(await store.ask()).toBe(false)
    store.question = '新的问题'; transport.mockResolvedValueOnce(response({ ...message, question: store.question }, 201))
    expect(await store.ask()).toBe(true); expect(posts(state)).toHaveLength(2)
  })
  it('超长但安全整数等待值不会因setTimeout溢出提前放行', async () => {
    const state = await setup(); const { store } = state
    await refuse(state, failure('CAPACITY_LIMIT', 429, { 'Retry-After': '2147484' })); store.dismissPending()
    await vi.advanceTimersByTimeAsync(5000); await enter(state); store.question = '新的问题'
    expect(store.questionWaiting).toBe(true); expect(await store.ask()).toBe(false); expect(posts(state)).toHaveLength(1)
  })
  it('创建会话正文恒为{}，即使临时429等待结束也不能换键补建', async () => {
    const state = await setup(); const { store, transport } = state
    transport.mockResolvedValueOnce(failure('CAPACITY_LIMIT', 429, { 'Retry-After': '1' }))
    expect(await store.createSession()).toBe(false); expect(store.pendingWriteState).toBe('temporary-protected'); store.dismissPending()
    await vi.advanceTimersByTimeAsync(1000); await enter(state)
    expect(await store.createSession()).toBe(false); expect(posts(state)).toHaveLength(1)
  })
})

describe('R3 缺失/异常/在途保持保护，不盲信错误包', () => {
  it.each(['', '-1', '+1', '1.5', '1e3', 'NaN', 'Infinity', '9999999999999999999999999', 'Wed, 21 Oct 2030 07:28:00 GMT', '1, 2'])('无效Retry-After %s 不开放新写', async value => {
    const state = await setup(); const { store } = state
    await refuse(state, failure('CAPACITY_LIMIT', 429, { 'Retry-After': value }))
    expect(store.pendingWriteState).toBe('invalid'); store.dismissPending()
    await vi.advanceTimersByTimeAsync(100000); await enter(state); store.question = '不同问题'
    expect(await store.ask()).toBe(false); expect(posts(state)).toHaveLength(1)
  })
  it.each([
    ['full', 429, 'CAPACITY_LIMIT', 'capacity'], ['processing', 409, 'REQUEST_IN_PROGRESS', 'in-progress'],
    ['timeout', 504, 'UPSTREAM_TIMEOUT', 'unknown'], ['wrong-capacity-status', 503, 'CAPACITY_LIMIT', 'invalid'],
    ['wrong-rejection-status', 500, 'PARAM_INVALID', 'invalid'], ['wrong-processing-status', 503, 'REQUEST_IN_PROGRESS', 'invalid'],
  ] as const)('%s 不被空历史或公开error替换解锁', async (_label, status, code, reason) => {
    const state = await setup(); const { store, transport } = state
    await refuse(state, failure(code, status)); expect(store.pendingWriteState).toBe(reason)
    transport.mockResolvedValueOnce(response(page([]))); await store.checkPendingHistory(); store.confirmPendingNotSubmitted(true)
    store.errors.write = new ApiError('CAPACITY_LIMIT', trace, Date.now() - 1, 429, 'valid')
    store.dismissPending(); await vi.advanceTimersByTimeAsync(10000); await enter(state)
    store.question = '其他问题'; expect(await store.ask()).toBe(false); expect(await store.retryWrite(true)).toBe(false)
    expect(posts(state)).toHaveLength(1)
  })
  it.each([
    { code: 'CAPACITY_LIMIT', data: null, traceId: trace },
    { code: 'CAPACITY_LIMIT', message: 1, data: null, traceId: trace },
    { code: 'CAPACITY_LIMIT', message: 'untrusted', data: {}, traceId: trace },
    { code: 'CAPACITY_LIMIT', message: 'untrusted', data: null, traceId: 'invalid' },
    { code: 'OK', message: 'success', data: null, traceId: trace },
  ])('429错误包不完整或冲突不得放开 %#', async body => {
    const state = await setup(); const { store } = state
    await refuse(state, new Response(JSON.stringify(body), { status: 429, headers: { 'Retry-After': '1' } }))
    expect(store.pendingWriteState).toBe('invalid'); store.dismissPending(); await vi.advanceTimersByTimeAsync(2000); store.question = '其他问题'
    expect(await store.ask()).toBe(false); expect(posts(state)).toHaveLength(1)
  })
  it('断网保持未知范围，不能通过不同正文发送第二笔', async () => {
    const state = await setup(); const { store, transport } = state
    store.question = message.question; transport.mockRejectedValueOnce(new TypeError('synthetic-network'))
    expect(await store.ask()).toBe(false); expect(store.pendingWriteState).toBe('unknown'); store.dismissPending()
    await enter(state); store.question = '其他问题'; expect(await store.ask()).toBe(false); expect(posts(state)).toHaveLength(1)
  })
})

describe('R3 指纹边界与异步代次', () => {
  it('相同范围规范正文稳定、不同范围不同；密钥不可导出且清身份后换钥', async () => {
    const factory = createWriteFingerprint(); const keygen = vi.spyOn(crypto.subtle, 'generateKey')
    const original = await factory.sign('scope-a', '  夹具问题  ')
    expect(original).toMatch(/^[a-f0-9]{64}$/); expect(original).not.toContain('夹具问题')
    expect(await factory.sign('scope-a', '夹具问题')).toBe(original)
    expect(await factory.sign('scope-b', '夹具问题')).not.toBe(original)
    expect(keygen.mock.calls[0]?.[1]).toBe(false)
    factory.clear(); expect(await factory.sign('scope-a', '夹具问题')).not.toBe(original)
  })
  it('原临时拒绝指纹生成失败，仍保持整个范围保护', async () => {
    const state = await setup(); const { store } = state
    vi.spyOn(crypto.subtle, 'sign').mockRejectedValueOnce(new Error('synthetic-fingerprint-failure'))
    await refuse(state); expect(store.pendingWriteState).toBe('temporary-protected'); store.dismissPending()
    await vi.advanceTimersByTimeAsync(2000); store.question = '新问题'
    expect(await store.ask()).toBe(false); expect(posts(state)).toHaveLength(1)
  })
  it('新意图核验失败不发请求、不分配新键', async () => {
    const state = await setup(); const { store } = state
    await refuse(state); store.dismissPending(); await vi.advanceTimersByTimeAsync(1000)
    vi.spyOn(crypto.subtle, 'sign').mockRejectedValueOnce(new Error('synthetic-fingerprint-failure'))
    const uuid = vi.spyOn(crypto, 'randomUUID'); store.question = '新问题'
    expect(await store.ask()).toBe(false); expect(store.notice).toContain('本次未发送')
    expect(uuid).not.toHaveBeenCalled(); expect(posts(state)).toHaveLength(1)
  })
  it.each(['navigation', 'logout', 'denial', 'edit'] as const)('指纹校验在途发生%s不提交旧问题', async mode => {
    const state = await setup(); const { store, transport } = state
    await refuse(state); store.dismissPending(); await vi.advanceTimersByTimeAsync(1000)
    const waiting = deferred<ArrayBuffer>(); vi.spyOn(crypto.subtle, 'sign').mockReturnValueOnce(waiting.promise)
    store.question = '新的待核验问题'; const writing = store.ask(); await Promise.resolve()
    expect(store.validatingWrite).toBe(true); expect(await store.ask()).toBe(false)
    if (mode === 'navigation') store.context(other, other)
    else if (mode === 'logout') store.logout()
    else if (mode === 'denial') { transport.mockResolvedValueOnce(new Response('', { status: 403 })); await store.loadDetail() }
    else store.question = '期间改动的正文'
    waiting.resolve(new Uint8Array(32).buffer); expect(await writing).toBe(false)
    expect(posts(state)).toHaveLength(1); expect(store.validatingWrite).toBe(false)
    if (mode !== 'edit') expect(store.question).toBe('')
  })
  it('429签名期间切页，迟到签名不得解除原未知范围', async () => {
    const state = await setup(); const { store, transport } = state
    const waiting = deferred<ArrayBuffer>(); vi.spyOn(crypto.subtle, 'sign').mockReturnValueOnce(waiting.promise)
    store.question = message.question; transport.mockResolvedValueOnce(failure('CAPACITY_LIMIT', 429, { 'Retry-After': '1' }))
    const writing = store.ask(); await flushPage(); store.context(other, other)
    waiting.resolve(new Uint8Array(32).buffer); expect(await writing).toBe(false)
    await enter(state); await vi.advanceTimersByTimeAsync(1000); store.question = '其他问题'
    expect(await store.ask()).toBe(false); expect(posts(state)).toHaveLength(1)
  })
  it('退出及当前401清内存保护与等待，不以该清理证明原请求未提交', async () => {
    const state = await setup(); const { store, transport } = state
    await refuse(state); store.dismissPending()
    transport.mockResolvedValueOnce(new Response('', { status: 401 })); await store.loadDetail()
    expect(store.authenticated).toBe(false); expect(store.questionWaiting).toBe(false)
    expect(store.question).toBe(''); expect(store.pending).toBeNull(); expect(vi.getTimerCount()).toBe(0)
  })
})

describe('R3 真实组件挂载：提示、等待与控件一致', () => {
  it.each([
    [422, 'PARAM_INVALID', false, '已明确拒绝'], [400, 'BAD_REQUEST', false, '已明确拒绝'],
    [504, 'UPSTREAM_TIMEOUT', true, '结果尚未核实'], [429, 'CAPACITY_LIMIT', true, '容量已满'],
    [409, 'REQUEST_IN_PROGRESS', true, '仍在处理中'],
  ] as const)('%i %s 结束恢复后控件与说明一致', async (status, code, disabled, text) => {
    const state = await setup(); const { store, transport, pinia } = state
    transport.mockResolvedValueOnce(response(space)).mockResolvedValueOnce(response(page([])))
    const mounted = await mountPage('WorkspaceView', `/spaces/${kb}/chat?sessionId=${sessionId}`, pinia)
    try {
      await refuse(state, failure(code, status)); await flushPage()
      await invoke(mounted.nodes().find(item => item.tag === 'button' && item.text === '结束本次恢复'))
      expect(mounted.text()).toContain(text); expect(store.question).toBe('')
      expect(mounted.nodes().find(item => item.tag === 'textarea')?.props.disabled).toBe(disabled)
      expect(mounted.text().includes('该请求范围暂停新写入')).toBe(disabled)
      if (!disabled) {
        store.question = '修正后的新问题'; transport.mockResolvedValueOnce(response({ ...message, question: store.question }, 201))
        await invoke(mounted.nodes().find(item => item.tag === 'form'), 'onSubmit'); expect(posts(state)).toHaveLength(2)
      }
    } finally { mounted.unmount() }
  })
  it('有效429挂载等待自动更新，原问题阻止而不同新问题可提交', async () => {
    const state = await setup(); const { store, transport, pinia } = state
    transport.mockResolvedValueOnce(response(space)).mockResolvedValueOnce(response(page([])))
    const mounted = await mountPage('WorkspaceView', `/spaces/${kb}/chat?sessionId=${sessionId}`, pinia)
    try {
      await refuse(state); await flushPage(); await invoke(mounted.nodes().find(item => item.tag === 'button' && item.text === '结束本次恢复'))
      expect(mounted.nodes().find(item => item.tag === 'textarea')?.props.disabled).toBe(true)
      await vi.advanceTimersByTimeAsync(1000); await flushPage()
      expect(mounted.nodes().find(item => item.tag === 'textarea')?.props.disabled).toBe(false)
      store.question = message.question; await flushPage(); await invoke(mounted.nodes().find(item => item.tag === 'form'), 'onSubmit')
      expect(mounted.text()).toContain('禁止换键补发'); expect(posts(state)).toHaveLength(1)
      store.question = '挂载输入的新问题'; transport.mockResolvedValueOnce(response({ ...message, question: store.question }, 201))
      await flushPage(); await invoke(mounted.nodes().find(item => item.tag === 'form'), 'onSubmit')
      expect(posts(state)).toHaveLength(2); expect(store.question).toBe('')
    } finally { mounted.unmount() }
  })
})
