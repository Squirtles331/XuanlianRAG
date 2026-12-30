import { createPinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useWorkspace } from '@/stores/modules/workspace'
import { failure, kb, message, other, page, response, session, sessionId, space, trace } from './fixtures'
import { allNodes, flushPage, invoke, mountPage } from './mountHarness'

const answer = {
  ...message,
  segments: [
    message.segments[0]!,
    { text: '第二段授权原文', source: { documentId: other, documentVersion: 3, chunkId: trace, locator: '第二章' } },
  ],
}

async function setup() {
  const pinia = createPinia()
  const transport = vi.fn<typeof fetch>()
    .mockResolvedValueOnce(response(page([space])))
    .mockResolvedValueOnce(response(space))
  vi.stubGlobal('fetch', transport)
  const store = useWorkspace(pinia)
  await store.login('chat-v3-test-fixture')
  return { pinia, store, transport }
}

afterEach(() => vi.unstubAllGlobals())

describe('知识问答与引用核对', () => {
  it('进入空白问答不写入，明确创建会话后才进入会话地址', async () => {
    const { pinia, store, transport } = await setup()
    const view = await mountPage('chat', `/spaces/${kb}/chat`, pinia)
    try {
      expect(transport.mock.calls.every(call => call[1]?.method === 'GET')).toBe(true)
      expect(view.nodes().find(item => item.tag === 'textarea')?.props.disabled).toBe(true)
      await invoke(view.nodes().find(item => item.props.class === 'question-example'))
      expect(store.question).toBe('')
      expect(view.nodes().find(item => item.tag === 'textarea')?.props.value).toContain('A-102')
      transport.mockResolvedValueOnce(response(session, 201))
      await invoke(view.nodes().find(item => item.tag === 'button' && item.text.includes('新建会话')))
      expect(store.sessionId).toBe(sessionId)
      expect(store.question).toContain('A-102')
      expect(view.router.currentRoute.value.fullPath).not.toContain('A-102')
      expect(view.router.currentRoute.value.query.sessionId).toBe(sessionId)
      expect(transport.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1)
    } finally { view.unmount() }
  })

  it('按段查看、前后切换与比较不额外取数，重读被拒后两个片段都清除', async () => {
    const { pinia, store, transport } = await setup()
    transport.mockResolvedValueOnce(response(page([answer])))
    const view = await mountPage('chat', `/spaces/${kb}/chat?sessionId=${sessionId}`, pinia)
    try {
      const dialog = () => view.nodes().find(item => item.props.id === 'source-dialog')
      const panel = () => allNodes(dialog()!).map(item => item.text).join(' ')
      const control = (text: string) => allNodes(dialog()!).find(item => item.tag === 'button' && item.text.includes(text))
      await invoke(view.nodes().find(item => item.props['aria-label'] === '查看片段 1 的来源'))
      expect(panel()).toContain(answer.segments[0]!.text)
      expect(panel()).not.toContain(answer.segments[1]!.text)
      expect(control('上一条')?.props.disabled).toBe(true)
      await invoke(control('下一条'))
      expect(control('下一条')?.props.disabled).toBe(true)
      expect(panel()).toContain(answer.segments[1]!.text)
      expect(panel()).toContain('第二章')
      await invoke(control('上一条'))
      await invoke(control('对比'))
      expect(panel()).toContain(answer.segments[0]!.text)
      expect(panel()).toContain(answer.segments[1]!.text)
      expect(transport).toHaveBeenCalledTimes(3)
      transport.mockResolvedValueOnce(failure('FORBIDDEN', 403))
      await store.loadMessages()
      await flushPage()
      expect(view.text()).not.toContain(answer.segments[0]!.text)
      expect(view.text()).not.toContain(answer.segments[1]!.text)
      expect(view.text()).not.toContain('第二章')
      expect(view.text()).not.toContain(space.name)
    } finally { view.unmount() }
  })

  it('中文输入法组合与换行均不提交，回车只提交一次，零结果无来源入口', async () => {
    const { pinia, store, transport } = await setup()
    transport.mockResolvedValueOnce(response(page([])))
    const view = await mountPage('chat', `/spaces/${kb}/chat?sessionId=${sessionId}`, pinia)
    try {
      store.question = message.question
      const keydown = view.nodes().find(item => item.tag === 'textarea')!.props.onKeydown as (event: Partial<KeyboardEvent>) => void
      const prevent = vi.fn()
      keydown({ key: 'Enter', isComposing: true, preventDefault: prevent })
      keydown({ key: 'Enter', shiftKey: true, preventDefault: prevent })
      expect(prevent).not.toHaveBeenCalled()
      expect(transport).toHaveBeenCalledTimes(3)
      transport.mockResolvedValueOnce(response({ ...message, resultStatus: 'NO_RESULTS', segments: [] }, 201))
      keydown({ key: 'Enter', preventDefault: prevent })
      await flushPage()
      expect(prevent).toHaveBeenCalledOnce()
      expect(transport.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1)
      expect(view.text()).toContain('未找到相关内容')
      expect(view.nodes().some(item => item.props['aria-controls'] === 'source-dialog')).toBe(false)
      await invoke(view.nodes().find(item => item.text === '修改原问题'))
      expect(store.question).toBe(message.question)
      expect(transport.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1)
    } finally { view.unmount() }
  })

  it('左栏仅按需读取会话历史，失败时禁止用普通按钮绕过重试预算', async () => {
    const { pinia, transport } = await setup()
    transport.mockResolvedValueOnce(response(page([answer])))
    const view = await mountPage('chat', `/spaces/${kb}/chat?sessionId=${sessionId}`, pinia)
    try {
      const button = (text: string) => view.nodes().find(item => item.tag === 'button' && item.text.includes(text))
      expect(transport).toHaveBeenCalledTimes(3)
      transport.mockResolvedValueOnce(response(page([session], 'more')))
      await invoke(button('加载会话历史'))
      expect(transport.mock.calls.at(-1)?.[0]).toContain('/sessions?')
      transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504))
      await invoke(button('加载更早的会话'))
      expect(button('加载更早的会话')).toBeUndefined()
      transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504))
      await invoke(view.nodes().find(item => item.props['data-retry-channel'] === 'sessions'))
      expect(view.nodes().find(item => item.props['data-retry-channel'] === 'sessions')?.props.disabled).toBe(true)
      expect(transport.mock.calls.at(-1)?.[0]).toContain('cursor=more')
      expect(transport.mock.calls.every(call => call[1]?.method === 'GET')).toBe(true)
    } finally { view.unmount() }
  })
})

describe('本人会话历史', () => {
  it('授权列表用服务端游标分页，去重后可恢复同库会话，拒绝后清除预览', async () => {
    const { pinia, store, transport } = await setup()
    transport.mockResolvedValueOnce(response(page([session], 'next+page')))
    const view = await mountPage('history', `/spaces/${kb}/history`, pinia)
    try {
      transport.mockResolvedValueOnce(response(page([session, { ...session, sessionId: other }])))
      await invoke(view.nodes().find(item => item.tag === 'button' && item.text.includes('加载更多会话')))
      expect(String(transport.mock.calls.at(-1)?.[0])).toContain('cursor=next%2Bpage')
      expect(store.sessions.items).toHaveLength(2)
      expect(view.nodes().some(item => item.props.href === `/spaces/${kb}/chat?sessionId=${other}`)).toBe(true)
      expect(transport.mock.calls.every(call => call[1]?.method === 'GET')).toBe(true)
      transport.mockResolvedValueOnce(failure('NOT_FOUND', 404))
      await store.loadSessions()
      await flushPage()
      expect(view.text()).not.toContain(sessionId)
      expect(view.text()).not.toContain(other)
      expect(view.text()).not.toContain(space.name)
    } finally { view.unmount() }
  })
})
