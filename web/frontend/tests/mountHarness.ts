import { createRenderer, h } from 'vue'
import * as vue from 'vue'
import type { Component } from 'vue'
import type { Pinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import * as vueRouter from 'vue-router'
import { parse, compileScript } from 'vue/compiler-sfc'
import ts from 'typescript'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { vi } from 'vitest'
import { useDrafts } from '@/stores/modules/drafts'
import { useKnowledgeSpace } from '@/hooks/useKnowledgeSpace'
import { useWorkspace } from '@/stores/modules/workspace'
import * as validation from '@/utils/validation'

export type KnowledgePage = 'spaces' | 'chat' | 'settings' | 'history'

export interface TestNode {
  tag: string; text: string; children: TestNode[]; readonly options: TestNode[]; props: Record<string, unknown>; parent?: TestNode
  addEventListener: () => void; removeEventListener: () => void; getRootNode: () => { activeElement: null }
}
const node = (tag: string, text = ''): TestNode => ({ tag, text, children: [], props: {},
  get options() { return this.children.filter(child => child.tag === 'option') },
  addEventListener() {}, removeEventListener() {}, getRootNode: () => ({ activeElement: null }) })
function remove(value: TestNode) {
  const index = value.parent?.children.indexOf(value) ?? -1
  if (index >= 0) value.parent?.children.splice(index, 1)
}
const renderer = createRenderer<TestNode, TestNode>({
  createElement: tag => node(tag), createText: text => node('#', text), createComment: text => node('!', text),
  setText: (element, text) => { element.text = text },
  setElementText: (element, text) => { element.text = text; element.children = [] },
  patchProp: (element, key, _previous, next) => { element.props[key] = next },
  parentNode: element => element.parent ?? null,
  nextSibling: element => element.parent?.children[(element.parent?.children.indexOf(element) ?? -1) + 1] ?? null,
  remove,
  insert(element, parent, before) {
    remove(element); element.parent = parent
    parent.children.splice(before ? parent.children.indexOf(before) : parent.children.length, 0, element)
  },
  insertStaticContent(text, parent) {
    const element = node('static', text); element.parent = parent; parent.children.push(element)
    return [element, element]
  },
})
export const flushPage = () => new Promise<void>(resolve => setImmediate(resolve))
export const allNodes = (value: TestNode): TestNode[] => [value, ...value.children.flatMap(allNodes)]
const sourceRoot = fileURLToPath(new URL('../src/', import.meta.url))
const components = new Map<string, Record<string, unknown>>()

/**
 * 目的：将磁盘真实 SFC 编译为客户端 render，避免 Vitest Node 默认 SSR 产物漏测 mounted。
 * 约束：只读 src 内 Vue 文件；脚本使用同一 Vue/Router/Pinia store，不替换业务逻辑。
 * 边界：编译宿主只在 tests 内，依赖均来自现有锁文件；不访问网络或浏览器。
 */
function compileClient(relative: string): Record<string, unknown> {
  const file = path.resolve(sourceRoot, relative)
  if (!file.startsWith(sourceRoot) || !file.endsWith('.vue')) throw new Error('Unsupported test component')
  const existing = components.get(file)
  if (existing) return existing
  const descriptor = parse(readFileSync(file, 'utf8'), { filename: file }).descriptor
  const script = compileScript(descriptor, { id: 'kb-0211-r1', inlineTemplate: true }).content
  const built = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true } }).outputText
  const exports: Record<string, unknown> = {}
  function resolve(name: string): unknown {
    if (name === 'vue') return vue
    if (name === 'vue-router') return vueRouter
    if (name === '@/stores/modules/workspace') return { useWorkspace }
    if (name === '@/stores/modules/drafts') return { useDrafts }
    if (name === '@/hooks/useKnowledgeSpace') return { useKnowledgeSpace }
    if (name === '@/utils/validation') return validation
    if (name.startsWith('@/') && name.endsWith('.vue')) return compileClient(name.slice(2))
    if (name.startsWith('.') && name.endsWith('.vue')) return compileClient(path.relative(sourceRoot, path.resolve(path.dirname(file), name)))
    throw new Error(`Unexpected test import: ${name}`)
  }
  new Function('require', 'exports', built)(resolve, exports)
  components.set(file, exports)
  return exports
}

/**
 * 目的：执行真实 Vue mounted/unmounted、事件和路由生命周期，补充 SSR 缺口。
 * 约束：渲染宿主为纯对象，fetch 全部由每个测试的队列控制；不启动浏览器。
 * 边界：证明请求衔接与状态，不证明像素布局、实际焦点或 DOM 可访问性。
 */
export async function mountPage(view: KnowledgePage, routePath: string, pinia: Pinia) {
  const component = compileClient(`views/knowledge/${view}/index.vue`).default as Component
  vi.stubGlobal('Document', class {})
  vi.stubGlobal('ShadowRoot', class {})
  vi.stubGlobal('HTMLDialogElement', class {})
  vi.stubGlobal('document', { getElementById: () => null, querySelector: () => null })
  vi.stubGlobal('window', { confirm: () => true, matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }) })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: view === 'spaces' ? '/spaces' : '/spaces/:kbId/:page', component }, { path: '/:pathMatch(.*)*', component: { render: () => null } },
  ] })
  await router.push(routePath)
  const app = renderer.createApp({ render: () => h(RouterView) }).use(pinia).use(router)
  const root = node('root'); app.mount(root); await flushPage()
  return { router, nodes: () => allNodes(root), text: () => allNodes(root).map(item => item.text).join(' '), unmount: () => app.unmount() }
}
export async function invoke(node: TestNode | undefined, event = 'onClick') {
  const handler = node?.props[event]
  if (typeof handler !== 'function') throw new Error(`Missing ${event} handler`)
  await handler({ preventDefault() {} }); await flushPage()
}
