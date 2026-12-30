/**
 * 在 web/frontend/ 运行 node qa/product.mjs。校验正式 Vue 入口及同源请求契约。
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
  // 由真实菜单、对话框和键盘进入业务路由，检查草稿的使用范围和跨页交接。
  async function signIn() {
    await page.fill('#credential', 'browser-fixture-only')
    await page.locator('.login-submit').click()
    await expect(page.locator('.kb-card')).toHaveCount(4)
  }
  async function findPage(title) {
    await page.keyboard.press('Control+k')
    await page.getByRole('searchbox', { name: '查找功能' }).fill(title)
    await page.locator('.finder-pages button').filter({ hasText: title }).first().click()
    await expect(main.locator('h1')).toHaveText(title)
  }
  const field = name => main.getByLabel(name, { exact: true })
  await signIn()
  await button('知识管理').click()
  await expect(page.getByLabel('筛选功能模块')).toHaveValue('B04')
  await page.keyboard.press('Escape')
  await page.locator('.sidebar').getByRole('button', { name: '工作台', exact: true }).click()
  await main.locator('.space-toggle').waitFor()
  await field('输入问题').fill('核验问题')
  await button('进入问答').click()
  await expect(question).toHaveValue('核验问题')
  await expect(question).toBeDisabled()
  assert.equal(methods().filter(x => x === 'POST').length, 3)
  assert.ok(!decodeURIComponent(page.url()).includes('核验问题'))
  await layout('工作台问题交接')
  const requestCount = api.calls.length
  await findPage('预算测算')
  await button('按批次输入').click()
  await field('第 1 批数量').fill('1')
  await field('第 2 批数量').fill('2')
  await expect(field('数量')).toHaveValue('3')
  await field('假设单价').fill('0.10')
  await expect(main.locator('.calculation strong')).toHaveText('0.30 元')
  await button('保存草稿').click()
  await expect(main.locator('.bench-success')).toBeVisible()
  await layout('预算测算')
  await findPage('设备联网诊断')
  await field('设备名称').fill('设备甲')
  await button('添加设备').click()
  await field('设备甲 接入状态').check()
  await expect(main.locator('.calculation strong')).toHaveText('100.0%')
  await button('移除设备 设备甲').click()
  await expect(main.locator('.calculation strong')).toHaveText('待计算')
  await field('在役设备总数').fill('5')
  await field('已接入设备数').fill('6')
  await button('保存草稿').click()
  await expect(main.getByRole('alert')).toContainText('不超过总数')
  await field('已接入设备数').fill('4')
  await button('保存草稿').click()
  await link('复算指标　→').click()
  await expect(main.locator('.calculation strong')).toHaveText('80.0%')
  await button('保存草稿').click()
  await findPage('校对提取结果')
  await field('原始内容').fill('原始记录')
  await button('采用本行原文').click()
  await expect(field('校对内容')).toHaveValue('原始记录')
  await field('校对内容').fill('第一段校对内容\n第二段校对内容')
  await button('保存草稿').click()
  await main.locator('.follow-link').click()
  await expect(main.locator('.chunk-list button')).toHaveCount(2)
  await field('查找片段').fill('第二段')
  await expect(main.locator('.chunk-list button')).toHaveCount(1)
  await main.locator('.chunk-list button').click()
  await expect(main.locator('.chunk-content')).toContainText('第二段校对内容')
  await layout('校对切片')
  await findPage('审核知识发布申请')
  await field('质量检查原值').fill('0')
  await field('质量检查拟发布值').fill('4')
  await expect(field('核对质量检查')).toBeDisabled()
  await field('质量检查单位').fill('页')
  await field('核对质量检查').check()
  await field('复核说明').fill('只核对了页数')
  await button('保存草稿').click()
  await layout('知识发布前核对')
  await findPage('提交诊断复核')
  await expect(main.locator('.submission')).toContainText('80.0%')
  await findPage('审核知识发布申请')
  await expect(field('核对质量检查')).toBeChecked()
  await field('质量检查原值').fill('1')
  await expect(field('核对质量检查')).not.toBeChecked()
  await button('保存草稿').click()
  await expect(button('提交复核意见')).toBeDisabled()
  await findPage('访问权限与共享申请')
  await field('接收范围').fill('核查组')
  await button('保存草稿').click()
  await main.locator('.follow-link').click()
  await expect(main.locator('.operation')).toContainText('核查组')
  await main.locator('.operation nav').getByText('共享范围复核').click()
  await expect(main.locator('.operation')).toContainText('防止越权')
  await main.getByRole('radio', { name: '退回补充' }).click()
  await field('复核说明').fill('请补充使用期限')
  await button('保存草稿').click()
  await expect(button('提交复核意见')).toBeDisabled()
  await layout('共享复核草稿')
  await main.locator('.operation nav').getByText('确认授权').click()
  await expect(button('确认授权')).toBeDisabled()
  await expect(main.locator('.operation')).toContainText('实时权限')
  await findPage('版本差异')
  await field('当前·条件分支').fill('按数量')
  await expect(main.locator('.compare-versions')).toContainText('已发现 0 项差异')
  await field('目标·条件分支').fill('按金额')
  await expect(main.locator('.compare-versions')).toContainText('已发现 1 项差异')
  await field('只显示差异').check()
  await expect(main.locator('.pairs input')).toHaveCount(2)
  await field('原版本').fill('1.0')
  await field('目标版本').fill('1.0')
  await button('保存草稿').click()
  await expect(main.getByRole('alert')).toContainText('目标版本相同')
  await field('目标版本').fill('2.0')
  await button('保存草稿').click()
  await layout('工作流条件变更')
  await findPage('权限矩阵')
  const grant = button('独立审核员 · 独立签核')
  await grant.click()
  await expect(grant).toHaveAttribute('aria-pressed','true')
  await expect(button('提交至项目')).toBeDisabled()
  await button('保存草稿').click()
  await layout('权限申请')
  await findPage('分期路线')
  await field('阶段名称').fill('核对范围')
  await field('开始日期').fill('2026-03-03')
  await field('截止日期').fill('2026-03-02')
  await button('保存草稿').click()
  await expect(main).toContainText('日期倒置')
  await field('截止日期').fill('2026-03-07')
  await main.locator('.plan-actions button').first().click()
  await field('阶段名称').fill('复查清单')
  await field('开始日期').fill('2026-03-09')
  await field('截止日期').fill('2026-03-19')
  await expect(main.locator('.gantt .bar')).toHaveCount(2)
  await button('保存草稿').click()
  await layout('分期排期')
  await findPage('权限矩阵')
  await expect(grant).toHaveAttribute('aria-pressed','true')
  await findPage('分期路线')
  await expect(field('阶段名称')).toHaveValue('复查清单')
  await main.locator('.gantt button.timeline').first().click()
  await expect(field('阶段名称')).toHaveValue('核对范围')
  await main.locator('.gantt button.timeline').last().click()
  page.once('dialog', dialog => dialog.accept())
  await button('清空').click()
  await expect(main.locator('.gantt button.timeline')).toHaveCount(1)
  await expect(field('阶段名称')).toHaveValue('')
  await findPage('协同计划')
  await field('子任务名称').fill('复核合计')
  await main.locator('.team-board .title button').click()
  await field('子任务名称').fill('核对来源')
  await button('保存草稿').click()
  await expect(main.locator('.branches button')).toHaveCount(2)
  await layout('协同任务树')
  await findPage('预算拦截')
  await main.locator('.tasks button').filter({hasText:'保留任务'}).first().click()
  await expect(field('保留任务')).toHaveValue('1 · 复核合计')
  await main.locator('.tasks button').filter({hasText:'移除任务'}).first().click()
  await expect(field('保留任务')).toHaveValue('')
  await expect(field('移除任务')).toHaveValue('1 · 复核合计')
  await button('保存草稿').click()
  await findPage('删除前检查')
  await main.locator('.checkpoints .line').first().click()
  await field('保留期限核对依据').fill('仍需核对档案清单')
  await button('变更记录').click()
  await expect(main.locator('.checkpoints')).toContainText('仍需核对档案清单')
  await button('保存草稿').click()
  await expect(button('提交至项目')).toBeDisabled()
  await findPage('反馈复核')
  await field('测试问题').fill('设备甲的记录存在吗')
  await field('预期结果').fill('核对引用')
  await button('保存草稿').click()
  await main.locator('.follow-link').click()
  await field('待隐去的文字').fill('设备甲')
  await button('隐去 1 处').click()
  await expect(main.locator('.redacting .passage').first()).toContainText('【已隐去】的记录存在吗')
  await button('撤销替换').click()
  await expect(main.locator('.redacting .passage').first()).toContainText('设备甲的记录存在吗')
  await field('待隐去的文字').fill('设备甲')
  await button('隐去 1 处').click()
  await button('保存草稿').click()
  await layout('样例脱敏')
  await main.locator('.follow-link').click()
  await main.locator('.decision .step').first().click()
  await button('带入问题').click()
  await expect(field('脱敏内容')).toHaveValue('【已隐去】的记录存在吗')
  await button('保存草稿').click()
  await findPage('配置与试问')
  await field('助手名称').fill('设备核对')
  await field('试问问题').fill('请核实设备的计算依据')
  await button('保存草稿').click()
  await main.locator('.follow-link').click()
  await expect(main.locator('h1')).toHaveText('版本评测')
  await field('样例总数').fill('5')
  await field('对照回答有依据').fill('4')
  await field('候选回答有依据').fill('6')
  await expect(main.getByRole('alert')).toContainText('不超过总数')
  await field('候选回答有依据').fill('3')
  await expect(main.locator('.failures h2')).toContainText('2 / 5')
  await expect(main.locator('.evaluation')).toContainText('符合条数下降')
  await button('保存草稿').click()
  await layout('版本评测')
  await findPage('实验对比')
  await field('样例总数').fill('10')
  await field('基线回答有据通过数').fill('0')
  await field('候选回答有据通过数').fill('7')
  await field('基线引用正确通过数').fill('8')
  await field('候选引用正确通过数').fill('6')
  await expect(main.locator('.experiment .summary')).toContainText('增加 70 个百分点')
  await expect(main.locator('.experiment .summary')).toContainText('减少 20 个百分点')
  await button('保存草稿').click()
  await layout('实验对比')
  await findPage('回滚申请')
  await field('目标版本').fill('v1')
  await field('当前版本').fill('v1')
  await button('保存草稿').click()
  await expect(main.getByRole('alert')).toContainText('目标版本相同')
  await field('当前版本').fill('v2')
  await field('申请原因').fill('待复测')
  await button('保存草稿').click()
  await expect(button('申请回滚')).toBeDisabled()
  await layout('助手回滚')
  await findPage('重试失败子任务')
  await field('任务标识').fill('R-TEST')
  await field('子任务范围').fill('读取清单')
  await field('输入版本').fill('v2')
  await expect(main.locator('.retry-record')).toContainText('拟重试　读取清单')
  await expect(button('重新检查并重试')).toBeDisabled()
  await button('保存草稿').click()
  await layout('子任务重试范围')
  await findPage('授权审核')
  await field('拟外发字段').fill('设备数量、项目编号、设备数量')
  await field('准许字段').fill('设备数量')
  await field('设备数量的分类').selectOption('聚合数值')
  await expect(main.locator('.field-row')).toHaveCount(2)
  await button('仅看需核对项').click()
  await expect(main.locator('.field-row')).toHaveCount(1)
  await expect(main.locator('.field-row')).toContainText('未列入准许字段')
  await button('移除项目编号').click()
  await field('复核说明').fill('核对接收范围')
  await button('保存草稿').click()
  await expect(button('提交复核意见')).toBeDisabled()
  await layout('拟外发字段审核')
  await findPage('协同计划')
  await main.locator('.branches button').last().click()
  await expect(field('子任务名称')).toHaveValue('核对来源')
  await findPage('资料上传')
  await main.locator('input[type=file]').setInputFiles({
    name: '清单测试.txt', mimeType: 'text/plain', buffer: Buffer.from('synthetic'),
  })
  await expect(main).toContainText('清单测试.txt')
  await layout('本地资料清单')
  await findPage('节点画布')
  await button('添加节点').click()
  await field('节点名称').fill('读取清单')
  await button('添加节点').click()
  await field('节点名称').fill('分类汇总')
  await main.locator('[data-node="1"]').click()
  await main.getByLabel('连接到').selectOption('2')
  await button('建立连线').click()
  await button('校验').click()
  await expect(main).toContainText('缺少输出变量')
  await layout('工作流校验')
  await findPage('建设方案编写')
  await field('章节正文').fill('第一版内容')
  await button('保存快照').click()
  await field('章节正文').fill('第二版内容')
  await main.getByRole('tab', { name: '版本记录' }).click()
  await button('比较修改').click()
  await expect(main).toContainText('第一版内容')
  await expect(main).toContainText('第二版内容')
  await layout('草稿快照比较')
  page.once('dialog', dialog => dialog.accept())
  await button('恢复此快照').click()
  await expect(field('章节正文')).toHaveValue('第一版内容')
  await findPage('节点画布')
  await expect(main.locator('[data-node]')).toHaveCount(2)
  await page.setViewportSize({ width: 375, height: 812 })
  await button('打开导航').click()
  await page.locator('.navigation-dialog').getByRole('button', { name: '全部功能' }).click()
  await page.getByRole('searchbox', { name: '查找功能' }).fill('预算测算')
  await page.keyboard.press('Enter')
  await expect(field('数量')).toHaveValue('3')
  assert.equal(api.calls.length, requestCount)
  await page.setViewportSize({ width: 2560, height: 1392 })
  await button('退出').click()
  await expect(page.locator('#credential')).toHaveValue('')
  await signIn()
  await findPage('预算测算')
  await expect(field('数量')).toHaveValue('')
  await findPage('资料上传')
  await expect(main).not.toContainText('清单测试.txt')
  await findPage('节点画布')
  await expect(main.locator('.workflow')).toBeVisible()
  await expect(main.locator('[data-node]')).toHaveCount(0)
  await findPage('建设方案编写')
  await expect(field('章节正文')).toHaveValue('')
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
