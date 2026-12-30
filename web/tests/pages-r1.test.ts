import { createSSRApp, h } from 'vue'
import type { Component } from 'vue'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { renderToString } from '@vue/server-renderer'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '@/App.vue'
import WorkspaceView from '@/views/knowledge/chat/index.vue'
import SettingsView from '@/views/knowledge/settings/index.vue'
import { useWorkspace } from '@/stores/modules/workspace'
import { failure, kb, message, page, response, sessionId, settings, space, trace } from './fixtures'

let pinia: ReturnType<typeof createPinia>
beforeEach(() => { pinia = createPinia() })
afterEach(() => vi.unstubAllGlobals())
async function setup() {
  const transport = vi.fn<typeof fetch>().mockResolvedValueOnce(response(page([space])))
  vi.stubGlobal('fetch', transport)
  const store = useWorkspace(pinia); await store.login('page-r1-fixture-only')
  store.context(kb, sessionId); store.space = { ...space }
  return { store, transport }
}
/**
 * 目的：验证实际页面模板随错误/恢复状态产生的可见内容与按钮属性。
 * 约束：使用真实 Vue Router、Pinia 和 SSR，不启动浏览器或服务。
 * 边界：这些断言不证明浏览器交互、布局、焦点或 Java/Python 实接通过。
 */
async function renderPage(component: Component, path = `/knowledge/${kb}/sessions/${sessionId}`) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:pathMatch(.*)*', component }] })
  await router.push(path); await router.isReady()
  return renderToString(createSSRApp({ render: () => h(RouterView) }).use(pinia).use(router))
}
function attributes(html: string, label: string) {
  const button = [...html.matchAll(/<button\b([^>]*)>([\s\S]*?)<\/button>/g)].find(match => match[2]!.includes(label))
  expect(button, `页面必须有“${label}”按钮`).toBeDefined()
  return button![1]!
}

describe('KB-0130 R1 页面渲染回归（SSR，非浏览器）', () => {
  it('B2：历史失败后成功回答可见，不被旧错误分支遮住', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504)).mockResolvedValueOnce(response(message, 201))
    await store.loadMessages(); store.question = message.question; await store.ask()
    const html = await renderPage(WorkspaceView)
    expect(html).toContain('answer-record'); expect(html).toContain(message.segments[0]!.text)
    expect(html).not.toContain('请求超时，写入结果尚未确认')
  })
  it('H1：401 卸载后登录页仍显示安全提示和追踪，无旧正文', async () => {
    const { store, transport } = await setup(); store.messages = page([message])
    transport.mockResolvedValueOnce(failure('UNAUTHENTICATED', 401)); await store.loadMessages(); store.context()
    const html = await renderPage(App, '/knowledge')
    expect(html).toContain('进入知识工作台'); expect(html).toContain('凭据已失效，请重新认证')
    expect(html).toContain(trace); expect(html).not.toContain(message.segments[0]!.text)
    expect(html).not.toContain('page-r1-fixture-only'); expect(html).not.toContain('服务端不可信文本')
  })
  it.each([['FORBIDDEN', 403], ['NOT_FOUND', 404]] as const)('H1：%s 页面禁止旧会话写入/恢复并引导返回', async (code, status) => {
    const { store, transport } = await setup(); store.messages = page([message])
    transport.mockResolvedValueOnce(failure(code, status)); await store.loadMessages()
    const html = await renderPage(WorkspaceView)
    expect(html).toContain('返回授权列表'); expect(html).not.toContain(message.segments[0]!.text)
    expect(attributes(html, '提交问题')).toContain('disabled'); expect(attributes(html, '新建会话')).toContain('disabled')
    expect(attributes(html, '重试一次')).toContain('disabled'); expect(store.canRetryRead('messages')).toBe(false)
    expect(html).toMatch(/<textarea\b[^>]*disabled/)
  })
  it('H1：重试按钮和动作共享同一判断，次数耗尽即禁用', async () => {
    const { store, transport } = await setup()
    transport.mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504)).mockResolvedValueOnce(failure('UPSTREAM_TIMEOUT', 504))
    await store.loadMessages(); expect(store.canRetryRead('messages')).toBe(true)
    expect(attributes(await renderPage(WorkspaceView), '重试一次')).not.toContain('disabled')
    await store.retryRead('messages'); expect(store.canRetryRead('messages')).toBe(false)
    expect(attributes(await renderPage(WorkspaceView), '重试一次')).toContain('disabled')
  })
  it('H2：确认后重读失败页面显示未确认并禁止保存，保留草稿', async () => {
    const { store, transport } = await setup(); store.settings = settings; store.draftTopK = '2'
    transport.mockResolvedValueOnce(response({ ...settings, topK: 2, revision: 2 }))
      .mockResolvedValueOnce(response({ ...settings, topK: 2, revision: 2 })).mockResolvedValueOnce(failure('UPSTREAM_UNAVAILABLE', 503))
    await store.saveSettings(); await store.loadSettings(true)
    const html = await renderPage(SettingsView, `/settings/${kb}`)
    expect(html).toContain('当前设置值未确认'); expect(html).not.toContain('后续该知识库检索将读取此设置')
    expect(html).toMatch(/<input\b[^>]*value="2"/); expect(attributes(html, '保存设置')).toContain('disabled')
  })
  it('H2：外部改值重读页面展示本次版本，冲突草稿仍须人工决定', async () => {
    const { store, transport } = await setup(); store.settings = settings; store.draftTopK = '2'
    transport.mockResolvedValueOnce(failure('REVISION_CONFLICT', 409)).mockResolvedValueOnce(response({ ...settings, topK: 9, revision: 4 }))
    await store.saveSettings(); await store.loadSettings(true)
    const html = await renderPage(SettingsView, `/settings/${kb}`)
    expect(html).toContain('Top K 9'); expect(html).toContain('设置版本 4'); expect(html).toContain('草稿已保留')
    expect(html).toMatch(/<input\b[^>]*value="2"/); expect(attributes(html, '保存设置')).not.toContain('disabled')
    expect(transport).toHaveBeenCalledTimes(3)
  })
})
