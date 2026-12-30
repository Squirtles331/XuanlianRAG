// 使用与 browser.mjs 相同的独立环回实例。无需读取登记、凭据或知识库数据。
import assert from 'node:assert/strict'
import { lstat } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'

delete process.env.DEBUG
delete process.env.PWDEBUG
const { chromium, expect } = await import('@playwright/test')
const [id, port] = process.argv.slice(2)
assert.equal(process.argv.length, 4)
assert.match(id || '', /^[1-9]\d{0,6}$/)
assert.match(port || '', /^\d{4,5}$/)
assert.ok(Number(port) > 0 && Number(port) <= 65535)
const dir = fileURLToPath(new URL('../../../java/.run/check-vue-' + id + '/', import.meta.url))
assert.ok((await lstat(dir)).isDirectory())
const origin = 'http://127.0.0.1:' + Number(port)
const legacy = ['/system/', '/system/console.js']
const captcha = '/api/v1/system/captcha'
const system = '/swagger-ui/index.html'
const knowledge = '/swagger-ui/knowledge.html'
const json = '/v3/api-docs'
const yaml = '/v3/api-docs/knowledge.yaml'
const assets = ['swagger-ui.css', 'swagger-ui-bundle.js', 'init.js', 'docs.css'].map(file => '/swagger-ui/' + file)
const allowed = new Set([...legacy, system, knowledge, json, yaml, ...assets, '/swagger-ui/favicon-32x32.png'])
const report = { stage: '启动', blocked: 0, errors: 0, csp: 0, operations: 0, passed: false }
const browser = await chromium.launch({
  executablePath: chromium.executablePath(), headless: true,
  args: ['--disable-background-networking', '--no-proxy-server', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'],
})

try {
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 }, locale: 'zh-CN', serviceWorkers: 'block', reducedMotion: 'reduce',
  })
  context.setDefaultTimeout(12000)
  let allowCaptcha = false
  await context.route('**/*', async route => {
    const request = route.request()
    const url = new URL(request.url())
    const headers = await request.allHeaders()
    const credentials = Object.keys(headers).some(name => /^(authorization|cookie|proxy-authorization|x-system-)/i.test(name))
    const local = url.origin === origin && !url.username && !url.password && !url.search && !url.hash
    const allowedPath = allowed.has(url.pathname) || url.pathname.startsWith('/admin/') || (allowCaptcha && url.pathname === captcha)
    if (local && allowedPath && request.method() === 'GET' && !credentials) return route.continue()
    report.blocked++
    return route.abort()
  })
  await context.routeWebSocket('**/*', socket => {
    report.blocked++
    return socket.close()
  })

  // 旧资源预期 404，在单独的页面验证，避免浏览器把预期失败计入新版页面错误。
  const old = await context.newPage()
  for (const path of legacy) {
    report.stage = path
    const response = await old.goto(origin + path)
    assert.equal(response?.status(), 404)
    assert.ok(response.url() === origin + path && !response.request().redirectedFrom())
  }
  await old.close()

  await context.exposeBinding('recordPolicyViolation', () => { report.csp++ })
  await context.addInitScript(() => {
    document.addEventListener('securitypolicyviolation', () => window.recordPolicyViolation())
  })
  const page = await context.newPage()
  const loaded = new Set()
  page.on('pageerror', () => { report.errors++ })
  page.on('console', message => {
    if (message.type() === 'error') report.errors++
  })
  page.on('response', response => {
    if (!response.ok()) report.errors++
    else loaded.add(new URL(response.url()).pathname)
  })
  function healthy() {
    assert.equal(report.blocked, 0)
    assert.equal(report.errors, 0)
    assert.equal(report.csp, 0)
  }
  async function navigate(path, source) {
    report.stage = path
    loaded.clear()
    const [spec, html] = await Promise.all([page.waitForResponse(origin + source), page.goto(origin + path)])
    assert.equal(html?.status(), 200)
    assert.ok(html.url() === origin + path)
    assert.equal(spec.status(), 200)
    assert.match(html.headers()['content-security-policy'] || '', /script-src 'self';/)
    if (path !== '/admin/') {
      for (const asset of assets) assert.ok(loaded.has(asset), asset)
      await expect(page.locator('#source')).toHaveAttribute('href', source)
      await expect(page.locator('#swagger-ui .info .title')).toBeVisible()
      await expect(page.locator('#swagger-ui .errors-wrapper:visible')).toHaveCount(0)
    }
    healthy()
    return spec
  }

  allowCaptcha = true
  await navigate('/admin/', captcha)
  await expect(page.locator('#username')).toBeVisible()
  await expect(page.locator('#password')).toBeVisible()
  await expect(page.locator('a[href="/swagger-ui/index.html"]')).toBeVisible()
  allowCaptcha = false

  const spec = await navigate(system, json)
  assert.ok((await spec.json()).paths[captcha]?.get)
  await expect(page.locator('#system-docs')).toHaveAttribute('aria-current', 'page')
  await expect(page.locator('#challenge')).toBeVisible()
  await expect(page.locator('#knowledge-docs')).toHaveAttribute('href', knowledge)
  report.stage = '验证码 Try it out'
  const operation = page.locator('.opblock-get').filter({
    has: page.locator('.opblock-summary-path', { hasText: /\/captcha\s*$/ }),
  })
  await operation.locator('.opblock-summary-control').click()
  await operation.getByRole('button', { name: 'Try it out' }).click()
  allowCaptcha = true
  const [response] = await Promise.all([
    page.waitForResponse(origin + captcha),
    operation.getByRole('button', { name: 'Execute', exact: true }).click(),
  ])
  allowCaptcha = false
  assert.equal(response.request().method(), 'GET')
  assert.equal(response.status(), 200)
  const body = await response.json()
  assert.ok(body.code === 'OK' && typeof body.data?.enabled === 'boolean')
  await expect(operation.locator('.live-responses-table tbody .response-col_status').first()).toContainText('200')
  if (body.data.enabled) {
    assert.ok(body.data.id && body.data.png)
    await expect(page.locator('#code-status')).toContainText('captchaId =')
    await expect(page.locator('#code-image')).toBeVisible()
  } else {
    await expect(page.locator('#code-status')).toContainText('当前未启用图形校验')
  }
  healthy()

  // 逐条展开，避免误把折叠时不可见的执行按钮当作只读。
  const contract = await navigate(knowledge, yaml)
  await expect(page.locator('#knowledge-docs')).toHaveAttribute('aria-current', 'page')
  await expect(page.locator('#challenge')).toBeHidden()
  await expect(page.locator('#swagger-ui .info .title')).toContainText('本地知识库问答')
  report.stage = '知识库只读'
  report.operations = (await contract.text()).match(/^\s+operationId:/gm)?.length || 0
  assert.ok(report.operations > 0)
  const operations = page.locator('#swagger-ui .opblock')
  await expect(operations).toHaveCount(report.operations)
  for (const item of await operations.all()) {
    await item.locator('.opblock-summary-control').click()
    await expect(item.locator('.opblock-body')).toBeVisible()
    await expect(item.locator('.try-out__btn, .execute')).toHaveCount(0)
  }
  healthy()
  report.passed = true
} catch (error) {
  // 仅记录检查阶段和脚本行号，异常原文可能包含响应内容。
  report.failure = error.name
  report.line = error.stack?.match(/docs\.mjs:(\d+)/)?.[1]
  process.exitCode = 1
} finally {
  await browser.close()
  console.log(JSON.stringify(report))
}
