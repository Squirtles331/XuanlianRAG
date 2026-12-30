import { createPinia } from 'pinia'
import { createSSRApp, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createMemoryHistory, RouterView } from 'vue-router'
import { describe, expect, it, vi } from 'vitest'
import manifest from '../acceptance/manifest.json'
import { entryFor, moduleAt, modules, pageAt, privatePages, productPages, workspacePages } from '@/config/workbench'
import { applicationByPath, operationFor, optionsByPath } from '@/config/operations'
import { checkpoints } from '@/config/checkpoints'
import { records } from '@/config/records'
import { createWorkspaceRouter } from '@/router'
import { useWorkspace } from '@/stores/modules/workspace'
import { useDrafts } from '@/stores/modules/drafts'
import { coverage, estimate } from '@/views/workbench/calculations'
import { kb } from './fixtures'

describe('业务模块与受保护的功能入口', () => {
  it('各模块按定稿数量覆盖页面，路由可双向解析且不能碰撞或落入兜底重定向', () => {
    const router = createWorkspaceRouter(createMemoryHistory(), createPinia())
    expect(modules).toHaveLength(19)
    expect(productPages).toHaveLength(263)
    expect(pageAt.size).toBe(productPages.length)
    expect(moduleAt.size).toBe(modules.length)
    expect(new Set(modules.map(item => item.group)).size).toBe(modules.length)
    for (const group of modules) {
      const expected = manifest.filter(item => item.id.startsWith(group.domain + '.'))
      expect(group.pages.length, group.domain).toBe(expected.length)
      const entry = pageAt.get(entryFor(group.domain))
      expect(entry?.domain).toBe(group.domain)
      expect(['guest', 'login']).not.toContain(entry?.kind)
      for (const page of group.pages) {
        expect(pageAt.get(page.path)).toBe(page)
        expect(new Set(page.fields).size, page.path).toBe(page.fields.length)
        const target = router.resolve(page.path)
        expect(target.matched).toHaveLength(1)
        expect(target.matched[0].redirect).toBeUndefined()
        expect(router.resolve({ name: target.name! }).path).toBe(page.path)
        expect(!!target.meta.guestHelp).toBe(page.kind === 'guest')
      }
    }
    expect(entryFor('A01')).toBe('/workspace/account/profile')
    expect(entryFor('B04')).toBe('/spaces')
    expect(entryFor('unknown')).toBe('/spaces')
  })

  it('核对页面、引用来源和核对项均可解析，且同一草稿中的依据名称不会互相覆盖', () => {
    for (const [key, spec] of Object.entries(checkpoints)) {
      const page = pageAt.get('/workspace/' + key)
      expect(page, key).toBeDefined()
      expect(pageAt.has(spec.source), key + ' → ' + spec.source).toBe(true)
      expect(new Set(spec.labels).size, key).toBe(spec.labels.length)
      expect(spec.labels.every(label => label.trim())).toBe(true)
    }
  })

  it('每条记录、复核和确认页都能找到对应业务对象，入口不跨用错误的申请', () => {
    const flows = new Set(applicationByPath.values())
    expect(flows.size).toBe(10)
    for (const flow of flows) {
      expect(flow.source.kind).toBe('form')
      expect(flow.stages[0].kind).toBe('records')
      for (const step of flow.stages) {
        const context = operationFor(step)!
        expect(context.sources).toEqual([flow.source])
        expect(context.checks.length).toBeGreaterThan(0)
        expect(step.domain).toBe(flow.source.domain)
      }
    }
    for (const page of privatePages) {
      const context = operationFor(page)
      if (['review','confirm'].includes(page.kind)) {
        expect(context?.sources.length, page.path).toBeGreaterThan(0)
        for (const source of context!.sources) expect(pageAt.has(source.path)).toBe(true)
      }
      if (page.kind === 'records' && !context) {
        const schema = records[page.group + '/' + page.slug]
        expect(schema, page.path).toBeDefined()
        for (const slug of schema[2]) expect(pageAt.has('/workspace/' + page.group + '/' + slug)).toBe(true)
      }
    }
    for (const key of Object.keys(optionsByPath)) {
      expect(pageAt.get('/workspace/' + key)?.kind).toBe('form')
    }
  })

  it('访客只能查看公开帮助，跳转时清理查询和片段，登录后不能从链接回到帮助页', async () => {
    const pinia = createPinia()
    const router = createWorkspaceRouter(createMemoryHistory(), pinia)
    const guests = workspacePages.filter(page => page.kind === 'guest')
    expect(guests).toHaveLength(10)
    expect(privatePages).toHaveLength(251)
    for (const { path } of guests) {
      expect(path).toMatch(/^\/login\/[a-z-]+$/)
      await router.push(path + '?email=ignored&returnUrl=/spaces#fragment')
      expect(router.currentRoute.value.fullPath).toBe(path)
    }
    for (const { path } of privatePages) {
      await router.push(path)
      expect(router.currentRoute.value.fullPath, path).toBe('/login')
    }
    useWorkspace(pinia).authenticated = true
    await router.push('/login/invite')
    expect(router.currentRoute.value.fullPath).toBe('/spaces')
    await router.push('/workspace/writing/editor?draft=ignored#fragment')
    expect(router.currentRoute.value.fullPath).toBe('/workspace/writing/editor')
  })

  it.each([
    ['workflows/create', 'workflows/canvas'],
    ['writing/create', 'writing/outline'],
    ['diagnostics/scope', 'diagnostics/devices'],
    ['diagnostics/devices', 'diagnostics/recalculate'],
    ['planning/gaps', 'planning/roadmap'],
    ['planning/roadmap', 'planning/budget'],
    ['documents/versions', 'documents/folders'],
    ['agents/create', 'agents/configure'],
    ['capabilities/register', 'capabilities/directory'],
    ['questions/feedback', 'feedback/queue'],
  ])('草稿保存后出现真实后续入口 %s → %s', async (from, to) => {
    const source = '/workspace/' + from
    const target = '/workspace/' + to
    // SSR 不触发组件卸载。分别创建路由，避免未保存表单的离开守卫残留到下一次渲染。
    async function render(saved: boolean) {
      const pinia = createPinia()
      useWorkspace(pinia).authenticated = true
      const router = createWorkspaceRouter(createMemoryHistory(), pinia)
      const page = pageAt.get(source)!
      if (saved) useDrafts(pinia).save(source, page.kind === 'diagnostic'
        ? { 在役设备总数: '4', 已接入设备数: '3' } : { [page.fields[0]]: '本次输入' })
      await router.push(source)
      const html = await renderToString(createSSRApp({ render: () => h(RouterView) })
        .provide('findFeatures', vi.fn()).use(pinia).use(router))
      return { router, html }
    }
    expect((await render(false)).html).not.toContain('follow-link')
    const { router, html } = await render(true)
    const link = html.match(/<a\b[^>]*follow-link[^>]*>/)?.[0]
    expect(link).toContain('href="' + target + '"')
    await router.push(target)
    expect(router.currentRoute.value.fullPath).toBe(target)
  })
})

describe('联网占比和预算小计', () => {
  it('零接入与未知数量分开，分母不能为零，接入数不得超过总数', () => {
    const calc = (在役设备总数: string, 已接入设备数: string) => coverage({ 在役设备总数, 已接入设备数 }).value
    expect(coverage({}).value).toBeUndefined()
    expect(calc('3', '0')).toBe('0.0%')
    expect(calc('3', ' 2 ')).toBe('66.7%')
    expect(calc('999999999999', '999999999999')).toBe('100.0%')
    expect(calc('0', '0')).toBeUndefined()
    expect(calc('1', '2')).toBeUndefined()
  })
  it.each(['', '  ', '-1', '1.0', '01', '1e1', 'Infinity', '1000000000000'])('拒绝无效数量 %j', input => {
    expect(coverage({ 在役设备总数: input, 已接入设备数: '0' }).value).toBeUndefined()
    expect(coverage({ 在役设备总数: '100', 已接入设备数: input }).value).toBeUndefined()
    expect(estimate({ 数量: input, 假设单价: '1' }).value).toBeUndefined()
  })
  it('按分计算，保留尾零、跨元进位和超出安全整数范围的精度', () => {
    const calc = (数量: string, 假设单价: string) => estimate({ 数量, 假设单价 }).value
    expect(calc('10', '0')).toBe('0.00 元')
    expect(calc('3', ' 0.4 ')).toBe('1.20 元')
    expect(calc('19', '0.99')).toBe('18.81 元')
    expect(calc('999999999999', '999999999999.99')).toBe('999,999,999,998,990,000,000,000.01 元')
    expect(calc('0', '1')).toBeUndefined()
    for (const price of ['', '0.001', '1.', '-0.01', '1e2', '001', '1000000000000']) {
      expect(calc('1', price), price).toBeUndefined()
    }
  })
})

describe('本次身份的草稿', () => {
  it('保存复制字段，同名字段按业务路径隔离，更新不修改旧对象且最近编辑优先', () => {
    const drafts = useDrafts(createPinia())
    const first = '/workspace/writing/create'
    const second = '/workspace/agents/create'
    const values = { 标题: '初稿' }
    const now = vi.spyOn(Date, 'now').mockReturnValueOnce(1).mockReturnValueOnce(2).mockReturnValueOnce(3)
    try {
      drafts.save(first, values)
      const prior = drafts.entries[first]
      values.标题 = '另一份'
      drafts.save(second, values)
      expect(drafts.recent.map(d => d.path)).toEqual([second, first])
      drafts.save(first, { 标题: '修订稿' })
      expect(prior.values.标题).toBe('初稿')
      expect(drafts.recent.map(d => d.values.标题)).toEqual(['修订稿', '另一份'])
      drafts.discard(second)
      expect(drafts.recent.map(d => d.path)).toEqual([first])
    } finally {
      now.mockRestore()
    }
  })
  it('不同工作区不共享内存，重置清空表单、文件信息、材料、流程和待交接问题', () => {
    const drafts = useDrafts(createPinia())
    drafts.save('/workspace/writing/create', { 标题: '会话草稿' })
    drafts.documents.push({ name: 'test.txt', type: 'text/plain', size: 1, modified: 0 })
    drafts.workflow = '流程'
    drafts.material = '正文'
    drafts.handoff = { kb, question: '问题' }
    const other = useDrafts(createPinia())
    expect(other.recent).toEqual([])
    expect(other.handoff).toBeUndefined()
    drafts.reset()
    expect(drafts.entries).toEqual({})
    expect(drafts.recent).toEqual([])
    expect(drafts.documents).toEqual([])
    expect(drafts.workflow).toBe('')
    expect(drafts.material).toBe('')
    expect(drafts.handoff).toBeUndefined()
  })
})
