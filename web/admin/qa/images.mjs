export async function testImages({ page, go, expect }) {
  const png = await page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width=180
    canvas.height=160
    const ctx=canvas.getContext('2d')
    ctx.fillStyle='#3355cc'
    ctx.fillRect(0,0,180,160)
    ctx.fillStyle='#dfe7ff'
    ctx.fillRect(30,30,90,50)
    return canvas.toDataURL('image/png').split(',')[1]
  })
  const click = (root, name) => root.getByText(name,{exact:true}).click()
  const main = page.locator('main')
  for (const [key,label] of [['avatar','头像'],['logo','站点标志'],['favicon','浏览器图标']]) {
    await go(key==='avatar'?'profile':'settings')
    if(key!=='avatar') await click(main,'站点外观')
    await click(main,'上传'+label)
    const modal = page.locator('.arco-modal:visible')
    const input = modal.locator('input[type=file]')
    await input.setInputFiles({name:'invalid.png',mimeType:'image/png',buffer:Buffer.alloc(40)})
    await expect(modal.locator('.arco-alert-error')).toBeVisible()
    await input.setInputFiles({name:'synthetic.png',mimeType:'image/png',buffer:Buffer.from(png,'base64')})
    await expect(modal.locator('canvas')).toBeVisible()
    await modal.locator('input[type=range]').first().press('ArrowRight')
    await click(modal,'保存图片')
    await expect(modal).toHaveCount(0)
    const selector = { avatar: 'header img[alt="我的头像"]', logo: '.brand .custom-mark', favicon: '#site-icon' }[key]
    await expect(page.locator(selector)).toHaveAttribute(key==='favicon'?'href':'src',/^data:image\/png/)
    await click(main,'恢复默认'+label)
    await page.locator('.arco-popconfirm button.arco-btn-primary').click()
    if(key==='favicon') await expect(page.locator(selector)).toHaveAttribute('href',/^data:image\/svg/)
    else await expect(page.locator(selector)).toHaveCount(0)
  }
}
