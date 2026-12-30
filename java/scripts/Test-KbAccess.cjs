'use strict'

// 仅在独立虚构实例中调用。所有口令随机产生，不保存令牌、口令或完整响应。
const assert = require('node:assert/strict')
const crypto = require('node:crypto')

module.exports = async ({ page, api, mode, systemUsers, freshPage, site, check, nav, request, submit, field, button, shot }) => {
  check('password-policy')
  await nav('密码与登录配置')
  if (mode === 'main') {
    await field('最短密码长度').fill('14')
    await field('密码有效期（天）').fill('60')
    await request('PUT', () => button('保存登录配置').click(), '/accountPolicy')
  }
  assert.equal(await field('最短密码长度').inputValue(), '14')
  assert.equal(await field('密码有效期（天）').inputValue(), '60')
  await shot('account-policy')
  if (mode === 'reopen') {
    await button('恢复默认配置').click()
    await submit('DELETE')
    assert.equal(await field('最短密码长度').inputValue(), '12')
  }
  check('rotate-session')
  await nav('个人中心')
  await request('POST', () => button('刷新会话').click(), '/refresh')
  await nav('角色管理')
  if (mode !== 'main') return

  check('role-scope-and-buttons')
  const row = name => page.locator('tbody tr').filter({ hasText: name })
  await button('新增角色').click()
  await field('角色标识').fill('scoped')
  await field('角色名称').fill('本人档案维护员')
  for (const target of ['用户管理', '字典管理']) {
    await page.locator('.permissions').filter({ hasText: target }).locator('input').first().check()
  }
  await field('允许编辑字典管理').check()
  await field('数据范围').selectOption('SELF')
  await field('编辑字典').uncheck()
  await field('删除字典').uncheck()
  await page.locator('.ac-role').scrollIntoViewIfNeeded()
  await shot('role-access')
  await submit('POST')

  await nav('用户管理')
  const user = systemUsers[7]
  await button('新增用户').click()
  await field('用户标识').fill(user.subject)
  await field('用户姓名').fill('测试成员甲')
  await field('本人档案维护员').check()
  await submit('POST')
  check('password-reset-and-first-use')
  const password = () => crypto.randomBytes(20).toString('base64url') + 'Z7'
  const temp = password(), changed = password()
  await button('重置密码', row('测试成员甲')).click()
  await field('临时密码').fill(temp)
  await field('再次输入密码').fill(temp)
  await submit('PUT')

  const tab = await freshPage()
  async function signIn(pass, code, replacement) {
    await tab.locator('#token').fill(user.browser.token)
    await tab.locator('#guard-password').fill(pass)
    if (replacement) await tab.locator('#guard-replacement').fill(replacement)
    const [res] = await Promise.all([
      tab.waitForResponse(r => r.url() === api + '/login'),
      tab.locator('#login-button').click(),
    ])
    assert.equal(res.status(), code)
    await tab.locator('#login-button:enabled').waitFor({ state: 'attached' })
    assert.equal(await tab.locator('#guard-password').inputValue(), '')
    if (code === 200) await tab.locator('#workspace[aria-busy=false]').waitFor()
  }
  try {
    await tab.goto(site + '/system/')
    await signIn(temp, 422)
    await tab.locator('#guard-replacement').waitFor()
    await signIn(temp, 200, changed)
    await button('用户管理', tab.locator('#navigation')).click()
    await tab.locator('#panel[data-page=users]').waitFor()
    assert.equal(await tab.locator('tbody tr').count(), 1)
    assert.match(await tab.locator('tbody tr').innerText(), /测试成员甲/)
    await button('字典管理', tab.locator('#navigation')).click()
    await tab.locator('#panel[data-page=dictionaries]').waitFor()
    assert.equal(await button('新增字典', tab).count(), 1)
    assert.equal(await button('编辑', tab).count(), 0)
    assert.equal(await button('删除', tab).count(), 0)

    check('password-change-and-relogin')
    await button('个人中心', tab.locator('#navigation')).click()
    await button('修改管理密码', tab).click()
    const latest = password()
    for (const [key, value] of [['当前管理密码', changed], ['新管理密码', latest], ['再次输入密码', latest]]) {
      await tab.locator('#editor').getByLabel(key, { exact: true }).fill(value)
    }
    await tab.locator('#submit-editor').click()
    await tab.locator('#login').waitFor()
    await signIn(changed, 401)
    await signIn(latest, 200)
    await tab.locator('#logout').click()
    await tab.locator('#login').waitFor()
  } finally {
    await tab.context().close()
  }
  await nav('用户管理')
  await button('删除', row('测试成员甲')).click()
  await submit('DELETE')
  await nav('角色管理')
  await button('删除', row('本人档案维护员')).click()
  await submit('DELETE')

  check('platform-captcha')
  await nav('密码与登录配置')
  await field('登录时启用图形验证码').check()
  await request('PUT', () => button('保存登录配置').click(), '/accountPolicy')
  const challenge = await freshPage()
  try {
    await challenge.goto(site + '/system/')
    const image = challenge.locator('#guard-png')
    await image.waitFor()
    await image.evaluate(img => img.decode())
    assert.equal(await image.evaluate(img => img.naturalWidth), 144)
    const previous = await image.getAttribute('src')
    await Promise.all([challenge.waitForResponse(r => r.url() === api + '/captcha'), challenge.locator('#guard-reload').click()])
    await challenge.waitForFunction(old => document.getElementById('guard-png').getAttribute('src') !== old, previous)
  } finally {
    await challenge.context().close()
    await field('登录时启用图形验证码').uncheck()
    await request('PUT', () => button('保存登录配置').click(), '/accountPolicy')
  }
}
