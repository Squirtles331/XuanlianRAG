import { createPinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useWorkspace } from '../src/stores/workspace'
import { flushPage, invoke, mountPage } from './mountHarness'
import { deferred, failure, kb, message, page, response, session, sessionId, settings, space, trace } from './fixtures'

afterEach(() => vi.unstubAllGlobals())
async function setup() {
  const pinia = createPinia()
  const transport = vi.fn<typeof fetch>().mockResolvedValueOnce(response(page([space])))
  vi.stubGlobal('fetch', transport)
  const store = useWorkspace(pinia); await store.login('mounted-r1-fixture-only')
  return { store, transport, pinia }
}

describe('R1-B03 生命周期真实衔接', () => {
  it.each([
    ['history', 'HistoryView', page([session]), '/sessions'],
    ['settings', 'SettingsView', settings, '/retrieval-settings'],
    [`chat?sessionId=${sessionId}`, 'WorkspaceView', page([message]), `/sessions/${sessionId}/messages`],
  ] as [string, string, unknown, string][])('%s 详情重试按钮卸载后仍恰好一次关联GET', async (path, component, data, suffix) => {
    const { store, transport, pinia } = await setup()
    transport.mockResolvedValueOnce(failure('UPSTREAM_UNAVAILABLE', 503)).mockResolvedValueOnce(response(space)).mockResolvedValueOnce(response(data))
    const mounted = await mountPage(component, `/spaces/${kb}/${path}`, pinia)
    try {
      const button = mounted.nodes().find(item => item.props['data-retry-channel'] === 'detail')
      expect(button?.props.disabled).toBe(false)
      await invoke(button)
      expect(transport).toHaveBeenCalledTimes(4)
      expect(String(transport.mock.calls[3]![0])).toContain(suffix)
      expect(store.errors.detail).toBeUndefined()
      if (path === 'history') expect(store.sessions.items).toEqual([session])
      else if (path === 'settings') expect(store.settings).toEqual(settings)
      else expect(store.messages.items).toEqual([message])
    } finally { mounted.unmount() }
  })
  it('详情慢响应期间离页，不能补发旧会话读取或假空态', async () => {
    const { transport, pinia } = await setup(); const waiting = deferred<Response>()
    transport.mockReturnValueOnce(waiting.promise)
    const mounted = await mountPage('HistoryView', `/spaces/${kb}/history`, pinia)
    expect(mounted.text()).not.toContain('暂无历史')
    mounted.unmount(); waiting.resolve(response(space)); await flushPage()
    expect(transport).toHaveBeenCalledTimes(2)
  })
})

describe('R1-B05 PUT结果与确认GET失败分流', () => {
  it.each(['timeout', 'network'])('PUT200后GET %s 不自动再GET；人工一次重读保留真实版本', async mode => {
    const { store, transport, pinia } = await setup()
    const saved = { ...settings, topK: 2, revision: 2 }
    transport.mockResolvedValueOnce(response(space)).mockResolvedValueOnce(response(settings)).mockResolvedValueOnce(response(saved))
    if (mode === 'timeout') transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504))
    else transport.mockRejectedValueOnce(new TypeError('isolated-network-failure'))
    const mounted = await mountPage('SettingsView', `/spaces/${kb}/settings`, pinia)
    try {
      store.draftTopK = '2'; await flushPage()
      await invoke(mounted.nodes().find(item => item.tag === 'form'), 'onSubmit')
      expect(transport.mock.calls.slice(1).map(call => call[1]?.method)).toEqual(['GET', 'GET', 'PUT', 'GET'])
      expect(store.settingsNeedsRead).toBe(true); expect(store.draftTopK).toBe('2')
      expect(mounted.router.currentRoute.value.path).toBe(`/spaces/${kb}/settings`)
      expect(store.errors.settings?.code).toBe(mode === 'timeout' ? 'UPSTREAM_TIMEOUT' : 'NETWORK_ERROR')
      transport.mockResolvedValueOnce(response(saved))
      await invoke(mounted.nodes().find(item => item.text === '重新读取当前值'))
      expect(store.settings).toEqual(saved); expect(store.notice).not.toContain('已保存并回读确认')
      expect(mounted.router.currentRoute.value.path).toBe(`/spaces/${kb}/settings`)
      expect(transport.mock.calls.filter(call => call[1]?.method === 'PUT')).toHaveLength(1)
    } finally { mounted.unmount() }
  })
  it.each([['REVISION_CONFLICT', 409], ['UPSTREAM_TIMEOUT', 504]] as const)('PUT %s 先GET现态，保留草稿不自动重复PUT', async (code, status) => {
    const { store, transport, pinia } = await setup()
    transport.mockResolvedValueOnce(response(space)).mockResolvedValueOnce(response(settings))
      .mockResolvedValueOnce(failure(code, status)).mockResolvedValueOnce(response({ ...settings, topK: 7, revision: 2 }))
    const mounted = await mountPage('SettingsView', `/spaces/${kb}/settings`, pinia)
    try {
      store.draftTopK = '2'; await flushPage(); await invoke(mounted.nodes().find(item => item.tag === 'form'), 'onSubmit')
      expect(transport.mock.calls.slice(1).map(call => call[1]?.method)).toEqual(['GET', 'GET', 'PUT', 'GET'])
      expect(store.draftTopK).toBe('2'); expect(store.settings?.topK).toBe(7)
      expect(mounted.router.currentRoute.value.path).toBe(`/spaces/${kb}/settings`)
    } finally { mounted.unmount() }
  })
  it('PUT/GET双重匹配后才成功导航详情', async () => {
    const { store, transport, pinia } = await setup(); const saved = { ...settings, topK: 2, revision: 2 }
    transport.mockResolvedValueOnce(response(space)).mockResolvedValueOnce(response(settings))
      .mockResolvedValueOnce(response(saved)).mockResolvedValueOnce(response(saved))
    const mounted = await mountPage('SettingsView', `/spaces/${kb}/settings`, pinia)
    try {
      store.draftTopK = '2'; await flushPage(); await invoke(mounted.nodes().find(item => item.tag === 'form'), 'onSubmit')
      expect(mounted.router.currentRoute.value.path).toBe(`/spaces/${kb}`)
      expect(transport).toHaveBeenCalledTimes(5)
    } finally { mounted.unmount() }
  })
})

describe('R1-H02 未知创建结果可核查', () => {
  it('会话核查失败显示错误与trace，重试成功可见记录；不开放重发', async () => {
    const { store, transport, pinia } = await setup()
    transport.mockResolvedValueOnce(response(space))
    const mounted = await mountPage('WorkspaceView', `/spaces/${kb}/chat`, pinia)
    try {
      transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504)).mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504))
      await store.createSession(); await store.checkPendingHistory(); await flushPage()
      expect(mounted.text()).toContain('请求超时'); expect(mounted.text()).toContain(trace)
      expect(mounted.text()).not.toContain('同键重试一次')
      transport.mockResolvedValueOnce(response(page([session])))
      await invoke(mounted.nodes().find(item => item.props['data-retry-channel'] === 'sessions'))
      expect(mounted.text()).toContain(sessionId); expect(store.pending?.kind).toBe('session')
      expect(store.canRetryWrite(Date.now())).toBe(false)
    } finally { mounted.unmount() }
  })
})
