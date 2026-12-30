import { createSSRApp, h } from 'vue'
import type { Component } from 'vue'
import { createPinia } from 'pinia'
import { workspacePages } from '@/config/workbench'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { renderToString } from '@vue/server-renderer'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createWorkspaceRouter } from '@/router'
import { useWorkspace } from '@/stores/modules/workspace'
import { ApiError } from '@/utils/http'
import LoginView from '@/views/login/index.vue'
import SpacesView from '@/views/knowledge/spaces/index.vue'
import SpaceDetailView from '@/views/knowledge/detail/index.vue'
import WorkspaceView from '@/views/knowledge/chat/index.vue'
import HistoryView from '@/views/knowledge/history/index.vue'
import SettingsView from '@/views/knowledge/settings/index.vue'
import App from '@/App.vue'
import { kb, message, page, response, session, sessionId, settings, space } from './fixtures'

let pinia: ReturnType<typeof createPinia>
beforeEach(() => { pinia = createPinia() })
afterEach(() => vi.unstubAllGlobals())
async function login() {
  const transport = vi.fn<typeof fetch>().mockResolvedValueOnce(response(page([space])))
  vi.stubGlobal('fetch', transport)
  const store = useWorkspace(pinia); await store.login('six-pages-fixture-only')
  return { store, transport }
}
async function renderPage(component: Component, path: string) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:pathMatch(.*)*', component }] })
  await router.push(path); await router.isReady()
  return renderToString(createSSRApp({ render: () => h(RouterView) }).use(pinia).use(router))
}
const protectedPaths = ['/spaces', `/spaces/${kb}`, `/spaces/${kb}/chat`, `/spaces/${kb}/history`, `/spaces/${kb}/settings`, `/knowledge/${kb}/sessions/${sessionId}`]

describe('KB-0211 六页路由与旧路径兼容（内存路由）', () => {
  it.each(protectedPaths)('未认证直达 %s 先回 login，零业务请求', async path => {
    const transport = vi.fn<typeof fetch>(); vi.stubGlobal('fetch', transport)
    const router = createWorkspaceRouter(createMemoryHistory(), pinia)
    await router.push(path); await router.isReady()
    expect(router.currentRoute.value.fullPath).toBe('/login'); expect(transport).not.toHaveBeenCalled()
  })
  it.each([
    ['/', '/spaces'], ['/knowledge', '/spaces'], ['/settings', '/spaces'], ['/login?returnUrl=https://invalid.test', '/spaces'],
    [`/knowledge/${kb}`, `/spaces/${kb}`], [`/settings/${kb}`, `/spaces/${kb}/settings`],
    [`/knowledge/${kb}?sessionId=${sessionId}`, `/spaces/${kb}`],
    [`/knowledge/${kb}?sessionId=invalid&returnUrl=bad`, `/spaces/${kb}`],
    [`/knowledge/${kb}/sessions/${sessionId}?sessionId=invalid&extra=ignored`, `/spaces/${kb}/chat?sessionId=${sessionId}`],
    [`/knowledge/${kb}/sessions/${sessionId}`, `/spaces/${kb}/chat?sessionId=${sessionId}`],
    ['/unknown', '/spaces'], ['/spaces/not-a-uuid', '/spaces'],
    [`/spaces/${kb}/chat?sessionId=invalid`, '/spaces'],
    [`/spaces/${kb}/chat?sessionId=${sessionId}&sessionId=${sessionId}`, '/spaces'],
    [`/spaces/${kb}/chat?sessionId=${sessionId}&returnUrl=bad#unsafe`, `/spaces/${kb}/chat?sessionId=${sessionId}`],
  ])('旧书签及非法参数 %s → %s', async (path, expected) => {
    const { transport } = await login()
    const router = createWorkspaceRouter(createMemoryHistory(), pinia)
    await router.push(path); await router.isReady()
    expect(router.currentRoute.value.fullPath).toBe(expected)
    expect(transport).toHaveBeenCalledTimes(1)
  })
  it('六个规范页面具有独立命名路由；仅导航不建会话', async () => {
    const { transport } = await login(); const router = createWorkspaceRouter(createMemoryHistory(), pinia)
    const routes = router.getRoutes().filter(route => route.name)
    const names = ['chat', 'detail', 'history', 'login', 'settings', 'spaces']
    expect(routes.map(route => route.name).sort()).toEqual([
      ...names, ...workspacePages.map(page => page.group + '-' + page.slug),
    ].sort())
    for (const path of protectedPaths.slice(0, 5)) await router.push(path)
    expect(transport).toHaveBeenCalledTimes(1)
  })
  it('登出后再次进入历史书签回接入，查询不保留', async () => {
    const { store } = await login(); const router = createWorkspaceRouter(createMemoryHistory(), pinia)
    await router.push(`/spaces/${kb}/chat?sessionId=${sessionId}`); store.logout()
    await router.push(`/spaces/${kb}/history`)
    expect(router.currentRoute.value.fullPath).toBe('/login')
    expect(store.sessionId).toBe(''); expect(store.messages.items).toEqual([])
  })
})

describe('KB-0211 按 A05 顺序逐页渲染（真实 Vue SSR，非浏览器）', () => {
  it('P0/1 接入：掩码、说明、空输入；渲染不请求', async () => {
    const transport = vi.fn<typeof fetch>(); vi.stubGlobal('fetch', transport)
    const html = await renderPage(LoginView, '/login')
    expect(html).toContain('进入知识工作台'); expect(html).toContain('type="password"')
    expect(html).toContain('autocomplete="off"'); expect(html).toContain('仅在内存中使用')
    expect(transport).not.toHaveBeenCalled()
  })
  it('P0/2 列表：真实字段和详情入口，筛选范围可见', async () => {
    const { store } = await login(); const html = await renderPage(SpacesView, '/spaces')
    expect(html).toContain(space.name); expect(html).toContain(`/spaces/${kb}`)
    expect(html).toContain('仅筛选已加载库'); expect(html).not.toContain('创建知识库')
    expect(store.spacesLoaded).toBe(true)
  })
  it('P0/2 列表：授权空列表和错误分别呈现', async () => {
    const store = useWorkspace(pinia); store.spaces = page([])
    expect(await renderPage(SpacesView, '/spaces')).toContain('当前没有可访问的知识库')
    store.errors.spaces = new ApiError('UPSTREAM_TIMEOUT')
    const html = await renderPage(SpacesView, '/spaces')
    expect(html).toContain('请求超时'); expect(html).not.toContain('当前没有可访问的知识库')
  })
  it('P0/3 详情：真实字段和同库三入口，无文档清单或上传', async () => {
    const { store } = await login(); store.context(kb); store.space = space
    const html = await renderPage(SpaceDetailView, `/spaces/${kb}`)
    expect(html).toContain(space.name); expect(html).toContain(kb)
    for (const suffix of ['chat', 'history', 'settings']) expect(html).toContain(`/spaces/${kb}/${suffix}`)
    expect(html).not.toContain('上传'); expect(html).not.toContain('文档清单')
  })
  it('P0/3 详情：不可用无提问链接；404 不展示旧名或引用', async () => {
    const { store } = await login(); store.context(kb); store.space = { ...space, status: 'UNAVAILABLE', canAsk: false, canConfigure: false }
    const unavailable = await renderPage(SpaceDetailView, `/spaces/${kb}`)
    expect(unavailable).toContain('当前不可提问'); expect(unavailable).not.toContain(`/spaces/${kb}/chat`)
    store.errors.detail = new ApiError('NOT_FOUND'); store.space = null
    const denied = await renderPage(SpaceDetailView, `/spaces/${kb}`)
    expect(denied).toContain('资源不存在或当前账号不可访问'); expect(denied).not.toContain(space.name)
  })
  it('P0/4 问答：段落、快照、引用侧栏入口和同库历史', async () => {
    const { store } = await login(); store.context(kb, sessionId); store.space = space; store.messages = page([message])
    const html = await renderPage(WorkspaceView, `/spaces/${kb}/chat?sessionId=${sessionId}`)
    expect(html).toContain(message.segments[0]!.text); expect(html).toContain('查看片段 1 的来源')
    expect(html).toContain('设置版本 1'); expect(html).toContain(`/spaces/${kb}/history`)
    expect(html).toContain('aria-live="polite"'); expect(html).not.toContain('停止生成')
  })
  it('P0/4 问答：未知写入保留问题，未独立确认重试禁用', async () => {
    const { store } = await login(); store.context(kb, sessionId); store.space = space
    store.question = '待核实问题'; store.errors.write = new ApiError('UPSTREAM_TIMEOUT')
    store.pending = { kind: 'question', key: kb, kbId: kb, sessionId, question: store.question, retries: 0, historyChecked: true, notSubmittedConfirmed: false }
    const html = await renderPage(WorkspaceView, `/spaces/${kb}/chat?sessionId=${sessionId}`)
    expect(html).toContain('待核实问题'); expect(html).toContain('历史空页不是未提交证明')
    expect(html).not.toContain('同键重试一次')
    expect(html).not.toContain('answer-record')
  })
  it('P1/5 历史：本人会话通过 query 恢复，不提供删除/搜索/改名', async () => {
    const { store } = await login(); store.context(kb); store.space = space; store.sessions = page([session])
    const html = await renderPage(HistoryView, `/spaces/${kb}/history`)
    expect(html).toContain(`/spaces/${kb}/chat?sessionId=${sessionId}`)
    expect(html).toContain(session.createdAt); expect(html).not.toContain('删除')
    expect(html).not.toContain('重命名'); expect(html).not.toContain('type="search"')
  })
  it('P1/5 历史：空页、请求忙碌和服务错误互斥', async () => {
    const { store } = await login(); store.context(kb); store.space = space
    expect(await renderPage(HistoryView, `/spaces/${kb}/history`)).toContain('暂无历史')
    store.busy.sessions = true
    expect(await renderPage(HistoryView, `/spaces/${kb}/history`)).not.toContain('暂无历史')
    store.busy.sessions = false; store.errors.sessions = new ApiError('UPSTREAM_UNAVAILABLE')
    const html = await renderPage(HistoryView, `/spaces/${kb}/history`)
    expect(html).toContain('检索服务暂不可用'); expect(html).not.toContain('暂无历史')
  })
  it('P1/6 设置：真实已读值、版本与 1–20 校验说明', async () => {
    const { store } = await login(); store.context(kb); store.space = space; store.settings = settings; store.draftTopK = '5'
    const html = await renderPage(SettingsView, `/spaces/${kb}/settings`)
    expect(html).toContain('设置版本 1'); expect(html).toContain('范围 1–20')
    expect(html).toMatch(/<input\b[^>]*value="5"/)
    expect(html).toContain(`/spaces/${kb}`)
  })
  it('P1/6 设置：无配置权限只读，无服务端值不伪造默认', async () => {
    const { store } = await login(); store.context(kb); store.space = { ...space, canConfigure: false }
    const html = await renderPage(SettingsView, `/spaces/${kb}/settings`)
    expect(html).toContain('尚未读取到已保存值'); expect(html).toContain('仅可查看已保存值')
    expect(html).toMatch(/<input\b[^>]*disabled/); expect(html).not.toContain('设置版本 1')
  })
  it('壳：同库导航、三种主题选择、跳过链接，无业务持久化恢复', async () => {
    await login(); const html = await renderPage(App, `/spaces/${kb}/history`)
    expect(html).toContain('跟随系统'); expect(html).toContain('浅色'); expect(html).toContain('深色')
    expect(html).toContain('跳至主要内容'); expect(html).toContain('已认证')
    expect(html).not.toContain('six-pages-fixture-only')
  })
  it.each([
    ['/spaces', ['/spaces']],
    [`/spaces/${kb}/history`, protectedPaths.slice(0, 5)],
  ] as const)('布局在 %s 的桌面与移动导航均只包含当前作用域链接', async (path, expected) => {
    const { transport } = await login()
    const router = createWorkspaceRouter(createMemoryHistory(), pinia)
    await router.push(path)
    await router.isReady()
    const html = await renderToString(createSSRApp(App).use(pinia).use(router))
    const menus = Array.from(html.matchAll(/<nav\b[^>]*>(.*?)<\/nav>/gs), ([, body]) =>
      Array.from(body.matchAll(/<a\b[^>]*href="([^"]+)"/g), ([, href]) => href))
    expect(menus).toEqual([expected, expected])
    expect(transport).toHaveBeenCalledTimes(1)
  })
  it('P1/6 设置：404清内容后仍显示拒绝提示与返回入口', async () => {
    const { store } = await login(); store.context(kb)
    store.accessBlocked = true; store.errors.settings = new ApiError('NOT_FOUND')
    const html = await renderPage(SettingsView, `/spaces/${kb}/settings`)
    expect(html).toContain('资源不存在或当前账号不可访问')
    expect(html).toContain('返回授权列表'); expect(html).not.toContain(space.name)
    expect(html).not.toContain('id="top-k"')
  })
})
