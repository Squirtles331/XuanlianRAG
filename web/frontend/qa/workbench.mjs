/**
 * 在 web/frontend/ 运行 node qa/workbench.mjs。通过业务入口的 Vue Router 访问全部产品页面。
 * 只从验收清单取编号核对覆盖范围，路由、标题和页面内容全部来自业务应用。
 */
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { existsSync } from 'node:fs'
import { appendFile, mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium, expect } from '@playwright/test'
import vue from '@vitejs/plugin-vue'
import { createServer } from 'vite'

const web = fileURLToPath(new URL('../', import.meta.url))
const port = 18543
const origin = 'http://127.0.0.1:' + port
const token = 'browser-fixture-only'
const viewports = [[2560, 1392], [1440, 900], [375, 812], [320, 640]]
const started = new Date().toISOString()
const target = join(web, 'target')
await mkdir(target, { recursive: true })
const output = await mkdtemp(join(target, 'workbench-' + started.replace(/[:.]/g, '-') + '-'))
console.log(output)
const save = (file, data) => writeFile(join(output, file), JSON.stringify(data, null, 2) + '\n', { flag: 'wx' })
const violations = []
const rows = []
let listReads = 0
let allowList = false
let stage = '启动'

// 不启动代理。只接受带本次虚构凭据的授权列表读取，拒绝页面自动写入和外发。
async function isolate(context) {
  await context.routeWebSocket('**/*', socket => {
    const url = new URL(socket.url())
    if (url.origin !== 'ws://127.0.0.1:' + port || url.pathname !== '/' || !url.searchParams.has('token')) {
      violations.push('意外的 WebSocket 请求')
    }
    return socket.close()
  })
  await context.route('**/*', async route => {
    const request = route.request()
    const url = new URL(request.url())
    const headers = request.headers()
    if (url.origin === origin && request.method() === 'GET' && !headers.cookie && !url.username && !url.password) {
      if (allowList && url.pathname === '/api/v1/kb/knowledge-spaces' && url.search === '?limit=20' &&
          headers.authorization === 'Bearer ' + token && !request.postData()) {
        listReads++
        return route.fulfill({ json: {
          code: 'OK', message: 'success', traceId: '00000000-0000-4000-8000-000000000002',
          data: { items: [{
            kbId: '00000000-0000-4000-8000-000000000001', name: '回归测试知识库',
            status: 'AVAILABLE', canAsk: true, canConfigure: true,
          }], nextCursor: null },
        } })
      }
      if (!headers.authorization && /^\/(?:login$|src\/|@vite\/|@id\/|node_modules\/|favicon\.ico$)/.test(url.pathname)) {
        return route.continue()
      }
    }
    violations.push('拦截未授权请求')
    return route.abort()
  })
}

async function catalog(page) {
  const ids = JSON.parse(await readFile(join(web, 'acceptance/manifest.json'), 'utf8')).map(row => row.id)
  const pages = await page.evaluate(async () => {
    const { productPages } = await import('/src/config/workbench.ts')
    return productPages.map(({ domain, kind, path, title }) => ({ domain, kind, path, title }))
  })
  assert.equal(ids.length, 263)
  assert.equal(new Set(ids).size, ids.length)
  assert.equal(pages.length, ids.length)
  assert.equal(new Set(pages.map(p => p.path)).size, ids.length)
  assert.equal(pages.filter(p => p.kind === 'login' && p.path === '/login').length, 1)
  assert.equal(pages.filter(p => p.kind === 'library' && p.path === '/spaces').length, 1)
  // 每个模块内按业务清单顺序逐一消耗编号，保证跨模块挪用页面也会失败。
  const modules = Map.groupBy(ids, id => id.split('.')[0])
  assert.equal(modules.size, 19)
  return pages.map(item => {
    const id = modules.get(item.domain)?.shift()
    assert.match(id, /^[AB]\d{2}\.\d{2}$/)
    assert.match(item.path, /^\/(?:login(?:\/[a-z0-9-]+)?|spaces|workspace\/[a-z0-9-]+\/[a-z0-9-]+)$/)
    assert.ok(item.title.trim())
    const heading = item.kind === 'login' ? '进入知识工作台' : item.kind === 'library' ? '知识库目录' : item.title
    return { id, ...item, heading }
  })
}

async function navigate(page, path, expected = path) {
  const actual = await page.evaluate(async destination => {
    const router = document.querySelector('#app').__vue_app__.config.globalProperties.$router
    await router.push(destination)
    return router.currentRoute.value.fullPath
  }, path)
  assert.equal(actual, expected)
  await expect(page).toHaveURL(origin + expected)
}

async function inspect(page, item) {
  const row = { ...item, sizes: [], errors: [] }
  const before = violations.length
  let step = '路由'
  try {
    await navigate(page, item.path)
    await page.mouse.move(0, 0)
    step = '标题'
    const title = page.locator('#main h1')
    await expect(title).toHaveText(item.heading)
    if (item.kind === 'chunks') await expect(page.locator('.chunks')).toBeVisible()
    if (item.kind === 'review') await expect(page.locator('.operation')).toBeVisible()
    if (['form','budget','diagnostic','review'].includes(item.kind)) {
      await expect(page.getByRole('button', { name: '保存草稿', exact: true })).toBeEnabled()
    }
    if (item.kind === 'material') await expect(page.locator('.material-editor')).toBeVisible()
    if (item.kind === 'graph') await expect(page.locator('.workflow')).toBeVisible()
    if (['history','settings','spaces','ask','home'].includes(item.kind)) {
      await expect(page.locator('#main .space-toggle')).toBeVisible()
    }
    for (const [width, height] of viewports) {
      step = '布局 ' + width
      await page.setViewportSize({ width, height })
      await expect(title).toBeVisible()
      const overflow = await page.evaluate(async () => {
        window.scrollTo(0, 0)
        await document.fonts.ready
        await Promise.all([...document.images].map(image => image.decode()))
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
        return document.documentElement.scrollWidth - document.documentElement.clientWidth
      })
      row.sizes.push({ width, height, overflow })
      if (overflow > 1) row.errors.push('横向溢出 ' + width)
      if (width === 2560) {
        step = '截图'
        // 凭据只在公开页采集完毕后输入，私有路由不得保留凭据框。
        await expect(page.locator('#credential')).toHaveCount(item.kind === 'login' ? 1 : 0)
        assert.ok(await page.locator('input[type=password], #credential').evaluateAll(inputs => inputs.every(el => !el.value)))
        row.screenshot = item.id + '.png'
        const png = await page.screenshot({ path: join(output, row.screenshot), animations: 'disabled', caret: 'hide' })
        row.sha256 = createHash('sha256').update(png).digest('hex')
      }
    }
  } catch {
    // 不向结果文件或终端输出异常正文、请求头、凭据或业务数据。
    row.errors.push(step)
  }
  row.errors.push(...violations.slice(before))
  row.status = row.errors.length ? 'FAIL' : 'PASS'
  rows.push(row)
  await appendFile(join(output, 'progress.jsonl'), JSON.stringify(row) + '\n')
  if (row.errors.length) console.warn(item.id, row.errors.join('、'))
  if (rows.length % 20 === 0) console.log('完成检查', rows.length)
}

async function run(browser) {
  const context = await browser.newContext({
    viewport: { width: 2560, height: 1392 }, deviceScaleFactor: 1, locale: 'zh-CN',
    serviceWorkers: 'block', reducedMotion: 'reduce', acceptDownloads: false,
  })
  try {
    await isolate(context)
    const page = await context.newPage()
    page.setDefaultTimeout(10000)
    page.on('pageerror', () => violations.push('页面脚本异常'))
    page.on('response', response => { if (response.status() >= 400) violations.push('资源加载失败') })
    stage = '核对清单'
    await page.goto(origin + '/login')
    const credential = page.locator('#credential')
    await expect(credential).toHaveAttribute('type', 'password')
    const pages = await catalog(page)
    const isPublic = p => p.kind === 'login' || p.kind === 'guest'
    const protectedPages = pages.filter(p => !isPublic(p))
    await save('environment.json', {
      started, origin, viewports, node: process.version, browser: browser.version(),
      total: pages.length, protected: protectedPages.length, mode: 'isolated-browser-fixtures',
    })
    stage = '公开页面'
    for (const item of pages.filter(isPublic)) await inspect(page, item)
    stage = '登录前保护'
    await navigate(page, '/login')
    for (const item of protectedPages) await navigate(page, item.path, '/login')
    assert.equal(listReads, 0)
    stage = '登录'
    await credential.fill(token)
    allowList = true
    await page.locator('.login-submit').click()
    await expect(page).toHaveURL(origin + '/spaces')
    await expect(page.locator('.kb-card')).toHaveCount(1)
    await expect(credential).toHaveCount(0)
    assert.equal(listReads, 1)
    stage = '业务页面'
    for (const item of protectedPages) await inspect(page, item)
    stage = '退出与保护'
    await page.setViewportSize({ width: 2560, height: 1392 })
    allowList = false
    await page.locator('.topbar').getByRole('button', { name: '退出', exact: true }).click()
    await expect(credential).toHaveValue('')
    await navigate(page, protectedPages.at(-1).path, '/login')
    await navigate(page, '/spaces', '/login')
    await expect(page.locator('.app-layout')).toHaveCount(0)
    stage = '完成'
  } finally {
    await context.close()
  }
}

const server = await createServer({
  root: web, configFile: false, envDir: false, cacheDir: 'node_modules/.vite-workbench-qa',
  plugins: [vue()], resolve: { alias: { '@': join(web, 'src') } },
  server: { host: '127.0.0.1', port, strictPort: true, cors: false, hmr: false },
})
let browser
try {
  await server.listen()
  browser = await chromium.launch(existsSync(chromium.executablePath()) ? { executablePath: chromium.executablePath() } : { channel: 'chrome' })
  await run(browser)
} catch {
  violations.push(stage + '失败')
} finally {
  try { await browser?.close() } finally { await server.close() }
}
const passed = rows.filter(r => r.status === 'PASS').length
const summary = {
  status: passed === 263 && !violations.length && stage === '完成' ? 'PASS' : 'FAIL',
  finished: new Date().toISOString(), stage, checked: rows.length, passed,
  failed: rows.filter(r => r.status === 'FAIL').map(r => r.id),
  layouts: rows.reduce((n, r) => n + r.sizes.length, 0), screenshots: rows.filter(r => r.sha256).length,
  listReads, violations,
}
await save('summary.json', summary)
console.log(JSON.stringify(summary))
if (summary.status !== 'PASS') process.exitCode = 1
