import assert from 'node:assert/strict'
import { createTenant } from './manage-tenants.mjs'

export async function testTenant({ page, expect, login, open, logout, visit, tenantUser, activateAccount }) {
  await createTenant({ page, expect, visit, tenantUser })
  const tenant = await open()
  try {
    await login(tenant, tenantUser)
    await expect(tenant.locator('main h1')).toContainText('欢迎回来')
    await expect(tenant.locator('main a[href$="/inbox"], main a[href$="/files"]')).toHaveCount(0)
    await expect(tenant.getByRole('button', { name: '消息中心', exact: true })).toHaveCount(0)
    await expect(tenant.locator('.categories')).not.toContainText('开发管理')

    // 从另一个已授权页面进入，防止把导航前仍显示的工作台误判为拦截成功。
    for (const key of ['files', 'inbox', 'users', 'settings', 'tasks', 'taskLogs', 'storage', 'notices', 'tenants', 'plans', 'sms', 'mail', 'smsLogs']) {
      await visit(tenant, 'dictionaries')
      await expect(tenant.locator('nav button[title="用户管理"]')).toHaveCount(0)
      await visit(tenant, key, 'home')
      await expect(tenant).toHaveURL(/#\/home$/)
    }

    await visit(tenant, 'accountPolicy')
    await expect(tenant.locator('main .arco-switch')).toHaveCount(0)
    await expect(tenant.locator('main .arco-input-number input')).toHaveCount(5)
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
    if (activateAccount) await activateAccount(tenant, 'vue_limited')
    await logout(tenant)
  } finally {
    await tenant.close()
  }
}
