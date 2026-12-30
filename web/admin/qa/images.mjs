// 仅使用浏览器本地生成的双色图，不读取本机或用户图片。
export async function testImages({ page, go, expect }) {
  const png = await page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 300
    canvas.height = 160
    const context = canvas.getContext('2d')
    context.fillStyle = '#db4722'
    context.fillRect(0, 0, 150, 160)
    context.fillStyle = '#2145c8'
    context.fillRect(150, 0, 150, 160)
    return canvas.toDataURL('image/png').split(',')[1]
  })
  const upload = async title => {
    await page.getByText('上传' + title, { exact: true }).click()
    const dialog = page.locator('.arco-modal:visible')
    const file = dialog.locator('input[type=file]')
    const save = dialog.getByText('保存图片', { exact: true })
    await file.setInputFiles({ name: 'bad.png', mimeType: 'image/png', buffer: Buffer.from('not an image') })
    await expect(dialog.getByText(/无法读取图片/)).toBeVisible()
    await expect(save).toBeDisabled()
    await file.setInputFiles({ name: 'sample.png', mimeType: 'image/png', buffer: Buffer.from(png, 'base64') })
    await expect(dialog.locator('canvas')).toBeVisible()
    const sliders = dialog.getByRole('slider')
    await sliders.nth(0).fill('200')
    await sliders.nth(1).fill('100')
    await sliders.nth(2).fill('10')
    await save.click()
    await expect(dialog).toHaveCount(0)
  }
  const verify = async (selector, size) => {
    const target = page.locator(selector)
    await expect(target).toHaveAttribute(selector === '#site-icon' ? 'href' : 'src', /^data:image\/png;base64,/)
    const result = await target.evaluate(async element => {
      const image = new Image()
      image.src = element.src || element.href
      await image.decode()
      const canvas = document.createElement('canvas')
      const context = canvas.getContext('2d')
      context.drawImage(image, 0, 0)
      return [image.width, image.height, ...context.getImageData(10, 10, 1, 1).data]
    })
    expect(result).toEqual([size, size, 33, 69, 200, 255])
  }
  const restore = async title => {
    const action = page.getByText('恢复默认' + title, { exact: true })
    await action.click()
    await page.locator('.arco-popconfirm:visible').getByText('确定', { exact: true }).click()
    await expect(action).toHaveCount(0)
  }
  await go('profile')
  await upload('头像')
  await verify('main img[alt="我的头像"]', 96)
  await verify('header .account img', 96)
  await go('settings')
  await page.locator('main').getByText('站点外观', { exact: true }).click()
  await upload('站点标志')
  await upload('浏览器图标')
  await verify('.brand img', 96)
  await verify('#site-icon', 48)
  await restore('站点标志')
  await expect(page.locator('.brand img')).toHaveCount(0)
  await restore('浏览器图标')
  await expect(page.locator('#site-icon')).toHaveAttribute('href', /^data:image\/svg\+xml,/)
  await go('profile')
  await verify('header .account img', 96)
  await restore('头像')
  await expect(page.locator('header .account img')).toHaveCount(0)
}
