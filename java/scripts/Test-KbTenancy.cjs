'use strict'

// 仅由 Test-KbSystem 调用。平台、两名租户管理员各自登录独立浏览器上下文，
// 只操作测试实例的虚构主体，凭据与会话只在内存中用于同源校验。
const assert = require('node:assert/strict')

module.exports = async function checkTenancy({
  page, api, mode, check, nav, submit, field, button, shot, freshPage, systemUsers, site,
}) {
  const create = mode === 'main'
  const units = [
    { id: 'casting', name: '铸造一厂', plan: '基础套餐', value: 'cast', label: '待浇注' },
    { id: 'assembly', name: '总装二厂', plan: '专业套餐', value: 'fit', label: '待装配' },
  ]
  const row = name => page.locator('.tn-row').filter({ hasText: name })
  const action = async (name, operation, method = 'PUT') => {
    await button(operation, row(name)).click()
    await submit(method)
  }
  async function inspectList(name) {
    assert.equal(await page.locator('.tn-row').count(), 2)
    await shot(name)
    await page.setViewportSize({ width: 390, height: 844 })
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    await shot(name + '-mobile')
    await page.setViewportSize({ width: 1380, height: 900 })
  }

  check('tenant-plans')
  await nav('租户套餐')
  if (create) {
    for (const [id, name, max] of [['team', '基础套餐', 2], ['plus', '专业套餐', 4]]) {
      await button('新增套餐').click()
      await field('套餐标识').fill(id)
      await field('套餐名称').fill(name)
      await field('人数上限').fill(String(max))
      await field('组织与权限').check()
      await field('字典管理').check()
      if (id === 'plus') await field('系统配置').check()
      await submit('POST')
    }
    await button('编辑', row('基础套餐')).click()
    await field('套餐说明').fill('双人协作')
    await submit('PUT')
  }
  await button('详情', row('基础套餐')).click()
  assert.match(await page.locator('.tn-detail').innerText(), /双人协作/)
  await page.locator('#cancel-editor').click()
  await inspectList('plans')

  check('tenant-provisioning')
  await nav('租户管理')
  if (create) {
    for (const [index, unit] of units.entries()) {
      await button('新增租户').click()
      await field('租户标识').fill(unit.id)
      await field('租户名称').fill(unit.name)
      await field('管理员标识').fill(systemUsers[index].subject)
      await field('租户套餐').selectOption('team')
      await submit('POST')
    }
    await button('变更套餐', row('总装二厂')).click()
    await field('租户套餐').selectOption('plus')
    assert.match(await page.locator('.tn-impact').innerText(), /新增.*系统配置/)
    await submit('PUT')
    const original = await row('铸造一厂').locator('time').getAttribute('datetime')
    await button('续期', row('铸造一厂')).click()
    await button('90 天').click()
    await submit('PUT')
    const renewed = await row('铸造一厂').locator('time').getAttribute('datetime')
    assert.equal(Date.parse(renewed) - Date.parse(original), 90 * 86400000)
  }
  await field('筛选租户套餐').selectOption('plus')
  assert.equal(await page.locator('.tn-row').count(), 1)
  assert.equal(await row('总装二厂').count(), 1)
  await button('重置', page.locator('.tn-tools')).click()
  for (const unit of units) assert.ok((await row(unit.name).innerText()).includes(unit.plan))
  if (!create) assert.match(await row('铸造一厂').innerText(), /2 \/ 2 人/)

  // 统一等待当前页收到预期接口的成功响应，并且完成该响应触发的重绘。
  async function via(tab, method, suffix, click) {
    const [response] = await Promise.all([
      tab.waitForResponse(r => r.url() === api + suffix && r.request().method() === method),
      click(),
    ])
    assert.equal(response.status(), 200)
    if (suffix === '/logout') await tab.locator('#login').waitFor()
    else await tab.locator('#workspace[aria-busy=false]').waitFor()
    return response
  }
  const tabs = []
  async function signIn(index) {
    const unit = units[index]
    const user = systemUsers[index]
    const tab = await freshPage()
    tabs.push(tab)
    await tab.goto(site + '/system/')
    await tab.locator('#token').fill(user.browser.token)
    const login = await via(tab, 'POST', '/login', () => tab.locator('#login-button').click())
    const data = (await login.json()).data
    assert.equal(data.tenant.name, unit.name)
    assert.equal(data.tenant.planName, unit.plan)
    assert.equal(data.tenancy, null)
    assert.equal(data.admin, true)
    const menu = tab.locator('#navigation')
    for (const name of ['租户管理', '租户套餐', '应用管理', '代码生成', '任务管理', '短信配置', '邮件配置']) {
      assert.equal(await button(name, menu).count(), 0)
    }
    assert.equal(await button('系统配置', menu).count(), index)
    const session = await login.headerValue('x-system-session')
    assert.ok(session)
    return {
      unit, user, tab, session,
      visit: name => via(tab, 'GET', '', () => button(name, menu).click()),
      field: name => tab.getByLabel(name, { exact: true }),
      button: name => button(name, tab),
      submit: (method, suffix) => via(tab, method, suffix, () => tab.locator('#submit-editor').click()),
      logout: () => via(tab, 'DELETE', '/logout', () => tab.locator('#logout').click()),
    }
  }

  // 管理界面不提供越权按钮。直接从同源测试页发送请求，确认服务器也会拒绝。
  // 只返回断言需要的版本、状态码或字典值，不把请求头和完整响应记录到报告中。
  async function probe(actor, expected, suffix = '', data, headers = {}) {
    const result = await actor.tab.evaluate(async ({ url, token, session, data, headers }) => {
      const response = await fetch(url, {
        mode: 'same-origin', credentials: 'omit', redirect: 'error', cache: 'no-store',
        method: data ? 'POST' : 'GET', body: data && JSON.stringify(data),
        headers: { Authorization: 'Bearer ' + token, 'X-System-Session': session,
          ...(data && { 'Content-Type': 'application/json' }), ...headers },
      })
      const payload = (await response.json()).data
      if (!response.ok) return { status: response.status, empty: payload == null }
      return { status: response.status, version: payload.revision, values: payload.items?.map(item => item.value) }
    }, { url: api + suffix, token: actor.user.browser.token, session: actor.session, data, headers })
    assert.equal(result.status, expected)
    if (expected !== 200) assert.ok(result.empty)
    return result
  }

  async function dictionary(actor) {
    const { unit, tab, visit, field, button, submit } = actor
    await visit('字典管理')
    if (create) {
      assert.equal(await tab.locator('tbody tr').count(), 0)
      await button('新增字典').click()
      await field('字典标识').fill('shared_state')
      await field('字典名称').fill('工序状态')
      await button('添加选项').click()
      await field('选项名称').fill(unit.label)
      await field('选项编码').fill(unit.value)
      await submit('POST', '/dictionaries')
    }
    assert.equal(await tab.locator('tbody tr').count(), 1)
    assert.ok((await tab.locator('tbody tr').innerText()).includes(unit.label))
  }

  try {
    check('tenant-admin-login')
    const a = await signIn(0)
    const b = await signIn(1)
    await a.visit('登录安全')
    assert.equal(await a.field('连续失败次数').count(), 0)
    assert.equal(await a.field('暂停登录时长（秒）').count(), 0)
    assert.match(await a.tab.locator('#panel').innerText(), /由平台统一管理/)
    await a.field('空闲时限（分钟）').fill('15')
    await via(a.tab, 'PUT', '/security', () => a.button('保存策略').click())
    assert.equal(await a.field('空闲时限（分钟）').inputValue(), '15')
    await a.button('恢复默认策略').click()
    await a.submit('DELETE', '/security')
    assert.equal(await a.field('空闲时限（分钟）').inputValue(), '30')
    check('tenant-same-key-dictionaries')
    await dictionary(a)
    await dictionary(b)
    const options = '/dictionaries/shared_state/options'
    for (const actor of [a, b]) assert.deepEqual((await probe(actor, 200, options)).values, [actor.unit.value])
    await nav('字典管理')
    assert.equal(await page.locator('tbody tr').filter({ hasText: '工序状态' }).count(), 0)

    check('tenant-server-isolation')
    await probe(a, 401, '', undefined, { 'X-System-Session': b.session })
    await probe(a, 400, '', undefined, { 'X-Tenant-Id': b.unit.id })
    const current = await probe(b, 200)
    const version = { 'If-Match': '"' + current.version + '"' }
    await probe(b, 403, '/plans', {
      id: 'extra', name: '额外套餐', description: '', features: ['organization'], enabled: true, maxUsers: 3,
    }, version)
    await probe(b, 409, '/users', {
      id: a.user.subject, name: '测试成员', departmentId: '', roleIds: [], enabled: true,
    }, version)
    assert.equal((await probe(b, 200)).version, current.version)

    check('tenant-seat-count')
    await a.visit('用户管理')
    if (create) {
      await a.button('新增用户').click()
      await a.field('用户标识').fill(systemUsers[2].subject)
      await a.field('用户姓名').fill('铸造成员')
      await a.submit('POST', '/users')
    }
    assert.equal(await a.tab.locator('tbody tr').filter({ hasText: '铸造成员' }).count(), 1)
    await b.visit('用户管理')
    assert.equal(await b.tab.locator('tbody tr').count(), 0)
    // 人数变动会推进平台快照的版本，重新取数后再修改套餐。
    await nav('租户管理')
    assert.match(await row('铸造一厂').innerText(), /2 \/ 2 人/)
    assert.match(await row('总装二厂').innerText(), /1 \/ 4 人/)
    await inspectList('tenants')

    if (create) {
      check('tenant-plan-feature-change')
      await nav('租户套餐')
      // 保持管理员登录，收回后再恢复一个功能，核对下一次读请求得到的实时权限。
      for (const enabled of [false, true]) {
        await button('编辑', row('专业套餐')).click()
        await field('系统配置').setChecked(enabled)
        await submit('PUT')
        const response = await b.visit('用户管理')
        assert.equal((await response.json()).data.writable.includes('settings'), enabled)
        assert.equal(await button('系统配置', b.tab.locator('#navigation')).count(), Number(enabled))
      }
      check('tenant-plan-revocation')
      await action('基础套餐', '停用')
      assert.ok(await button('删除', row('基础套餐')).isDisabled())
      await probe(a, 403)
      assert.deepEqual((await probe(b, 200, options)).values, [b.unit.value])
      await action('基础套餐', '启用')
      // 套餐恢复时旧会话仍须重新登录，避免停用期间遗留的会话被重新激活。
      await probe(a, 401)
      const [denied] = await Promise.all([
        a.tab.waitForResponse(r => r.url() === api && r.request().method() === 'GET'),
        button('用户管理', a.tab.locator('#navigation')).click(),
      ])
      assert.equal(denied.status(), 401)
      await a.tab.locator('#login').waitFor()
      await b.logout()
    } else {
      check('tenant-remove-private-data')
      await a.button('删除').click()
      await a.submit('DELETE', '/users/' + systemUsers[2].subject)
      for (const actor of [a, b]) {
        await actor.visit('字典管理')
        await actor.button('删除').click()
        await actor.submit('DELETE', '/dictionaries/shared_state')
        await actor.logout()
      }
      check('tenant-remove-bindings')
      await nav('租户管理')
      assert.match(await row('铸造一厂').innerText(), /1 \/ 2 人/)
      for (const unit of units) {
        await action(unit.name, '停用')
        await action(unit.name, '删除', 'DELETE')
      }
      assert.equal(await page.locator('.tn-row').count(), 0)
      await nav('租户套餐')
      for (const unit of units) {
        await action(unit.plan, '停用')
        await action(unit.plan, '删除', 'DELETE')
      }
      assert.equal(await page.locator('.tn-row').count(), 0)
    }
  } finally {
    for (const tab of tabs) await tab.context().close()
  }
}
