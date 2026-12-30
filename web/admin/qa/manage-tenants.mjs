import assert from 'node:assert/strict'

// 通过新版平台管理员页面开通仅字典租户。仅在浏览器测试启动的本机独立实例上运行。
export async function createTenant({ page, expect, visit, tenantUser }) {
  assert.match(new URL(page.url()).origin, /^http:\/\/127\.0\.0\.1:\d+$/)
  const main = page.locator('main[data-page]')
  const drawer = page.locator('.arco-drawer:visible')
  const modal = page.locator('.arco-modal:visible')
  const row = name => main.locator('tr').filter({ hasText: name })
  const click = (where, text) => where.getByText(text, { exact: true }).click()
  const field = label => drawer.getByPlaceholder(label, { exact: true })
  const team = '协作测试套餐'
  const limited = '仅字典测试套餐'
  const tenant = '受限测试租户'
  const save = async (path, method, text = '保存', where = drawer) => {
    const [response] = await Promise.all([
      page.waitForResponse(r => r.url().endsWith('/api/v1/system/' + path) && r.request().method() === method),
      where.getByRole('button', { name: text, exact: true }).click(),
    ])
    assert.equal(response.status(), 200)
    await expect(where).toBeHidden()
    if (method !== 'DELETE') return response.request().postDataJSON()
  }
  const act = async (name, path, action) => {
    await click(row(name), action)
    await save(path, action === '删除' ? 'DELETE' : 'PUT', '确认' + action, modal)
    if (action === '删除') await expect(row(name)).toHaveCount(0)
    else await expect(row(name)).toContainText('已' + action)
  }
  const details = async (name, value) => {
    await click(row(name), '详情')
    await expect(drawer).toContainText(value)
    await drawer.locator('.arco-drawer-close-btn').click()
    await expect(drawer).toBeHidden()
  }

  await visit(page, 'plans')
  for (const [id, name] of [['vue_dictionary', limited], ['vue_team', team]]) {
    await click(main, '新增套餐')
    await field('请输入套餐标识').fill(id)
    await field('请输入套餐名称').fill(name)
    if (name === limited) await click(drawer, '组织与权限')
    const body = await save('plans', 'POST')
    if (name === limited) assert.deepEqual(body.features, ['dictionaries'])
    await expect(row(name)).toContainText('已启用')
  }
  await click(row(team), '编辑')
  await field('选填套餐说明').fill('协作成员管理')
  await save('plans/vue_team', 'PUT')
  await details(team, '协作成员管理')
  await visit(page, 'tenants')
  const create = async () => {
    await click(main, '新增租户')
    await field('请输入租户标识').fill('vue_limited')
    await field('请输入租户名称').fill(tenant)
    await field('请输入管理员标识').fill(tenantUser.subject)
    await field('选填联系人').fill('测试联系人')
    await field('选填联系电话').fill('12345678')
    const body = await save('tenants', 'POST')
    assert.equal(Object.hasOwn(body, 'members'), false)
    await expect(row(tenant)).toContainText('已启用')
    return body
  }
  const path = 'tenants/vue_limited'
  await create()
  await act(tenant, path, '停用')
  await act(tenant, path, '删除')
  const initial = await create()
  assert.equal(initial.planId, 'vue_team')
  const filter = main.getByPlaceholder('搜索租户名称、标识或联系人')
  await filter.fill('不存在的名称')
  await expect(row(tenant)).toHaveCount(0)
  await filter.fill('测试联系人')
  await click(row(tenant), '编辑')
  await field('选填联系电话').fill('23456789')
  await save(path, 'PUT')
  await details(tenant, '23456789')
  await click(row(tenant), '续期')
  await click(drawer, '90 天')
  const renewed = await save(path, 'PUT', '确认续期')
  assert.equal(Date.parse(renewed.expiresAt) - Date.parse(initial.expiresAt), 90 * 86400000)
  await click(row(tenant), '变更套餐')
  await expect(drawer).toContainText('收回 · 组织与权限')
  const switched = await save(path, 'PUT', '确认变更')
  assert.equal(switched.expiresAt, renewed.expiresAt)
  await expect(row(tenant)).toContainText(limited)
  await act(tenant, path, '停用')
  await act(tenant, path, '启用')
  await visit(page, 'plans')
  await act(team, 'plans/vue_team', '停用')
  await act(team, 'plans/vue_team', '删除')
  await act(limited, 'plans/vue_dictionary', '停用')
  await expect(row(limited).getByText('删除', { exact: true })).toHaveClass(/disabled/)
  await act(limited, 'plans/vue_dictionary', '启用')
  await row(limited).locator('[title="查看租户"]').click()
  await expect(main).toHaveAttribute('data-page', 'tenants')
  await expect(main.locator('.arco-select').filter({ hasText: limited })).toBeVisible()
  await expect(row(tenant)).toContainText(limited)
}
