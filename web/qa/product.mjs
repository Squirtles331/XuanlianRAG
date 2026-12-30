/**
 * 在 web/ 运行 node qa/product.mjs。校验正式 Vue 入口及同源请求契约。
 * 独立 Vite 不加载应用环境或代理。浏览器只读取本机静态资源，业务响应全部来自内存夹具。
 */
import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium, expect } from '@playwright/test'
import vue from '@vitejs/plugin-vue'
import { createServer } from 'vite'

const web = fileURLToPath(new URL('../', import.meta.url))
const capture = process.argv.includes('--screenshots')
const target = join(web, 'target')
if (capture) await mkdir(target, { recursive: true })
const gallery = capture ? await mkdtemp(join(target, 'product-' + new Date().toISOString().replace(/[:.]/g, '-') + '-')) : null
if (gallery) console.log(gallery)
const port = 18542
const origin = 'http://127.0.0.1:' + port
const viewports = [[2560,1392], [1440,900], [1200,820], [1199,820], [768,1024], [375,812], [320,640]]
const uid = n => '00000000-0000-4000-8000-' + String(n).padStart(12, '0')
const spaces = ['设备知识库', '制度参考库', '调研案例库', '只读资料'].map((name, i) => ({
  kbId: uid(i + 1), name, status: 'AVAILABLE', canAsk: i !== 3, canConfigure: i !== 3,
}))
const { kbId } = spaces[0]
const root = '/api/v1/kb/knowledge-spaces'
const base = root + '/' + kbId
const session = { kbId, sessionId: uid(10), createdAt: '2026-01-01T00:00:00Z' }
const segments = ['设备清单中有测试设备 A-102。', '月报中标记为待核实。'].map((text, i) => ({
  text, source: { documentId: uid(20 + i), documentVersion: 3, chunkId: uid(30 + i), locator: '示例第 ' + (i + 1) + ' 行' },
}))

function fixture() {
  const calls = []
  const keys = new Set()
  const messages = []
  let created = false
  let current = { kbId, topK: 6, revision: 7 }
  const list = items => ({ items, nextCursor: null })

  async function answer(route, url) {
    const request = route.request()
    const method = request.method()
    const path = url.pathname
    const reply = (data, status = 200) => route.fulfill({ status, json: {
      code: status === 409 ? 'REVISION_CONFLICT' : 'OK', data, message: 'success', traceId: uid(40),
    } })
    assert.ok(request.headers().authorization?.startsWith('Bearer '))
    assert.equal(request.headers().cookie, undefined)
    assert.ok(!url.search || url.search === '?limit=20')
    calls.push(method + ' ' + path.slice(root.length))
    if (method === 'POST') {
      const key = request.headers()['idempotency-key']
      assert.ok(key && !keys.has(key))
      keys.add(key)
    }

    if (path === root && method === 'GET') return reply(list(spaces))
    if (path === base && method === 'GET') return reply(spaces[0])
    if (path === base + '/retrieval-settings') {
      if (method === 'GET') return reply(current)
      assert.equal(method, 'PUT')
      const { topK, expectedRevision } = request.postDataJSON()
      assert.deepEqual(request.postDataJSON(), { topK, expectedRevision })
      assert.equal(topK, 8)
      if (expectedRevision !== current.revision) return reply(null, 409)
      current = { kbId, topK, revision: current.revision + 1 }
      return reply(current)
    }
    if (path === base + '/sessions') {
      if (method === 'GET') return reply(list(created ? [session] : []))
      assert.equal(method, 'POST')
      assert.deepEqual(request.postDataJSON(), {})
      assert.equal(created, false)
      created = true
      return reply(session, 201)
    }
    if (created && path === base + '/sessions/' + session.sessionId + '/messages') {
      if (method === 'GET') return reply(list(messages))
      assert.equal(method, 'POST')
      const question = messages.length ? '未收录的问题' : '查询测试设备'
      assert.deepEqual(request.postDataJSON(), { question })
      const found = !messages.length
      const record = {
        ...session, question, messageId: uid(50 + messages.length), answerMode: 'EXTRACTIVE',
        appliedTopK: current.topK, settingsRevision: current.revision,
        resultStatus: found ? 'ANSWERED' : 'NO_RESULTS', segments: found ? segments : [],
      }
      messages.unshift(record)
      return reply(record, 201)
    }
    throw new Error('未登记的业务请求')
  }
  return {
    answer, calls,
    // 模拟另一名编辑者先更新，页面仍持有提交前版本。第二次冲突后由用户手动选择重新编辑。
    advance() { current = { kbId, topK: current.topK + 4, revision: current.revision + 1 } },
  }
}

async function checkProduct(browser) {
  const context = await browser.newContext({ serviceWorkers: 'block', reducedMotion: 'reduce' })
  const api = fixture()
  const violations = []
  await context.routeWebSocket('**/*', socket => {
    // Vite 的开发客户端即使关闭热更新也会探测本机连接。所有连接在浏览器内关闭，额外目标记为失败。
    const target = new URL(socket.url())
    if (target.origin !== 'ws://127.0.0.1:' + port || target.pathname !== '/' || !target.searchParams.has('token')) {
      violations.push('意外的 WebSocket 请求')
    }
    void socket.close()
  })
  await context.route('**/*', async route => {
    const request = route.request()
    const url = new URL(request.url())
    try {
      if (url.origin !== origin) throw new Error('尝试访问非本机入口')
      if (url.pathname.startsWith('/api/')) return await api.answer(route, url)
      if (request.method() !== 'GET' || !/^\/(?:login$|src\/|@vite\/|@id\/|node_modules\/|favicon\.ico$)/.test(url.pathname)) {
        throw new Error('未登记的资源')
      }
      return await route.continue()
    } catch {
      // 错误记录不包含 URL、请求头、问题、响应正文或凭据。
      violations.push('拦截未授权或不符合契约的请求')
      await route.abort()
    }
  })
  const page = await context.newPage()
  page.on('pageerror', () => violations.push('页面脚本异常'))
  page.setDefaultTimeout(6000)
  const screens = []
  const button = name => page.getByRole('button', { name, exact: true })
  const main = page.locator('#main')
  const link = name => main.getByRole('link', { name, exact: true })
  const input = page.locator('#top-k')
  const question = page.locator('#question')
  const methods = () => api.calls.map(call => call.split(' ')[0])
  async function layout(label) {
    for (const [width, height] of viewports) {
      await page.setViewportSize({ width, height })
      const overflow = await page.evaluate(async () => {
        await document.fonts.ready
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
        return document.documentElement.scrollWidth - document.documentElement.clientWidth
      })
      assert.ok(overflow <= 1, label + ' 在 ' + width + 'px 出现水平溢出')
      if (gallery && [2560, 1440, 375].includes(width)) {
        // 只采集未输入凭据的接入页及完全由内存夹具驱动的已登录页面。
        await expect(page.locator('#credential')).toHaveCount(label === '登录' ? 1 : 0)
        if (label === '登录') await expect(page.locator('#credential')).toHaveValue('')
        await page.evaluate(() => window.scrollTo(0, 0))
        await page.screenshot({ path: join(gallery, (screens.length+1) + '-' + width + '.png'), animations:'disabled', caret:'hide' })
      }
    }
    await page.setViewportSize({ width: 2560, height: 1392 })
    screens.push(label)
  }

  await page.goto(origin + '/login')
  await expect(page.locator('#credential')).toHaveAttribute('type', 'password')
  await layout('登录')
  assert.deepEqual(api.calls, [])
  await page.fill('#credential', 'browser-fixture-only')
  await page.locator('.login-submit').click()
  await expect(page.locator('.kb-card')).toHaveCount(4)
  assert.deepEqual(methods(), ['GET'])
  await layout('授权目录')
  const theme=page.getByLabel('颜色主题')
  await theme.selectOption('dark')
  await expect(page.locator('html')).toHaveAttribute('data-theme','dark')
  if (gallery) await page.screenshot({ path: join(gallery, 'dark-2560.png') })
  await theme.selectOption('light')
  await expect(page.locator('html')).toHaveAttribute('data-theme','light')
  await clickCatalog()
  await layout('知识库详情')

  async function clickCatalog() {
    await button('调研案例库').click()
    await expect(page.locator('#kb-preview h2')).toHaveText('调研案例库')
    await page.getByRole('searchbox').fill('设备')
    await expect(page.locator('.kb-card')).toHaveCount(1)
    await page.locator('.kb-card a').click()
    await expect(main.getByRole('heading', { name: '知识库概览' })).toBeVisible()
  }

  async function startConflict() {
    await link('检索设置').click()
    await expect(input).toBeEnabled()
    if (!screens.includes('设置编辑')) await layout('设置编辑')
    api.advance()
    await input.fill('8')
    await button('保存设置').click()
    await expect(page.locator('#settings-comparison')).toBeVisible()
    assert.deepEqual(methods().slice(-4), ['GET', 'GET', 'PUT', 'GET'])
  }
  await startConflict()
  await expect(main).toContainText('版本 7 · 返回 6 条')
  await expect(main).toContainText('版本 8 · 返回 10 条')
  await layout('保存冲突')
  const before = api.calls.length
  await button('使用最新值').click()
  await expect(page.locator('#settings-confirmation')).toHaveText('已采用最新设置')
  assert.equal(api.calls.length, before)
  await layout('采用最新值')
  await page.locator('.kb-actions a.primary').click()
  await expect(main.getByRole('heading', { name: '知识库概览' })).toBeVisible()
  await startConflict()
  await button('重新编辑').click()
  await expect(input).toHaveValue('8')
  await layout('重新编辑')
  await input.fill('')
  await input.pressSequentially('21')
  await expect(input).toHaveAttribute('aria-invalid', 'true')
  await layout('输入校验')
  await button('改为 8 条').click()
  assert.equal(methods().filter(x => x === 'PUT').length, 2)
  await button('保存 8 条').click()
  await expect(page.locator('#settings-confirmation')).toHaveText('检索设置已更新')
  await expect(main).toContainText('已读取到版本 10')
  assert.deepEqual(methods().slice(-2), ['PUT', 'GET'])
  await layout('设置生效')

  await link('继续提问').click()
  await expect(question).toBeDisabled()
  await layout('新建问答')
  assert.ok(!methods().includes('POST'))
  await button('新建会话').click()
  await expect(question).toBeEnabled()
  await question.fill('查询测试设备')
  await question.press('Enter')
  await expect(page.locator('.answer-snapshot')).toContainText('Top K 8 · 设置版本 10')
  await expect(page.locator('aside#source-dialog')).toBeVisible()
  await button('对比两份依据').click()
  await expect(page.locator('.source-paper')).toHaveCount(2)
  await button('返回问答').click()
  await layout('问答')
  await link('历史会话').click()
  await expect(page.locator('.history-records li')).toHaveCount(1)
  await layout('历史会话')
  await page.setViewportSize({ width: 375, height: 812 })
  await link('打开原会话').click()
  await expect(page.locator('.answer-record')).toHaveCount(1)
  assert.deepEqual(methods().slice(-2), ['GET', 'GET'])
  const citation = button('查看片段 1 的来源')
  await citation.click()
  await expect(page.locator('dialog#source-dialog[open]')).toBeVisible()
  await button('下一条').click()
  await expect(page.locator('.source-paper .source-text')).toHaveText(segments[1].text)
  await page.keyboard.press('Escape')
  await expect(citation).toBeFocused()
  await button('打开导航').click()
  await expect(page.locator('.navigation-dialog')).toBeVisible()
  await page.keyboard.press('Escape')
  await question.fill('未收录的问题')
  await question.press('Enter')
  await expect(page.locator('.empty-result')).toContainText('0 个片段 · 0 条引用')
  await layout('零命中')
  assert.equal(methods().filter(x => x === 'POST').length, 3)
  await button('退出').click()
  await expect(page.locator('#credential')).toHaveValue('')
  await expect(page.locator('.answer-record')).toHaveCount(0)
  await context.close()
  assert.deepEqual(violations, [])
  console.log(JSON.stringify({
    status: 'PASS', mode: 'isolated-browser-fixtures', version: browser.version(),
    screens, widths: viewports.map(([width]) => width), requests: methods(), violations,
  }))
}

const server = await createServer({
  root: web, configFile: false, envDir: false, cacheDir: 'node_modules/.vite-product-qa',
  plugins: [vue()], resolve: { alias: { '@': fileURLToPath(new URL('../src/', import.meta.url)) } },
  server: { host: '127.0.0.1', port, strictPort: true, cors: false, hmr: false },
})
let browser
try {
  await server.listen()
  browser = await chromium.launch(existsSync(chromium.executablePath()) ? { executablePath: chromium.executablePath() } : { channel: 'chrome' })
  await checkProduct(browser)
} finally {
  try { await browser?.close() } finally { await server.close() }
}
