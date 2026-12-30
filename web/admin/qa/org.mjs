// 只在独立的本机测试实例使用第二个登记主体。未授予成员写权限。
export async function testOrg({ page, go, expect, subject }) {
  const drawer = page.locator('.arco-drawer:visible')
  const modal = page.locator('.arco-modal:visible')
  const text = (scope, label) => scope.getByText(label, { exact: true })
  const create = async (kind, id, name) => {
    await text(page, '新增' + kind).click()
    await expect(drawer).toBeVisible()
    await drawer.locator('input').nth(0).fill(id)
    await drawer.locator('input').nth(1).fill(name)
  }
  const select = async (label, option) => {
    await drawer.locator('.arco-form-item').filter({ hasText: label }).locator('.arco-select').click()
    await page.locator('.arco-select-option:visible').filter({ hasText: option }).click()
    await drawer.locator('.arco-drawer-title').click()
  }
  const save = async (name) => {
    await text(drawer, '保存').click()
    await expect(drawer).toHaveCount(0)
    await expect(page.locator('main').getByText(name, { exact: true }).first()).toBeVisible()
  }

  await go('departments')
  await create('部门', 'ui_dept', '验证部门')
  await save('验证部门')
  await text(page.locator('main'), '导入').click()
  const rows = [{ id: 'extra_dept', name: '虚构导入部门', enabled: true, parentId: '', sort: 20 }]
  await modal.locator('input[type=file]').setInputFiles({
    name: 'departments.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify({rows})),
  })
  await expect(modal).toContainText('虚构导入部门')
  await text(modal, '确认追加').click()
  await expect(modal).toHaveCount(0)
  await expect(page.locator('main')).toContainText('虚构导入部门')
  await text(page.locator('main'), '导出').click()
  const exporting = page.waitForEvent('download')
  await text(modal, '下载 JSON').click()
  const exported = await exporting
  expect(exported.suggestedFilename()).toMatch(/^departments-.*\.json$/)
  await exported.delete()

  await go('dictionaries')
  await create('字典', 'ui_dict', '验证字典')
  await save('验证字典')
  await expect(page.locator('main .gi-table')).toBeVisible()
  await text(page, '新增字典项').click()
  await modal.locator('input').nth(0).fill('试制中')
  await modal.locator('input').nth(1).fill('pilot')
  await text(modal, '保存').click()
  await expect(modal).toHaveCount(0)
  await expect(text(page, '试制中')).toBeVisible()
  await text(page, '查看生效选项').click()
  await expect(modal).toContainText('试制中')
  await expect(modal).toContainText('pilot')
  await page.keyboard.press('Escape')
  await expect(modal).toHaveCount(0)

  await go('menus')
  await create('菜单', 'ui_dict_page', '验证字典页')
  await select('关联页面', '字典管理')
  await save('验证字典页')

  await go('roles')
  await create('角色', 'ui_reader', '字典观察员')
  const permission = drawer.locator('.permission').filter({ hasText: '验证字典页' })
  await text(permission, '验证字典页').click()
  await expect(permission.locator('input[type=checkbox]').first()).toBeChecked()
  await expect(permission.locator('input[type=checkbox]').last()).not.toBeChecked()
  await select('数据范围', '本部门及下级')
  await save('字典观察员')

  await go('users')
  await create('用户', subject, '验证成员')
  await select('所属部门', '验证部门')
  await select('分配角色', '字典观察员')
  await save('验证成员')
  const member = page.locator('tr').filter({ hasText: '验证成员' })
  await expect(member).toContainText('验证部门')
  await expect(member).toContainText('字典观察员')
  await go('roles')
  const role = page.locator('tr').filter({ hasText: '字典观察员' })
  await text(role, '编辑').click()
  await expect(drawer).toContainText('本部门及下级')
  await text(drawer, '取消').click()
  await expect(drawer).toHaveCount(0)
  for (const action of ['移除角色','分配角色']) {
    await text(role,'分配').click()
    await text(modal,action).click()
    await modal.locator('.arco-select').last().click()
    await page.locator('.arco-select-option:visible').filter({hasText:'验证成员'}).click()
    await modal.locator('.arco-modal-title').click()
    await text(modal,'应用更改').click()
    await expect(modal).toHaveCount(0)
  }
  await go('users')
  await expect(member).toContainText('字典观察员')
}
