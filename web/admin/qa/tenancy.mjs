import assert from 'node:assert/strict'

// 通过平台页面开通租户，核对表单实际提交的套餐权限和续期时间。
async function createTenant(page, tenantUser, visit, expect) {
  const modal = page.locator('.arco-modal:visible')
  async function save(route, method) {
    const [response] = await Promise.all([
      page.waitForResponse(r => r.url().endsWith('/api/v1/system/' + route) && r.request().method() === method),
      modal.locator('button.arco-btn-primary').click(),
    ])
    assert.equal(response.status(), 200)
    await expect(modal).toHaveCount(0)
    return response.request().postDataJSON()
  }
  await visit(page, 'plans')
  await page.getByText('新增套餐', { exact: true }).click()
  await modal.locator('.arco-form-item').filter({hasText:'套餐名称'}).locator('input').fill('仅字典测试套餐')
  await modal.getByPlaceholder('standard').fill('vue_dictionary')
  await modal.getByText('组织权限', { exact: true }).click()
  const plan = await save('plans', 'POST')
  assert.deepEqual(plan.features, ['dictionaries'])
  await visit(page, 'tenants')
  await page.getByText('新增租户', { exact: true }).click()
  await modal.locator('.arco-form-item').filter({hasText:'租户名称'}).locator('input').fill('受限测试租户')
  await modal.getByPlaceholder('factory_a').fill('vue_limited')
  await modal.getByPlaceholder('规范小写 UUID').fill(tenantUser.subject)
  const tenant = await save('tenants', 'POST')
  assert.equal(tenant.planId, plan.id)
  await page.getByText('编辑续期', { exact: true }).click()
  await modal.getByText('续期一年', { exact: true }).click()
  const renewed = await save('tenants/vue_limited', 'PUT')
  assert.equal(Date.parse(renewed.expiresAt) - Date.parse(tenant.expiresAt), 365 * 86400000)
  await expect(page.locator('main')).toContainText('仅字典测试套餐')
}

export async function testTenant({ page, expect, login, open, logout, visit, tenantUser, activateAccount }) {
  await createTenant(page, tenantUser, visit, expect)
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
    await activateAccount(tenant, 'vue_limited')
    await visit(tenant, 'dictionaries')
    await visit(tenant, 'users', 'home')
    await logout(tenant)
  } finally {
    await tenant.close()
  }
}
