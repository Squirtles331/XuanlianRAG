import { randomUUID } from 'node:crypto'

export async function testAccess({page, go, expect, open, logout, memberUser}) {
  const named = (root, name) => root.getByText(name, {exact:true})
  const main = page.locator('main')
  await go('accountPolicy')
  const length = main.locator('.arco-input-number input').first()
  await length.fill('13')
  await length.blur()
  await main.locator('.arco-switch').click()
  await named(main,'保存登录配置').click()
  await expect(named(page,'登录配置已保存')).toBeVisible()
  const challenge = await open()
  try {
    const captcha = challenge.locator('.verification img')
    await expect(captcha).toBeVisible()
    await expect.poll(()=>captcha.evaluate(image=>image.naturalWidth)).toBeGreaterThan(0)
    const original = await captcha.getAttribute('src')
    await challenge.getByRole('button',{name:'更换验证码'}).click()
    await expect.poll(async()=>captcha.evaluate((image,previous)=>image.naturalWidth>0 && image.src!==previous,original)).toBe(true)
  } finally {
    await challenge.close()
  }
  await go('profile')
  await named(main,'刷新会话').click()
  await expect(named(page,'会话已刷新')).toBeVisible()
  await go('accountPolicy')
  await expect(length).toHaveValue('13')
  await named(main,'恢复默认配置').click()
  await named(page.locator('.arco-popconfirm'),'确认恢复').click()
  await expect(named(page,'已恢复默认登录配置')).toBeVisible()
  await expect(main.locator('.arco-switch')).not.toHaveClass(/arco-switch-checked/)
  if (!memberUser) return

  await go('users')
  await named(page.locator('tr').filter({hasText:'验证成员'}),'重置密码').click()
  const modal = page.locator('.arco-modal:visible')
  const temporary = 'A1' + randomUUID()
  const changed = 'B2' + randomUUID()
  const final = 'C3' + randomUUID()
  await modal.locator('#account-username').fill('fixture.member')
  await modal.locator('#account-new').fill(temporary)
  await modal.locator('#account-confirm').fill(temporary)
  await named(modal,'确认重置').click()
  await expect(named(page,'已重置密码')).toBeVisible()
  const member = await open()
  try {
    const signIn = async (password, replacement) => {
      await member.getByRole('button',{name:'凭据登录',exact:true}).click()
      await member.locator('#access').fill(memberUser.browser.token)
      await member.locator('#password').fill(password)
      if (replacement) {
        await member.locator('#replacement').fill(replacement)
        await member.locator('#confirmation').fill(replacement)
      }
      await member.locator('.login button[type=submit]').click()
    }
    await signIn(temporary)
    await expect(member.locator('#replacement')).toBeVisible()
    await signIn(temporary,changed)
    await expect(member.locator('main[data-page=home]')).toBeVisible()
    await member.evaluate(()=>{location.hash='#/profile'})
    await named(member,'修改账号密码').click()
    const dialog = member.locator('.arco-modal:visible')
    await dialog.locator('#account-current').fill('D4' + randomUUID())
    await dialog.locator('#account-new').fill(final)
    await dialog.locator('#account-confirm').fill(final)
    await named(dialog,'保存密码').click()
    await expect(named(member,'请核对本机管理密码')).toBeVisible()
    await expect(member.locator('main[data-page=profile]')).toBeVisible()
    await dialog.locator('#account-current').fill(changed)
    await dialog.locator('#account-new').fill(final)
    await dialog.locator('#account-confirm').fill(final)
    await named(dialog,'保存密码').click()
    await expect(member.locator('.login')).toBeVisible()
    await signIn(final)
    await expect(member.locator('main[data-page=home]')).toBeVisible()
    await logout(member)
  } finally {
    await member.close()
  }
  await page.getByRole('button',{name:'刷新当前页面'}).click()
  await expect(page.getByRole('button',{name:'刷新当前页面'})).toBeEnabled()
}
