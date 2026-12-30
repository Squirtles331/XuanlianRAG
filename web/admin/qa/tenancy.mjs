import assert from 'node:assert/strict'

// 在同一个虚构 Java 实例中用原管理台开通租户。独立上下文不共享登录态或持久化设置。
async function createTenant(page, platformUser, tenantUser) {
  const { origin } = new URL(page.url())
  assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)
  const api = origin + '/api/v1/system'
  const context = await page.context().browser().newContext({ serviceWorkers: 'block', locale: 'zh-CN' })
  context.setDefaultTimeout(10000)
  let blocked = false
  try {
    await context.route('**/*', route => {
      const url = new URL(route.request().url())
      if (url.origin === origin && (url.pathname.startsWith('/system/') || /^\/api\/v1\/system(?:\/|$)/.test(url.pathname))) {
        return route.continue()
      }
      blocked = true
      return route.abort()
    })
    const legacy = await context.newPage()
    const button = name => legacy.getByRole('button', { name, exact: true })
    const field = name => legacy.getByLabel(name, { exact: true })
    async function submit(control, method, path) {
      const [response] = await Promise.all([
        legacy.waitForResponse(r => r.url() === api + path && r.request().method() === method),
        control.click(),
      ])
      assert.equal(response.status(), 200)
      if (path !== '/logout') await legacy.locator('#workspace[aria-busy=false]').waitFor()
    }

    await legacy.goto(origin + '/system/')
    await legacy.locator('#token').fill(platformUser.browser.token)
    await submit(legacy.locator('#login-button'), 'POST', '/login')
    await submit(legacy.locator('#navigation').getByRole('button', { name: '租户套餐', exact: true }), 'GET', '')
    await button('新增套餐').click()
    await field('套餐标识').fill('vue_dictionary')
    await field('套餐名称').fill('仅字典测试套餐')
    await field('组织与权限').uncheck()
    await field('字典管理').check()
    await submit(legacy.locator('#submit-editor'), 'POST', '/plans')
    await submit(legacy.locator('#navigation').getByRole('button', { name: '租户管理', exact: true }), 'GET', '')
    await button('新增租户').click()
    await field('租户标识').fill('vue_limited')
    await field('租户名称').fill('受限测试租户')
    await field('管理员标识').fill(tenantUser.subject)
    await field('租户套餐').selectOption('vue_dictionary')
    await submit(legacy.locator('#submit-editor'), 'POST', '/tenants')
    await submit(legacy.locator('#logout'), 'DELETE', '/logout')
    assert.equal(blocked, false)
  } finally {
    await context.close()
  }
}

export async function testTenant({ page, expect, login, open, logout, visit, platformUser, tenantUser }) {
  await createTenant(page, platformUser, tenantUser)
  const tenant = await open()
  try {
    await login(tenant, tenantUser)
    await expect(tenant.locator('main h1')).toContainText('欢迎回来')
    await expect(tenant.locator('main a[href$="/inbox"], main a[href$="/files"]')).toHaveCount(0)
    await expect(tenant.getByRole('button', { name: '消息中心', exact: true })).toHaveCount(0)
    await expect(tenant.locator('.categories')).not.toContainText('开发管理')

    // 从另一个已授权页面进入，防止把导航前仍显示的工作台误判为拦截成功。
    for (const key of ['files', 'inbox', 'users', 'settings', 'tasks', 'taskLogs', 'storage', 'notices']) {
      await visit(tenant, 'dictionaries')
      await expect(tenant.locator('nav button[title="用户管理"]')).toHaveCount(0)
      await visit(tenant, key, 'home')
      await expect(tenant).toHaveURL(/#\/home$/)
    }

    await visit(tenant, 'security')
    const inputs = tenant.locator('main .arco-input-number input')
    await expect(inputs).toHaveCount(3)
    await inputs.first().fill('21')
    await inputs.first().blur()
    const [response] = await Promise.all([
      tenant.waitForResponse(r => r.url().endsWith('/api/v1/system/security') && r.request().method() === 'PUT'),
      tenant.getByRole('button', { name: '保存策略', exact: true }).click(),
    ])
    assert.equal(response.status(), 200)
    assert.deepEqual(Object.keys(response.request().postDataJSON()).sort(), ['idleMinutes', 'maxSessions', 'sessionMinutes'])
    await visit(tenant, 'home')
    await visit(tenant, 'security')
    await expect(inputs.first()).toHaveValue('21')
    await logout(tenant)
  } finally {
    await tenant.close()
  }
}
