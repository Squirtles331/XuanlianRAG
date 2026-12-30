import { Buffer } from 'node:buffer'

// 只对本轮隔离实例的虚构管理员执行。仅操作本次新建的文件、目录和公告。
export async function testContent({ page, go, expect }) {
  const suffix = Date.now().toString(36)
  const nick = '内容测试' + suffix
  const folder = '本机目录' + suffix
  const filename = '示例' + suffix + '.txt'
  const title = '公告检查' + suffix
  const body = '合成文字 <b>纯文本</b>'
  const main = page.locator('main[data-page]')
  const drawer = page.locator('.arco-drawer:visible')
  const modal = page.locator('.arco-modal:visible')
  const click = (where, text) => where.getByText(text, { exact: true }).click()
  const ok = async (where, text) => {
    await where.getByRole('button', { name: text, exact: true }).click()
    await expect(where).toBeHidden()
  }
  const file = name => main.locator('article.entry').filter({ hasText: name })
  const notice = main.locator('tr').filter({ hasText: title })
  const message = main.locator('article.item').filter({ hasText: title })

  await go('profile')
  const nickname = main.locator('input').first()
  const original = await nickname.inputValue()
  const saveProfile = async value => {
    await nickname.fill(value)
    await click(main, '保存资料')
    await expect(page.getByText('个人资料已保存', { exact: true }).last()).toBeVisible()
  }
  await saveProfile(nick)
  await go('storage')
  await expect(main.getByRole('switch')).toBeChecked()
  await click(main, '保存存储配置')
  await expect(page.getByText('存储配置已保存', { exact: true })).toBeVisible()
  await go('profile')
  await expect(nickname).toHaveValue(nick)
  await saveProfile(original)

  await go('files')
  await click(main, '新建文件夹')
  await modal.getByPlaceholder('文件夹名称').fill(folder)
  await ok(modal, '保存')
  await click(file(folder), folder)
  await click(main, '上传文件')
  await modal.locator('input[type=file]').setInputFiles({
    name: filename, mimeType: 'text/plain', buffer: Buffer.from(body),
  })
  await ok(modal, '上传')
  await main.getByTitle('网格', { exact: true }).click()
  await expect(main.locator('.grid')).toBeVisible()
  await click(file(filename), '预览')
  await expect(modal.locator('pre')).toHaveText(body)
  const download = page.waitForEvent('download')
  await ok(modal, '下载文件')
  const result = await download
  expect(result.suggestedFilename()).toBe(filename)
  await result.delete()
  await click(main.locator('nav.path'), '我的文件')
  await click(file(folder), '删除')
  await ok(modal, '确认移入')
  await main.locator('aside button').filter({ hasText: '回收站' }).click()
  await click(file(folder), '恢复')
  await expect(file(folder)).toHaveCount(0)
  await click(main.locator('nav.path'), '我的文件')
  await click(file(folder), '删除')
  await ok(modal, '确认移入')
  await main.locator('aside button').filter({ hasText: '回收站' }).click()
  await click(file(folder), '彻底删除')
  await modal.getByPlaceholder('输入完整名称确认删除').fill(folder)
  await ok(modal, '彻底删除')
  await expect(file(folder)).toHaveCount(0)

  await go('notices')
  await click(main, '新增公告')
  await drawer.getByPlaceholder('输入公告标题').fill(title)
  await drawer.getByPlaceholder('输入纯文本内容').fill(body)
  await ok(drawer, '保存草稿')
  await expect(notice).toContainText('草稿')
  await click(notice, '发布')
  await ok(modal, '确认发布')
  await expect(notice).toContainText('已发布')
  await go('inbox')
  await click(message, title)
  await expect(drawer.locator('article p')).toHaveText(body)
  await click(drawer, '标记已读')
  await expect(drawer.getByText('已读', { exact: true })).toBeVisible()
  await ok(drawer, '关闭')
  await go('notices')
  await click(notice, '撤回')
  await ok(modal, '确认撤回')
  await expect(notice).toContainText('草稿')
  await click(notice, '删除')
  await ok(modal, '确认删除')
  await expect(notice).toHaveCount(0)
}
