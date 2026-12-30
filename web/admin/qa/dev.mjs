// 仅在本轮隔离管理实例上运行。禁止采集一次性凭据、完整响应或凭据弹窗截图。
export async function testDev({ page, go, expect }) {
  const suffix = Date.now().toString(36)
  const app = '验收应用' + suffix
  const task = '验收巡检' + suffix
  const plan = '验收台账' + suffix
  const table = 'asset_' + suffix
  const main = page.locator('main[data-page]')
  const drawer = page.locator('.arco-drawer:visible')
  const save = drawer.locator('.arco-drawer-footer button.arco-btn-primary')
  const row = (name) => main.locator('tr').filter({ hasText: name })
  const action = (scope, label) => scope.getByText(label, { exact: true }).click()
  const confirm = async (record, label) => {
    await action(record, label)
    const button = page.locator('.arco-popconfirm-footer:visible button.arco-btn-primary')
    await button.click()
    await expect(button).toBeHidden()
  }
  const remove = async (name) => {
    await confirm(row(name), '删除')
    await expect(row(name)).toHaveCount(0)
  }
  const acknowledge = async () => {
    const modal = page.locator('.arco-modal:visible')
    // 仅验证展示区域是否出现，切勿读取、打印或持久化密钥。
    await expect(modal.locator('.key')).toHaveCount(2)
    await action(modal, '我已保存')
    await expect(page.locator('.arco-modal .key')).toHaveCount(0)
  }

  await go('applications')
  await action(main, '新增应用')
  await drawer.getByPlaceholder('请输入应用名称').fill(app)
  await save.click()
  await acknowledge()
  await confirm(row(app), '重置密钥')
  await acknowledge()
  await remove(app)

  await go('tasks')
  await action(main, '新增任务')
  await drawer.getByPlaceholder('请输入任务名称').fill(task)
  await action(drawer, 'Cron 表达式')
  await expect(drawer.locator('.arco-form-item').filter({ hasText: '依次填写' }).locator('input')).toHaveValue('0 0 8 * * *')
  await action(drawer, '固定频率')
  await save.click()
  await action(row(task), '执行一次')
  await expect(page.locator('main[data-page="taskLogs"]')).toBeVisible()
  await confirm(row(task), '停止')
  await expect(row(task).getByText('已停止', { exact: true })).toBeVisible()
  await confirm(row(task), '重试')
  const retry = row(task).filter({ hasText: '重试' }).filter({ hasText: '待执行' })
  await confirm(retry, '停止')
  await expect(row(task).filter({ hasText: '已停止' })).toHaveCount(2)
  await go('tasks')
  await remove(task)

  await go('generator')
  await action(main, '新增方案')
  const field = label => drawer.locator('.arco-form-item').filter({ hasText: label }).locator('input')
  await field('方案名称').fill(plan)
  await field('实体类名').fill('Device' + suffix)
  await action(drawer, '表结构 JSON')
  const schema = drawer.locator('textarea:visible')
  const input = JSON.parse(await schema.inputValue())
  input.table = table
  input.columns.push({ name: 'note', type: 'TEXT', nullable: true })
  await schema.fill(JSON.stringify(input))
  await action(drawer, '同步结构')
  await expect(field('表名')).toHaveValue(table)
  await expect(drawer.getByText(/已同步 5 列/)).toBeVisible()
  await save.click()
  await action(row(plan), '预览')
  await expect(drawer.locator('pre')).not.toBeEmpty()
  const archive = page.waitForEvent('download')
  await save.click()
  const result = await archive
  expect(result.suggestedFilename()).toBe(table + '.zip')
  expect(await result.failure()).toBeNull()
  await result.delete()
  await action(drawer, '关闭')
  await remove(plan)
}
