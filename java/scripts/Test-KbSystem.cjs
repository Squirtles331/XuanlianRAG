'use strict'

// 只适用于 Start-KbSystem 创建的独立虚构实例。重启同一实例后用 reopen 核对持久数据。
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const [instance, mode = 'main', port = '18576'] = process.argv.slice(2)
const report = { checks: [], requests: [], external: 0, errors: 0 }
let stage = 'arguments', output
const check = name => { report.checks.push(stage); stage = name; console.log(name) }
const folder = '装配资料', original = '交接记录.txt', renamed = '班次记录.txt'
const bytes = Buffer.from('装配车间 · 虚构样例\n检查项 <示例> & 复核记录\n')
const title = '资料归档提醒', body = '请按最新文档状态整理本周的虚构示例资料。'
const profile = { 昵称: '林工助手', 联系邮箱: 'lin@example.invalid', 联系电话: '00000000000' }

async function run() {
  assert.ok(/^[1-9]\d{0,5}$/.test(instance) && ['main', 'reopen'].includes(mode))
  assert.ok(/^\d{1,5}$/.test(port) && Number(port) > 0 && Number(port) <= 65535)
  const site = new URL('http://127.0.0.1:' + Number(port)).origin
  const api = site + '/api/v1/system'
  check('fixture')
  const dir = path.join(__dirname, '../.run/check-admin-' + instance)
  assert.ok(fs.lstatSync(dir).isDirectory())
  const registries = fs.readdirSync(dir).filter(name => /^registry-[a-f\d]{32}\.json$/.test(name))
  assert.equal(registries.length, 1)
  const registry = path.join(dir, registries[0])
  assert.ok(fs.lstatSync(registry).isFile())
  const { users, systemUsers } = JSON.parse(fs.readFileSync(registry, 'utf8'))
  assert.equal(systemUsers.length, 8)
  assert.ok(systemUsers.every(user => !user.delegation && user.browser.audience === 'kb-system' &&
    user.mobile.audience === 'kb-system-mobile' && user.terminal.audience === 'kb-system-terminal'))
  assert.equal(users.length, 2)
  assert.ok(users.every(user => /^[\w-]{48}$/.test(user.browser.token)))
  // 证据随虚构实例保存在本机私有目录，仅写入新建的子目录。
  const results = fs.mkdtempSync(path.join(dir, 'checks-' + mode + '-'))
  output = path.join(results, 'play-' + instance + '-' + mode + '.json')
  // 避免调试模式自动输出 fill 参数。错误只记录阶段、脚本行号和数值状态。
  delete process.env.DEBUG
  delete process.env.PWDEBUG
  const { chromium } = require('../../web/node_modules/playwright')
  const browser = await chromium.launch({ executablePath: chromium.executablePath(), headless: true, args: [
    '--disable-background-networking', '--disable-component-update', '--disable-sync',
    '--disable-domain-reliability', '--no-first-run', '--no-proxy-server',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
  ] })
  report.browser = browser.version()
  try {
    const pendingUploads = new WeakMap()
    async function freshPage() {
      const context = await browser.newContext({
        serviceWorkers: 'block', acceptDownloads: true, viewport: { width: 1380, height: 900 },
      })
      await context.route('**/*', async route => {
        const req = route.request()
        if (new URL(req.url()).origin !== site) {
          report.external++
          return route.abort()
        }
        // 单个路由统一处理所有请求。只在复验分片中断时暂缓当前页面的首次上传。
        if (req.method() === 'PUT' && req.url().startsWith(api + '/uploads/') && pendingUploads.has(context)) {
          await pendingUploads.get(context)
        }
        return route.continue()
      })
      const tab = await context.newPage()
      tab.setDefaultTimeout(18000)
      tab.on('pageerror', () => { report.errors++ })
      tab.on('console', msg => {
        if (msg.type() === 'error' && /Content Security Policy/i.test(msg.text())) report.errors++
      })
      tab.on('response', r => {
        if (r.url().startsWith(api)) report.requests.push([r.request().method(), r.status()])
      })
      return tab
    }
    const admin = await freshPage(), member = await freshPage()
    let page = admin
    const button = (name, parent = page) => parent.getByRole('button', { name, exact: true })
    const field = name => page.getByLabel(name, { exact: true })
    const row = name => page.locator('tbody tr').filter({ has: page.locator('.row-title').filter({ hasText: name }) })
    const file = name => page.locator('.fc-item').filter({ has: page.locator('.fc-name').filter({ hasText: name }) })
    const ready = () => page.locator('#workspace[aria-busy=false]').waitFor()
    const request = async (method, click, suffix = '', code = 200) => {
      const [response] = await Promise.all([
        page.waitForResponse(r => r.request().method() === method &&
          (suffix || method === 'GET' ? r.url() === api + suffix : r.url().startsWith(api + '/'))),
        click(),
      ])
      assert.equal(response.status(), code)
      if (code === 200 && suffix === '/security') {
        // 这次降低上限会结束提交者会话，工作区已隐藏。验证真实回执和随后的登录提示。
        assert.equal((await response.json()).data.signedOut, true)
        await page.locator('#workspace').waitFor({ state: 'hidden' })
      } else if (code === 200 && suffix !== '/logout') await ready()
    }
    const nav = async name => {
      await request('GET', () => button(name, page.locator('#navigation')).click())
      assert.equal(await page.locator('#heading h1').textContent(), name)
    }
    const submit = async method => {
      await request(method, () => page.locator('#submit-editor').click())
      await page.locator('#editor').waitFor({ state: 'hidden' })
    }
    const shot = async name => {
      assert.equal(await page.locator('#token').inputValue(), '')
      await page.evaluate(() => {
        window.scrollTo(0, 0)
        const sensitive = /[a-z0-9_-]{24,}|[a-z]:[\\/]|\\\\|(?:https?|file):\/\/|\/(?:api|system)\/|trace.?id|追踪号/i
        for (const el of document.querySelectorAll('body *')) {
          const direct = Array.from(el.childNodes).filter(node => node.nodeType === 3).map(n => n.data).join('')
          el.toggleAttribute('data-private', sensitive.test(direct) || sensitive.test(el.value || ''))
        }
      })
      await page.screenshot({
        path: path.join(results, 'instance-' + instance + '-' + mode + '-' + name + '.png'),
        animations: 'disabled', fullPage: true, maskColor: '#cbd5e1',
        mask: [page.locator('[data-private]:visible, .mon-details dd:last-child:visible, input[type=file]:visible')],
      })
    }
    const login = async idx => {
      page = idx ? member : admin
      await page.goto(site + '/system/')
      if (!idx && mode === 'main') await shot('login')
      await page.locator('#token').fill(users[idx].browser.token)
      await request('POST', () => page.locator('#login-button').click(), '/login')
      assert.equal(await page.locator('#heading h1').textContent(), '工作台')
    }
    const logout = async () => {
      await request('DELETE', () => page.locator('#logout').click(), '/logout')
      await page.locator('#login').waitFor()
    }
    const add = async (kind, id, name, fill = async () => {}) => {
      await button('新增' + kind).click()
      await field(kind + '标识').fill(id)
      await field(kind === '用户' ? '用户姓名' : kind + '名称').fill(name)
      await fill()
      await submit('POST')
    }
    const download = async name => {
      const [item] = await Promise.all([page.waitForEvent('download'), button('下载', file(name)).click()])
      try {
        assert.equal(item.suggestedFilename(), name)
        assert.ok(fs.readFileSync(await item.path()).equals(bytes))
      } finally {
        await item.delete()
      }
    }
    check('admin-login')
    await login(0)
    if (mode === 'main') {
      check('organization-and-menu')
      await nav('部门管理')
      await add('部门', 'plant', '制造中心')
      await add('部门', 'workshop', '装配车间', () => field('上级部门').selectOption('plant'))
      await nav('菜单管理')
      await add('菜单', 'basic', '基础配置')
      await button('编辑', row('字典管理')).click()
      await field('上级目录').selectOption('basic')
      await submit('PUT')
      check('role-and-user')
      await nav('角色管理')
      await add('角色', 'editor', '字典维护员', async () => {
        await page.locator('.permissions').filter({ hasText: '字典管理' }).locator('input').first().check()
        await field('允许编辑字典管理').check()
        await shot('grant')
      })
      await nav('用户管理')
      await add('用户', users[1].subject, '林工', async () => {
        await field('所属部门').selectOption('workshop')
        await field('字典维护员').check()
      })
      check('publish-to-member')
      await nav('通知公告')
      await button('新增公告').click()
      await field('公告标题').fill(title)
      await field('公告正文').fill(body)
      await field('接收范围').selectOption('chosen')
      await page.locator('.notice-people label').filter({ hasText: '林工' }).locator('input').check()
      await field('发布方式').selectOption('now')
      await field('置顶').check()
      await submit('POST')
      await shot('notices')
    } else {
      check('persistent-user')
    }
    await nav('用户管理')
    assert.equal(await row('林工').count(), 1)
    await nav('通知公告')
    assert.equal(await page.locator('.notice-line .status').textContent(), '已发布')
    await nav('消息中心')
    assert.equal(await button(title).count(), 0)
    check('member-login')
    await login(1)
    assert.equal(await button('用户管理', page.locator('#navigation')).count(), 0)
    assert.equal(await button('通知公告', page.locator('#navigation')).count(), 0)
    for (const name of ['应用管理', '任务管理', '任务日志', '代码生成']) {
      assert.equal(await button(name, page.locator('#navigation')).count(), 0)
    }
    await shot('member-home')
    check('inbox')
    await nav('消息中心')
    const status = page.locator('.notice-line .status')
    if (mode === 'main') {
      assert.equal(await status.textContent(), '未读')
      await button(title).click()
      assert.equal(await page.locator('.notice-article').textContent(), body)
      await shot('message')
      assert.equal(await page.locator('#submit-editor').textContent(), '标记已读')
      await submit('PUT')
    }
    assert.equal(await status.textContent(), '已读')
    assert.equal(await button(title).count(), 1)
    check('dictionary-grant')
    await nav('字典管理')
    if (mode === 'main') {
      await add('字典', 'document_state', '文档状态', async () => {
        for (const [name, id] of [['待审核', 'pending'], ['已发布', 'active'], ['已归档', 'archived']]) {
          await button('添加选项').click()
          await field('选项名称').last().fill(name)
          await field('选项编码').last().fill(id)
        }
      })
    }
    assert.equal(await row('文档状态').count(), 1)
    check('profile')
    await nav('个人中心')
    if (mode === 'main') {
      for (const [name, value] of Object.entries(profile)) await field(name).fill(value)
      await request('PUT', () => button('保存资料').click(), '/profile')
    }
    for (const [name, value] of Object.entries(profile)) assert.equal(await field(name).inputValue(), value)
    assert.equal(await page.locator('#display-name').textContent(), profile.昵称)
    await shot('profile')
    check('private-folder')
    await nav('文件管理')
    if (mode === 'main') {
      await button('新建文件夹').click()
      await field('文件夹名称').fill(folder)
      await submit('POST')
      await button(folder, file(folder)).click()
      check('upload-and-preview')
      await button('上传文件').click()
      await page.locator('#editor input[type=file]').setInputFiles({ name: original, mimeType: 'text/plain', buffer: bytes })
      await submit('POST')
      await button('预览', file(original)).click()
      assert.equal(await page.locator('.fc-preview').textContent(), bytes.toString())
      await shot('preview')
      await page.locator('#cancel-editor').click()
      check('download-bytes')
      await download(original)
      check('rename-and-trash')
      await button('重命名', file(original)).click()
      await field('新名称').fill(renamed)
      await submit('PUT')
      await button('删除', file(renamed)).click()
      await submit('DELETE')
      assert.equal(await file(renamed).count(), 0)
      await button('回收站 (1)').click()
      await shot('trash')
      await request('PUT', () => button('恢复', file(renamed)).click())
      assert.equal(await file(renamed).count(), 0)
      await button('我的文件').click()
    }
    check('restored-bytes')
    await button(folder, file(folder)).click()
    await download(renamed)
    await button('网格').click()
    assert.equal(await page.locator('.fc-grid .fc-item').count(), 1)
    await shot('files')
    await page.setViewportSize({ width: 390, height: 844 })
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    await shot('files-mobile')
    await page.setViewportSize({ width: 1380, height: 900 })
    check('admin-isolation')
    page = admin
    await nav('文件管理')
    assert.equal(await page.locator('.fc-item').count(), 0)
    assert.equal(await page.locator('.fc progress').evaluate(el => el.value), 0)
    assert.equal(await page.locator('#panel').getByText(folder).count(), 0)
    await shot('admin-files')
    await nav('工作台')
    await shot('workbench')
    check('settings-and-logs')
    for (const [name, id] of [['登录安全', 'login-policy'], ['存储配置', 'storage'], ['系统日志', 'logs']]) {
      await nav(name)
      await shot(id)
    }
    await button('操作日志').click()
    await button('查看详情').first().click()
    await shot('log-detail')
    await page.locator('#cancel-editor').click()
    if (mode === 'main') {
      check('kick-session')
      await nav('在线用户')
      assert.equal(await page.locator('.mon-area tbody tr').count(), 2)
      await shot('online')
      await button('强制下线').click()
      await submit('DELETE')
      assert.equal(await button('强制下线').count(), 0)
      page = member
      await request('GET', () => button('刷新').click(), '', 401)
      await page.locator('#login').waitFor()
      assert.equal(await page.locator('#panel').innerText(), '')
      assert.equal(await page.locator('#token').inputValue(), '')
      await shot('expired')
    } else {
      page = member
      await logout()
    }
    page = admin
    check('import-and-export')
    await nav('部门管理')
    const extra = { id: 'qa', name: '质检车间', parentId: 'plant', sort: 30, enabled: true }
    if (mode === 'main') {
      await button('导入').click()
      await page.locator('#editor input[type=file]').setInputFiles({
        name: 'fixture.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify({ rows: [extra] })),
      })
      await page.locator('.wb-import').getByText(/质检车间/).waitFor()
      await submit('POST')
    }
    await button('导出').click()
    const [item] = await Promise.all([page.waitForEvent('download'), button('下载 JSON').click()])
    try {
      const { rows } = JSON.parse(fs.readFileSync(await item.path(), 'utf8'))
      assert.equal(rows.length, 3)
      assert.deepEqual(rows.find(row => row.id === 'qa'), extra)
    } finally {
      await item.delete()
    }
    if (mode === 'main') {
      check('bulk-grant')
      await nav('角色管理')
      for (const action of ['remove', 'add']) {
        await button('批量授权').click()
        await field('操作方式').selectOption(action)
        await page.locator('#editor .choices input').check()
        await submit('POST')
      }
    }
    check('branding-and-limits')
    await nav('系统配置')
    if (mode === 'main') {
      await field('主题颜色').selectOption('green')
      await request('PUT', () => button('保存外观').click(), '/branding')
    }
    assert.equal(await field('主题颜色').inputValue(), 'green')
    await nav('存储配置')
    if (mode === 'main') {
      await field('单文件上限（KiB）').fill('96')
      await request('PUT', () => button('保存存储配置').click(), '/storage')
    }
    assert.equal(await field('单文件上限（KiB）').inputValue(), '96')
    await require('./Test-KbOperations.cjs')({
      page, api, mode, results, check, nav, request, submit, field, button, shot,
    })
    const management = { page, api, mode, results, check, nav, request, submit, field, button, shot }
    await require('./Test-KbObjectStore.cjs')(management)
    await require('./Test-KbChunks.cjs')({ ...management, pendingUploads })
    await require('./Test-KbPdf.cjs')(management)
    await require('./Test-KbImages.cjs')(management)
    await require('./Test-KbChannels.cjs')(management)
    await require('./Test-KbSmsLogs.cjs')(management)
    await require('./Test-KbTenancy.cjs')({ ...management, freshPage, systemUsers, site, ready })
    await require('./Test-KbAccess.cjs')({ ...management, systemUsers, freshPage, site })
    check('client-policies')
    await nav('客户端配置')
    assert.equal(await page.locator('.client-row').count(), 3)
    assert.equal(await button('停用', page.locator('[data-client="web"]')).count(), 0)
    const terminal = page.locator('.client-row[data-client="terminal"]')
    if (mode === 'main') {
      await button('编辑', terminal).click()
      await field('空闲时限（分钟）').fill('6')
      await field('单次登录总时长（分钟）').fill('60')
      await submit('PUT')
      await button('停用', terminal).click()
      await submit('PUT')
    }
    assert.equal(await terminal.locator('.client-idle').textContent(), '6')
    assert.equal(await terminal.locator('.client-session').textContent(), '60')
    assert.equal(await button('启用', terminal).count(), 1)
    await shot('clients')
    if (mode === 'reopen') {
      await button('启用', terminal).click()
      await submit('PUT')
      await button('恢复默认', terminal).click()
      await submit('DELETE')
      assert.equal(await terminal.locator('.client-idle').textContent(), '10')
      assert.equal(await terminal.locator('.client-session').textContent(), '120')
    }
    check('analytics')
    await nav('分析页')
    await field('统计周期').selectOption('all')
    assert.ok(Number(await page.locator('.an-total').textContent()) > 0)
    for (const name of ['metrics', 'trend', 'errors', 'current']) {
      assert.equal(await page.locator('.an-' + name).count(), 1)
    }
    await shot('analytics')
    await page.setViewportSize({ width: 390, height: 844 })
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    await shot('analytics-mobile')
    await page.setViewportSize({ width: 1380, height: 900 })
    await field('统计周期').selectOption('custom')
    await field('开始日期').fill('2000-01-01')
    await field('结束日期').fill('2000-01-02')
    assert.equal(await page.locator('.an-total').textContent(), '0')
    assert.match(await page.locator('.an-metrics').textContent(), /暂无耗时样本/)
    await field('开始日期').fill('2000-01-03')
    assert.equal(await page.locator('.an-alert').count(), 1)
    await field('统计周期').selectOption('today')
    await request('GET', () => button('查看系统日志').click())
    assert.equal(await page.locator('#heading h1').textContent(), '系统日志')
    check('restrict-sessions')
    await nav('登录安全')
    if (mode === 'main') {
      page = member
      await page.locator('#token').fill(users[0].browser.token)
      await request('POST', () => page.locator('#login-button').click(), '/login')
      page = admin
      await field('每人最多在线会话数').fill('1')
      await request('PUT', () => button('保存策略').click(), '/security')
      await page.locator('#login').waitFor()
      assert.match(await page.locator('#login-error').textContent(), /已保存/)
      page = member
      await nav('登录安全')
    }
    assert.equal(await field('每人最多在线会话数').inputValue(), '1')
    check('logout-and-storage')
    await logout()
    for (const tab of [admin, member]) {
      assert.ok(await tab.evaluate(() => localStorage.length === 0 && sessionStorage.length === 0))
    }
    assert.equal(report.errors, 0)
    assert.equal(report.external, 0)
    report.checks.push(stage)
  } finally {
    await browser.close()
  }
}

run().then(() => { report.status = 'PASS' }).catch(error => {
  process.exitCode = 1
  report.status = 'FAIL'
  report.stage = stage
  for (const feature of ['Chunks', 'Pdf', 'Images', 'SmsLogs', 'Access', 'ObjectStore']) {
    report[feature + 'Line'] = Number(error.stack?.match(new RegExp('Test-Kb' + feature + '[.]cjs:([0-9]+):'))?.[1]) || 0
  }
  report.tenancyLine = Number(error.stack?.match(/Test-KbTenancy\.cjs:(\d+):\d+/)?.[1]) || 0
  report.channelsLine = Number(error.stack?.match(/Test-KbChannels\.cjs:(\d+):\d+/)?.[1]) || 0
  report.operationsLine = Number(error.stack?.match(/Test-KbOperations\.cjs:(\d+):\d+/)?.[1]) || 0
  report.line = Number(error.stack?.match(/Test-KbSystem\.cjs:(\d+):\d+/)?.[1]) || 0
}).finally(() => {
  try {
    if (output) fs.writeFileSync(output, JSON.stringify(report, null, 2))
    console.log(JSON.stringify(report))
  } catch {
    console.log('report-write-failed')
    process.exitCode = 1
  }
})
