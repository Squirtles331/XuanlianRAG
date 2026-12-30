import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { Buffer } from 'node:buffer'

// 读取页面下载的模板，只使用虚构值。所有写入和导出都由本机真实接口完成。
export async function testChannels({page,go,expect}) {
  const main = page.locator('main[data-page]')
  const modal = page.locator('.arco-modal:visible')
  const drawer = page.locator('.arco-drawer:visible')
  const click = (where, text) => where.getByText(text,{exact:true}).click()
  const row = name => main.locator('tr').filter({hasText:name})
  const jsonFile = value => ({name:'import.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(value))})
  const download = async (where, name) => {
    const [file] = await Promise.all([page.waitForEvent('download'),click(where,name)])
    try { return await readFile(await file.path(),'utf8') } finally { await file.delete() }
  }
  const send = async (path, method, action) => {
    const [reply] = await Promise.all([
      page.waitForResponse(r=>new URL(r.url()).pathname.startsWith('/api/v1/system'+path) && r.request().method()===method),
      action(),
    ])
    assert.equal(reply.status(),200)
    await expect(page.getByRole('button',{name:'刷新当前页面'})).toBeEnabled()
  }
  for (const kind of ['sms','mail']) {
    await go(kind)
    await click(main,'导入配置')
    const sample = JSON.parse(await download(modal,'下载 JSON 模板'))
    assert.equal(sample.enabled,false)
    const input = modal.locator('input[type=file]')
    const config = {...sample,enabled:true}
    let unexpected=0
    const count = () => unexpected++
    page.on('request',count)
    try {
      const ref = kind==='sms'?'secretRef':'passwordRef'
      await input.setInputFiles(jsonFile({...sample,[ref]:'invalid'}))
      await expect(modal.getByText(/无法导入/)).toBeVisible()
      await input.setInputFiles(jsonFile(config))
      await expect(modal.getByText(/已读取 1 条/)).toBeVisible()
      await click(modal,'预览并编辑')
      await expect(drawer.getByPlaceholder('配置名称')).toHaveValue(config.name)
      assert.equal(unexpected,0)
    } finally { page.off('request',count) }
    await send('/'+kind,'POST',()=>click(drawer,'确认保存'))
    await expect(drawer).toBeHidden()
    const active = row(config.name)
    await expect(active).toContainText('默认')
    await expect(active).toContainText('已启用')
    page.on('request',count)
    try {
      await click(active,'预览')
      const preview = modal.locator('.channel-preview')
      await expect(preview).toContainText('A01')
      await modal.locator('textarea').fill(kind==='sms'?'巡检记录 ${device}':'仅预览虚构样例')
      await expect(preview).toContainText(kind==='sms'?'巡检记录 A01':'仅预览虚构样例')
      await click(modal,'关闭')
      await expect(modal).toBeHidden()
      assert.equal(unexpected,0)
    } finally { page.off('request',count) }
    const confirm = async (label,method) => {
      // 启停后行数据会先更新，确认浮层稍后才完成离场动画。
      await expect(page.locator('.arco-popconfirm:visible')).toHaveCount(0)
      await click(active,label)
      await send('/'+kind+'/',method,()=>page.locator('.arco-popconfirm:visible button.arco-btn-primary').click())
    }
    await confirm('停用','PUT')
    await expect(active).toContainText('已停用')
    await confirm('启用','PUT')
    await expect(active).toContainText('已启用')
    await confirm('删除','DELETE')
    await expect(active).toHaveCount(0)
  }

  await go('smsLogs')
  await click(main,'导入日志')
  const {rows:[delivery]} = JSON.parse(await download(modal,'下载 JSON 模板'))
  const input = modal.locator('input[type=file]')
  await input.setInputFiles(jsonFile({rows:[{...delivery,recipient:'00000000000'}]}))
  await expect(modal.getByText(/请核对文件大小/)).toBeVisible()
  const failed = {...delivery,reference:'SMS-ZZ000002',status:'FAILED',reason:'REJECTED'}
  await input.setInputFiles(jsonFile({rows:[delivery,failed]}))
  await expect(modal.getByText(/将导入 2 条/)).toBeVisible()
  await send('/smsLogs','POST',()=>click(modal,'确认导入'))
  await expect(modal).toBeHidden()
  await click(row(delivery.reference),'详情')
  await expect(drawer).toContainText('手动导入')
  await expect(drawer).toContainText(delivery.recipient)
  await page.keyboard.press('Escape')
  await expect(drawer).toBeHidden()
  const query = main.getByPlaceholder('搜索引用编号或尾号')
  await query.fill(failed.reference)
  await expect(row(delivery.reference)).toHaveCount(0)
  await click(main,'导出 CSV')
  const csv = await download(modal,'下载 CSV')
  assert.ok(csv.includes(failed.reference) && csv.includes('拒收') && !csv.includes(delivery.reference))
  await expect(modal).toBeHidden()
  await query.clear()
  await expect(row(delivery.reference)).toHaveCount(1)
  await click(main,'选择全部结果')
  await main.getByText('批量删除（2）',{exact:true}).click()
  await send('/smsLogs','POST',()=>click(modal,'确认删除'))
  await expect(row(delivery.reference)).toHaveCount(0)
  await expect(row(failed.reference)).toHaveCount(0)
}
