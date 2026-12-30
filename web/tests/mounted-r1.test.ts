import { createPinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useWorkspace } from '@/stores/modules/workspace'
import { allNodes, flushPage, invoke, mountPage, type KnowledgePage } from './mountHarness'
import { deferred, failure, kb, message, other, page, response, session, sessionId, settings, space, trace } from './fixtures'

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
    ['history', 'history', page([session]), '/sessions'],
    ['settings', 'settings', settings, '/retrieval-settings'],
    [`chat?sessionId=${sessionId}`, 'chat', page([message]), `/sessions/${sessionId}/messages`],
  ] as [string, KnowledgePage, unknown, string][])('%s 详情重试按钮卸载后仍恰好一次关联GET', async (path, component, data, suffix) => {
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
    const mounted = await mountPage('history', `/spaces/${kb}/history`, pinia)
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
    const mounted = await mountPage('settings', `/spaces/${kb}/settings`, pinia)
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
    const mounted = await mountPage('settings', `/spaces/${kb}/settings`, pinia)
    try {
      store.draftTopK = '2'; await flushPage(); await invoke(mounted.nodes().find(item => item.tag === 'form'), 'onSubmit')
      expect(transport.mock.calls.slice(1).map(call => call[1]?.method)).toEqual(['GET', 'GET', 'PUT', 'GET'])
      expect(store.draftTopK).toBe('2'); expect(store.settings?.topK).toBe(7)
      expect(mounted.router.currentRoute.value.path).toBe(`/spaces/${kb}/settings`)
    } finally { mounted.unmount() }
  })
  it('PUT/GET双重匹配后停留在成功页，由用户选择继续提问或返回知识库', async () => {
    const { store, transport, pinia } = await setup(); const saved = { ...settings, topK: 2, revision: 2 }
    transport.mockResolvedValueOnce(response(space)).mockResolvedValueOnce(response(settings))
      .mockResolvedValueOnce(response(saved)).mockResolvedValueOnce(response(saved))
    const mounted = await mountPage('settings', `/spaces/${kb}/settings`, pinia)
    try {
      store.draftTopK = '2'; await flushPage(); await invoke(mounted.nodes().find(item => item.tag === 'form'), 'onSubmit')
      expect(mounted.router.currentRoute.value.path).toBe(`/spaces/${kb}/settings`)
      expect(store.settings).toEqual(saved)
      expect(store.dirtySettings).toBe(false)
      expect(mounted.text()).toContain('检索设置已更新')
      const links = mounted.nodes().filter(item => item.tag === 'a')
        .map(link => [allNodes(link).map(node => node.text).join(''), link.props.href])
      expect(links).toContainEqual(['继续提问', `/spaces/${kb}/chat`])
      expect(links).toContainEqual(['返回知识库', `/spaces/${kb}`])
      expect(transport).toHaveBeenCalledTimes(5)
    } finally { mounted.unmount() }
  })
  it('确认 GET 版本变化不显示成功，也不自动追加写入', async () => {
    const { store, transport, pinia } = await setup()
    const receipt = { ...settings, topK: 2, revision: 2 }
    transport.mockResolvedValueOnce(response(space)).mockResolvedValueOnce(response(settings))
      .mockResolvedValueOnce(response(receipt)).mockResolvedValueOnce(response({ ...receipt, topK: 8, revision: 3 }))
    const mounted = await mountPage('settings', `/spaces/${kb}/settings`, pinia)
    try {
      store.draftTopK = '2'; await flushPage()
      await invoke(mounted.nodes().find(item => item.tag === 'form'), 'onSubmit')
      expect(mounted.text()).not.toContain('检索设置已更新')
      expect(mounted.text()).not.toContain('继续提问')
      expect(store.draftTopK).toBe('2')
      expect(store.settings?.revision).toBe(3)
      expect(transport.mock.calls.filter(call => call[1]?.method === 'PUT')).toHaveLength(1)
    } finally { mounted.unmount() }
  })
  it('非法整数、小数、指数与空输入不能提交或改动当前设置', async () => {
    const { store, transport, pinia } = await setup()
    transport.mockResolvedValueOnce(response(space)).mockResolvedValueOnce(response(settings))
    const mounted = await mountPage('settings', `/spaces/${kb}/settings`, pinia)
    try {
      for (const value of ['0', '21', '1.1', '1e1', '']) {
        store.draftTopK = value
        await flushPage()
        await invoke(mounted.nodes().find(item => item.tag === 'form'), 'onSubmit')
        expect(mounted.nodes().find(item => item.props.id === 'top-k')?.props['aria-invalid']).toBe(true)
        expect(store.settings).toEqual(settings)
      }
      expect(transport.mock.calls.map(call => call[1]?.method)).toEqual(['GET', 'GET', 'GET'])
    } finally { mounted.unmount() }
  })
})

describe('B02 检索设置版本比较与恢复', () => {
  const latest = { ...settings, topK: 10, revision: 8 }
  async function conflict() {
    const { store, transport, pinia } = await setup()
    transport.mockResolvedValueOnce(response(space)).mockResolvedValueOnce(response({ ...settings, topK: 6, revision: 7 }))
      .mockResolvedValueOnce(failure('REVISION_CONFLICT', 409)).mockResolvedValueOnce(response(latest))
    const mounted = await mountPage('settings', `/spaces/${kb}/settings`, pinia)
    store.draftTopK = '8'; await flushPage()
    const submit = () => invoke(mounted.nodes().find(item => item.tag === 'form'), 'onSubmit')
    const click = (label: string) => invoke(mounted.nodes().find(item => item.tag === 'button' && item.text === label))
    await submit()
    return { store, transport, mounted, submit, click }
  }

  it('比较读取基准、最新值和草稿，采用最新值不写也不生成新版本', async () => {
    const { store, transport, mounted, click } = await conflict()
    try {
      expect(mounted.text()).toContain('版本 7 · 返回 6 条')
      expect(mounted.text()).toContain('版本 8 · 返回 10 条')
      expect(mounted.text()).toContain('返回 8 条 · 尚未保存')
      await click('使用最新值')
      expect(store.settings).toEqual(latest)
      expect(store.draftTopK).toBe('10')
      expect(store.dirtySettings).toBe(false)
      expect(mounted.text()).toContain('未产生新版本')
      expect(mounted.text()).not.toContain('检索设置已更新')
      expect(transport.mock.calls.map(call => call[1]?.method)).toEqual(['GET', 'GET', 'GET', 'PUT', 'GET'])
    } finally { mounted.unmount() }
  })
  it('重新编辑保留草稿，修正非法值无写入，仅显式保存采用最新基准版本', async () => {
    const { store, transport, mounted, submit, click } = await conflict()
    try {
      await click('重新编辑')
      expect(store.draftTopK).toBe('8')
      expect(mounted.text()).toContain('基于版本 8 调整检索条数')
      store.draftTopK = '2'; await flushPage()
      store.draftTopK = '21'; await flushPage()
      expect(mounted.text()).toContain('最多返回 20 条')
      await click('改为 8 条')
      expect(store.draftTopK).toBe('8')
      await click('返回冲突详情')
      expect(mounted.text()).toContain('版本 7 · 返回 6 条')
      await click('重新编辑')
      expect(transport.mock.calls).toHaveLength(5)
      const saved = { ...latest, topK: 8, revision: 9 }
      transport.mockResolvedValueOnce(response(saved)).mockResolvedValueOnce(response(saved))
      await submit()
      const requests = transport.mock.calls.filter(call => call[1]?.method === 'PUT')
      expect(requests.map(call => JSON.parse(String(call[1]?.body)))).toEqual([
        { topK: 8, expectedRevision: 7 }, { topK: 8, expectedRevision: 8 },
      ])
      expect(mounted.text()).toContain('已读取到版本 9')
      expect(transport.mock.calls).toHaveLength(7)
    } finally { mounted.unmount() }
  })
  it('再次提交时配置权失效，立即清除对比快照，仅回读已授权设置', async () => {
    const { store, transport, mounted, submit, click } = await conflict()
    try {
      await click('重新编辑')
      transport.mockResolvedValueOnce(failure('FORBIDDEN', 403)).mockResolvedValueOnce(response(latest))
      await submit()
      expect(store.space?.canConfigure).toBe(false)
      expect(mounted.text()).not.toContain('版本 7 · 返回 6 条')
      expect(mounted.text()).not.toContain('返回冲突详情')
      expect(mounted.nodes().find(item => item.props.id === 'top-k')?.props.disabled).toBe(true)
      expect(transport.mock.calls.map(call => call[1]?.method).slice(-2)).toEqual(['PUT', 'GET'])
    } finally { mounted.unmount() }
  })
})

describe('B04 授权知识库目录', () => {
  it('复用认证首屏，切换侧栏无需写入，刷新失权后清除内容与入口', async () => {
    const { store, transport, pinia } = await setup()
    const second = { ...space, kbId: other, name: '虚构测试知识库二', canAsk: false }
    store.spaces = page([space, second])
    const mounted = await mountPage('spaces', '/spaces', pinia)
    try {
      const inspector = () => mounted.nodes().find(item => item.props.id === 'kb-preview')!
      const settingsLink = () => allNodes(inspector()).find(item => String(item.props.href).endsWith('/settings'))
      expect(settingsLink()?.props.href).toBe(`/spaces/${kb}/settings`)
      await invoke(mounted.nodes().find(item => item.tag === 'button' && item.text === second.name))
      expect(settingsLink()?.props.href).toBe(`/spaces/${other}/settings`)
      expect(transport.mock.calls).toHaveLength(1)
      transport.mockResolvedValueOnce(failure('FORBIDDEN', 403))
      await invoke(mounted.nodes().find(item => item.text === '刷新目录'))
      expect(settingsLink()).toBeUndefined()
      expect(mounted.text()).not.toContain(second.name)
      expect(mounted.text()).not.toContain(space.name)
      expect(transport.mock.calls.map(call => call[1]?.method)).toEqual(['GET', 'GET'])
    } finally { mounted.unmount() }
  })
})

describe('R1-H02 未知创建结果可核查', () => {
  it('会话核查失败显示错误与trace，重试成功可见记录；不开放重发', async () => {
    const { store, transport, pinia } = await setup()
    transport.mockResolvedValueOnce(response(space))
    const mounted = await mountPage('chat', `/spaces/${kb}/chat`, pinia)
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
