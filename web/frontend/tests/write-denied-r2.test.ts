import { createSSRApp, h } from 'vue'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { renderToString } from '@vue/server-renderer'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import WorkspaceView from '@/views/knowledge/chat/index.vue'
import { useWorkspace } from '@/stores/modules/workspace'
import { failure, kb, message, other, page, response, sessionId, space, trace } from './fixtures'

let pinia: ReturnType<typeof createPinia>
beforeEach(() => { pinia = createPinia() })
afterEach(() => vi.unstubAllGlobals())
const deniedCases = [
  ['FORBIDDEN', 403, '当前账号无权执行此操作。'],
  ['NOT_FOUND', 404, '资源不存在或当前账号不可访问。'],
] as const

async function deniedQuestion(code: string, status: number) {
  const transport = vi.fn<typeof fetch>().mockResolvedValueOnce(response(page([space])))
    .mockResolvedValueOnce(failure(code, status))
  vi.stubGlobal('fetch', transport)
  const store = useWorkspace(pinia)
  await store.login('r2-write-denied-fixture-only')
  store.context(kb, sessionId); store.space = { ...space }; store.messages = page([message])
  store.traceId = other; store.question = message.question
  expect(await store.ask()).toBe(false)
  expect(transport.mock.calls[1]![1]!.method).toBe('POST')
  return { store, transport }
}

/**
 * 目的：复现 A17 R1 关联意见中的 POST 拒绝提示与旧追踪号残留。
 * 约束：真实 Pinia/client 与页面 SSR，只有受控 HTTP 夹具，不启动服务。
 * 边界：不替代 H3 的浏览器交互和统一快照实接证据。
 */
async function renderWorkspace() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:pathMatch(.*)*', component: WorkspaceView }] })
  await router.push(`/knowledge/${kb}/sessions/${sessionId}`); await router.isReady()
  return renderToString(createSSRApp({ render: () => h(RouterView) }).use(pinia).use(router))
}

describe('KB-0130 R2 · POST 权限拒绝的安全提示与 trace', () => {
  it.each(deniedCases)('%s 清除旧成功 trace，保留本次错误且不开放恢复', async (code, status) => {
    const { store, transport } = await deniedQuestion(code, status)
    expect(store.traceId).toBe('')
    expect(store.errors.write).toMatchObject({ code, traceId: trace })
    expect(store.accessBlocked).toBe(true); expect(store.pending).toBeNull()
    expect(store.sessionId).toBe(''); expect(store.messages.items).toEqual([])
    expect(store.canAskQuestion).toBe(false); expect(store.canRetryWrite(Date.now())).toBe(false)
    expect(await store.retryWrite(true)).toBe(false); expect(transport).toHaveBeenCalledTimes(2)
  })
  it.each(deniedCases)('%s 页面显示本次安全提示和 trace，不显示旧 trace 或恢复控件', async (code, status, safeMessage) => {
    const { store } = await deniedQuestion(code, status)
    expect(store.pending).toBeNull()
    const html = await renderWorkspace()
    expect(html).toContain(safeMessage); expect(html).toContain(trace)
    expect(html).toContain('复制追踪 ID'); expect(html).toContain('返回授权列表')
    expect(html).not.toContain(other); expect(html).not.toContain('服务端不可信文本')
    expect(html).not.toContain(message.segments[0]!.text)
    expect(html).not.toContain('同键重试一次'); expect(html).not.toContain('结果尚未确认')
    expect(html).toMatch(/<textarea\b[^>]*disabled/)
    expect(html).toMatch(/<button\b[^>]*disabled[^>]*>提交问题/)
  })
})
