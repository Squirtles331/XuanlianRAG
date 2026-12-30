// 仅接受独立的本机验收实例。凭据从受限登记读取，不进入配置、日志、截图或请求追踪。
import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import { readFile, readdir, lstat, mkdir, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import { testTenant } from './tenancy.mjs'
import { testOrg } from './org.mjs'
import { testContent } from './content.mjs'
import { testDev } from './dev.mjs'

delete process.env.DEBUG
delete process.env.PWDEBUG
const { chromium, expect } = await import('@playwright/test')
const [id, port, mode='full'] = process.argv.slice(2)
assert.match(id || '', /^[1-9]\d{0,6}$/)
assert.match(port || '', /^\d{4,5}$/)
assert.ok(['full','visual','content','dev','org','tenant','auth','channels','files','images','dashboard','storage'].includes(mode))
const origin = 'http://127.0.0.1:' + Number(port)
const dir = fileURLToPath(new URL('../../../java/.run/check-vue-' + id + '/',import.meta.url))
assert.ok((await lstat(dir)).isDirectory())
const files = (await readdir(dir)).filter(name=>/^registry-[0-9a-f]{32}\.json$/.test(name))
assert.equal(files.length,1)
const path = join(dir,files[0])
assert.ok((await lstat(path)).isFile())
const { users, systemUsers } = JSON.parse(await readFile(path,'utf8'))
const output = join(dir,'admin-check-'+Date.now())
await mkdir(output)
const pages = ['home','inbox','files','profile','users','roles','departments','menus','dictionaries','settings','notices','storage','online','logs','security','applications','tasks','taskLogs','generator','plans','tenants','analytics','clients','accountPolicy','sms','mail','smsLogs']
// 字典页选择字典后才有右侧表格，单独在组织用例中验证。
const queryPages = ['users','roles','departments','menus','notices','online','logs','applications','tasks','taskLogs','generator','sms','mail','smsLogs']
const report = { mode, checked:[], stages:[], violations:[], errors:[], passed:false }
const browser = await chromium.launch({executablePath:chromium.executablePath(),headless:true,args:['--disable-background-networking','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']})
const stage = name => { report.stages.push(name); console.log(name) }
let current = ''
async function open() {
  const page = await browser.newPage({viewport:{width:1440,height:900}, locale:'zh-CN', serviceWorkers:'block', reducedMotion:'reduce'})
  page.setDefaultTimeout(8500)
  page.on('pageerror',error => report.errors.push([current,error.name,error.stack?.split('\n')[1]?.slice(-95)]))
  page.on('console',event => {
    if (event.type()==='error' && /Content Security Policy|Refused to/.test(event.text())) report.errors.push([current,'CSP',event.text().split(' ').slice(0,6).join(' ')])
    if (event.type()==='error' && /TypeError|ReferenceError|RangeError/.test(event.text())) report.errors.push([current,'runtime'])
  })
  await page.route('**/*',route => {
    const url=new URL(route.request().url())
    if (url.origin===origin && (url.pathname.startsWith('/admin/') || /^\/api\/v1\/system(?:\/|$)/.test(url.pathname))) return route.continue()
    report.violations.push('unexpected request')
    return route.abort()
  })
  await page.goto(origin+'/admin/')
  await expect(page.locator('#username')).toBeVisible()
  return page
}
async function login(page,member) {
  await page.getByRole('button',{name:'凭据登录',exact:true}).click()
  await page.locator('#access').fill(member.browser.token)
  await page.locator('.login button[type=submit]').click()
  await expect(page.locator('main[data-page=home]')).toBeVisible()
}
async function visit(page,key,target=key) {
  current=key
  await expect(page.getByRole('button',{name:'刷新当前页面'})).toBeEnabled()
  await page.evaluate(k=>{location.hash='#/'+k},key)
  await expect(page.locator('main[data-page='+target+']')).toBeVisible()
  await expect(page.locator('main[data-page='+target+']')).not.toBeEmpty()
}
async function logout(page) {
  await page.getByRole('button',{name:'账号菜单'}).click()
  await page.getByText('退出登录',{exact:true}).click()
  await expect(page.locator('#username')).toHaveValue('admin')
  await expect(page.locator('#password')).toHaveValue('')
  await expect(page.locator('main[data-page]')).toHaveCount(0)
}
// 只在一次性验收实例内给合成管理员设置随机密码，禁用调试回显，输出仅保留数值状态。
async function activateAccount(page,tenantId='') {
  stage(tenantId?'租户账号密码登录':'平台账号密码登录')
  const secret = randomBytes(24).toString('base64url') + 'xA7'
  await visit(page,'profile')
  await page.getByText('设置账号密码',{exact:true}).click()
  await expect(page.locator('#account-username')).toHaveValue('admin')
  await page.locator('#account-new').fill(secret)
  await page.locator('#account-confirm').fill(secret)
  await page.getByText('保存密码',{exact:true}).click()
  await expect(page.locator('#username')).toBeVisible()
  if (tenantId) {
    await page.getByRole('button',{name:'租户账号'}).click()
    await page.locator('#tenant-id').fill(tenantId)
  }
  await page.locator('#username').fill('admin')
  await page.locator('#password').fill(secret)
  const [login] = await Promise.all([
    page.waitForResponse(r=>r.url().endsWith('/api/v1/system/login')),
    page.locator('.login button[type=submit]').click(),
  ])
  assert.equal(login.status(),200)
  assert.equal(!!login.request().headers().authorization,false)
  const payload=login.request().postDataJSON()
  assert.equal(payload.tenantId,tenantId)
  assert.equal(payload.username,'admin')
  await expect(page.locator('main[data-page=home]')).toBeVisible()
  const [read] = await Promise.all([
    page.waitForRequest(r=>r.url().endsWith('/api/v1/system') && r.method()==='GET'),
    visit(page,'profile'),
  ])
  assert.equal(!!read.headers().authorization,false)
  assert.equal(!!read.headers()['x-system-session'],true)
  if (tenantId) await expect(page.locator('main')).toContainText('租户编码 · '+tenantId)
  else await expect(page.locator('main')).not.toContainText('租户编码 · ')
  const [refresh] = await Promise.all([
    page.waitForResponse(r=>r.url().endsWith('/api/v1/system/refresh')),
    page.getByText('刷新会话',{exact:true}).click(),
  ])
  assert.equal(refresh.status(),200)
  assert.equal(!!refresh.request().headers()['x-system-refresh'],true)
  assert.equal(!!refresh.request().headers().authorization,false)
  assert.equal(!!refresh.request().headers()['x-system-session'],false)
  await visit(page,'home')
  assert.ok(await page.evaluate(input=>![localStorage,sessionStorage].some(storage=>
    Object.keys(storage).some(key=>storage.getItem(key)?.includes(input))),secret))
}

async function render(page,key,width) {
  current=key
  if (queryPages.includes(key)) await expect(page.locator('main .gi-table')).toBeVisible()
  if (queryPages.includes(key) || key === 'profile') await expect(page.locator('main .gi-form')).toBeVisible()
  if (['users','dictionaries','files'].includes(key)) await expect(page.locator('main .gi-page-layout__left')).toBeVisible()
  await page.evaluate(()=>document.fonts.ready)
  await page.waitForTimeout(130)
  const result=await page.evaluate(() => {
    const main=document.querySelector('main')
    return { width:document.documentElement.scrollWidth, overflow:main.scrollWidth-main.clientWidth,
      length:main.innerText.trim().length, modal:[...document.querySelectorAll('.arco-modal')].some(el=>el.getClientRects().length>0) }
  })
  if (result.width>width+1 || result.overflow>1 || !result.length || result.modal) report.violations.push({key,width,...result})
  if (width===1440 && !result.modal) await page.screenshot({path:join(output,key+'.png'),animations:'disabled'})
  report.checked.push({key,width})
}
async function run() {
  stage('入口与凭据验证')
  const page = await open()
  const go=key=>visit(page,key)
  const context={page,go,expect,subject:users[1].subject}
  await expect(page.locator('#username')).toHaveValue('admin')
  await expect(page.locator('a[href="/swagger-ui/index.html"]')).toBeVisible()
  await page.getByRole('button',{name:'租户账号'}).click()
  await page.locator('#tenant-id').fill('sample')
  await page.locator('#password').fill('temporary')
  await page.getByRole('button',{name:'平台账号'}).click()
  await expect(page.locator('#tenant-id')).toHaveCount(0)
  await expect(page.locator('#password')).toHaveValue('')
  await page.screenshot({path:join(output,'login.png'),animations:'disabled'})
  await login(page,users[0])
  if (['full','visual'].includes(mode)) {
    for (const width of [1440,1920,1366,768,375]) {
      stage('布局 '+width)
      await page.setViewportSize({width,height:width<800?900:960})
      for (const key of pages) {
        await go(key)
        await render(page,key,width)
      }
    }
    await page.getByRole('button',{name:'切换菜单'}).click()
    await page.locator('nav button[title="工作台"]').click()
    await expect(page.locator('main[data-page=home]')).toBeVisible()
    await page.setViewportSize({width:1440,height:900})
    await page.getByRole('button',{name:'切换主题'}).click()
    await expect(page.locator('body')).toHaveAttribute('arco-theme','dark')
    await page.getByRole('button',{name:'切换主题'}).click()
    await page.locator('.categories').getByText('系统管理',{exact:true}).click()
    await expect(page.locator('main[data-page=users]')).toBeVisible()
    await page.locator('nav button[title="角色管理"]').click()
    await expect(page.locator('main[data-page=roles]')).toBeVisible()
    await page.locator('.tabs').getByText('用户管理',{exact:true}).click()
    await expect(page.locator('main[data-page=users]')).toBeVisible()
    await page.getByRole('button',{name:'关闭角色管理'}).click()
    await expect(page.locator('.tabs').getByText('角色管理',{exact:true})).toHaveCount(0)
  }
  if (['full','org'].includes(mode)) {
    stage('组织、字典与角色授权')
    await testOrg(context)
    const search = page.getByPlaceholder('搜索用户名称或标识')
    await search.fill('无匹配的虚构账号')
    await expect(page.locator('tr').filter({hasText:'验证成员'})).toHaveCount(0)
    await search.clear()
    await expect(page.locator('tr').filter({hasText:'验证成员'})).toBeVisible()
    stage('公共布局、列顺序与固定、偏好恢复、密度与全屏')
    const button = name => page.getByRole('button',{name,exact:true})
    await button('收起部门列表').click()
    await expect(page.locator('.dept')).toBeHidden()
    await button('展开部门列表').click()
    await expect(page.locator('.dept')).toBeVisible()
    await button('表格密度').click()
    await page.getByText('迷你',{exact:true}).click()
    await expect(page.locator('.gi-table .arco-table-size-mini')).toBeVisible()
    await button('表格全屏').click()
    await expect(page.locator('.gi-table--fullscreen')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.locator('.gi-table--fullscreen')).toHaveCount(0)
    await page.getByRole('button',{name:'显示列'}).click()
    const popup = page.locator('.tools-popup:visible')
    await button('调整所属部门顺序').press('ArrowUp')
    await expect(page.locator('th').first()).toContainText('所属部门')
    const drag = button('调整用户姓名顺序')
    const before = button('调整所属部门顺序')
    await drag.dragTo(before,{targetPosition:{ x: 10, y: 2 }})
    await expect(page.locator('th').first()).toContainText('用户姓名')
    await button('左固定角色').click()
    await expect(page.locator('th').first()).toContainText('角色')
    await page.screenshot({path:join(output,'columns.png'),animations:'disabled',
      mask:[page.locator('.cell-avatar small')],maskColor:'#dfe5ef'})
    await page.locator('.tools-popup:visible').getByText('所属部门',{exact:true}).click()
    await expect(page.locator('th').filter({hasText:'所属部门'})).toHaveCount(0)
    await popup.getByRole('button',{name:'保存'}).click()
    await expect(popup).toBeHidden()
    const preferences = await page.evaluate(()=>JSON.parse(localStorage.getItem('xuanlian.admin.columns.users')))
    assert.ok(preferences.every(item=>Object.keys(item).every(key=>['key','fixed','show'].includes(key))))
    await go('roles')
    await go('users')
    await expect(page.locator('th').first()).toContainText('角色')
    await expect(page.locator('th').filter({hasText:'所属部门'})).toHaveCount(0)
    await button('显示列').click()
    await popup.getByText('全选',{exact:true}).click()
    await popup.getByText('全选',{exact:true}).click()
    await expect(page.locator('th')).toHaveCount(2)
    await expect(page.locator('th').first()).toContainText('用户姓名')
    await page.locator('.tools-popup:visible').getByText('恢复默认',{exact:true}).click()
    await expect(page.locator('th').filter({hasText:'所属部门'})).toBeVisible()
    await expect(page.locator('th').first()).toContainText('用户姓名')
    assert.equal(await page.evaluate(()=>localStorage.getItem('xuanlian.admin.columns.users')),null)
    await page.locator('.dept .panel-title').click()
    stage('只读成员与权限撤回')
    const member=await open()
    await login(member,users[1])
    await visit(member,'dictionaries')
    await expect(member.getByText('试制中',{exact:true})).toBeVisible()
    await expect(member.getByText('新增字典',{exact:true})).toHaveCount(0)
    await go('roles')
    await page.locator('tr').filter({hasText:'字典观察员'}).getByText('编辑',{exact:true}).click()
    const drawer=page.locator('.arco-drawer:visible')
    await drawer.getByText('验证字典页',{exact:true}).click()
    await expect(drawer.locator('.permission input[type=checkbox]').first()).not.toBeChecked()
    await drawer.getByText('保存',{exact:true}).click()
    await expect(drawer).toHaveCount(0)
    await member.getByRole('button',{name:'刷新当前页面'}).click()
    await expect(member.locator('main[data-page=home]')).toBeVisible()
    await expect(member.getByText('试制中',{exact:true})).toHaveCount(0)
    await visit(member,'users','home')
    await go('online')
    await page.getByText('强制下线',{exact:true}).first().click()
    await page.locator('.arco-popconfirm button.arco-btn-primary').click()
    await member.getByRole('button',{name:'刷新当前页面'}).click()
    await expect(member.locator('#username')).toBeVisible()
    await member.close()
  }
  if (['full','content'].includes(mode)) {
    stage('个人中心、存储、文件、消息与公告')
    await testContent(context)
  }
  if (['full','storage'].includes(mode)) {
    stage('对象存储预览、脱敏下载和清除')
    await go('storage')
    const form=page.locator('.object-form')
    const input=(placeholder,text)=>form.getByPlaceholder(placeholder,{exact:true}).fill(text)
    await input('https://s3.example.com','https://s3.example.com')
    await input('cn-test-1','cn-test-1')
    await input('kb-assets','kb-assets')
    await input('assets/files','../bad')
    await input('KB_S3_ACCESS_ID','KB_S3_ACCESS_ID')
    await input('KB_S3_ACCESS_SECRET','KB_S3_ACCESS_SECRET')
    const save=form.getByRole('button',{name:'保存对象存储配置'})
    await expect(save).toBeDisabled()
    await input('assets/files','test/docs')
    await expect(form.locator('.object-path')).toHaveText('https://kb-assets.s3.example.com/test/docs/example.txt')
    await form.getByText('使用路径式地址',{exact:true}).click()
    await expect(form.locator('.object-path')).toHaveText('https://s3.example.com/kb-assets/test/docs/example.txt')
    const response=method=>page.waitForResponse(r=>r.url().endsWith('/api/v1/system/objectStore') && r.request().method()===method)
    const [saved]=await Promise.all([response('PUT'),save.click()])
    assert.equal(saved.status(),200)
    const [file]=await Promise.all([page.waitForEvent('download'),form.getByText('下载配置',{exact:true}).click()])
    const sample=JSON.parse(await readFile(await file.path(),'utf8'))
    assert.deepEqual(sample,{endpoint:'https://s3.example.com',bucket:'kb-assets',region:'cn-test-1',prefix:'test/docs',pathStyle:true})
    await form.getByText('清除配置',{exact:true}).click()
    const [removed]=await Promise.all([response('DELETE'),page.locator('.arco-popconfirm:visible button.arco-btn-primary').click()])
    assert.equal(removed.status(),200)
    await expect(form.getByPlaceholder('kb-assets')).toHaveValue('')
  }
  if (['full','files'].includes(mode)) {
    stage('文件分片、续传和多格式预览')
    const { testFiles } = await import('./files.mjs')
    await testFiles(context)
  }
  if (['full','images'].includes(mode)) {
    stage('头像和站点图片')
    const { testImages } = await import('./images.mjs')
    await testImages(context)
  }
  if (['full','dashboard'].includes(mode)) {
    stage('分析页与客户端配置')
    const { testDashboard } = await import('./dashboard.mjs')
    await testDashboard(context)
  }
  if (['full','channels'].includes(mode)) {
    stage('短信邮件配置导入、预览及脱敏日志')
    const { testChannels } = await import('./channels.mjs')
    await testChannels(context)
  }
  if (['full','dev'].includes(mode)) {
    stage('应用、定时执行、批次与代码生成')
    await testDev(context)
  }
  if (mode==='full') {
    stage('系统配置、策略、日志与版本冲突')
    await go('logs')
    await page.getByPlaceholder('用户别名、追踪号、结果码').fill('无匹配的虚构追踪号')
    await expect(page.getByRole('button',{name:'导出 CSV'})).toBeDisabled()
    await page.locator('.gi-form').getByText('重置',{exact:true}).click()
    await expect(page.getByRole('button',{name:'导出 CSV'})).toBeEnabled()
    await page.getByText('操作日志',{exact:true}).click()
    await expect(page.getByPlaceholder('操作模块')).toBeVisible()
    await page.getByText('登录日志',{exact:true}).click()
    await expect(page.getByPlaceholder('操作模块')).toHaveCount(0)
    await page.getByText('详情',{exact:true}).first().click()
    await expect(page.getByText('追踪号',{exact:true})).toBeVisible()
    await page.keyboard.press('Escape')
    const csv = page.waitForEvent('download')
    await page.getByText('导出 CSV').click()
    await (await csv).delete()
    await go('security')
    await page.getByText('保存策略',{exact:true}).click()
    await expect(page.getByText('已保存登录策略')).toBeVisible()
    await go('settings')
    const other=await open()
    await login(other,users[0])
    await visit(other,'settings')
    await other.getByText('保存配置',{exact:true}).click()
    await expect(other.getByText('已保存系统配置')).toBeVisible()
    await page.getByText('保存配置',{exact:true}).click()
    await expect(page.locator('.conflict')).toBeVisible()
    await page.getByText('放弃更改并刷新').click()
    await expect(page.locator('.conflict')).toHaveCount(0)
    await logout(other)
  }
  if (['full','tenant'].includes(mode)) {
    stage('受限套餐的工作台、菜单、路由和会话策略')
    await testTenant({...context,login,open,logout,visit,activateAccount,tenantUser:systemUsers[0]})
  }
  if (['full','auth'].includes(mode)) {
    stage('平台图形验证码与失败后刷新')
    await go('accountPolicy')
    const toggle = async () => {
      await page.locator('main .captcha .arco-switch').click()
      const [result] = await Promise.all([
        page.waitForResponse(r=>r.url().endsWith('/api/v1/system/accountPolicy') && r.request().method()==='PUT'),
        page.getByText('保存登录配置',{exact:true}).click(),
      ])
      assert.equal(result.status(),200)
      await expect(page.getByRole('button',{name:'刷新当前页面'})).toBeEnabled()
    }
    await toggle()
    try {
      const check = await open()
      try {
        const image=check.locator('.verification img')
        await expect(image).toBeVisible()
        await image.evaluate(element=>element.decode())
        const before = await image.getAttribute('src')
        await check.getByRole('button',{name:'更换验证码'}).click()
        await expect(image).toBeVisible()
        await expect(image).not.toHaveAttribute('src',before)
        await check.getByRole('button',{name:'凭据登录'}).click()
        await check.locator('#access').fill(users[0].browser.token)
        // 生成器始终使用首位非零的五位数字，保证此反例不会碰巧通过。
        await check.locator('#captcha').fill('00000')
        const [failure,reloaded] = await Promise.all([
          check.waitForResponse(r=>r.url().endsWith('/api/v1/system/login')),
          check.waitForResponse(r=>r.url().endsWith('/api/v1/system/captcha')),
          check.locator('.login button[type=submit]').click(),
        ])
        assert.ok(failure.status()>=400 && failure.status()<500)
        assert.equal(reloaded.status(),200)
        await expect(check.locator('#captcha')).toHaveValue('')
        await expect(check.locator('#access')).toHaveValue('')
      } finally { await check.close() }
    } finally { await toggle() }
    await activateAccount(page)
  }
  stage('退出与清空')
  await logout(page)
  assert.equal(report.violations.length,0)
  assert.equal(report.errors.length,0)
  report.passed=true
}
try {
  await run()
} catch (error) {
  report.state=await Promise.all(browser.contexts().flatMap(ctx=>ctx.pages()).map(tab=>tab.evaluate(()=>({
    page:document.querySelector('main')?.dataset.page,login:!!document.querySelector('.login'),inputs:document.querySelectorAll('.login input').length,
    busy:document.querySelector('[aria-label="刷新当前页面"]')?.disabled,
    status:document.querySelector('.conflict')?'stale':'normal',
  })).catch(()=>null)))
  // 动作错误可能包含表单值，仅保留阶段和测试源码行号。
  report.failure={page:current, name:error.name, lines:error.stack?.split('\n').filter(line=>/qa[\\/][\w-]+\.mjs:\d+/.test(line)).map(line=>line.split(/[\\/]/).pop())}
  process.exitCode=1
} finally {
  await browser.close()
  console.log(JSON.stringify({...report,checked:report.checked.length}))
  await writeFile(join(output,'summary.json'),JSON.stringify(report,null,2))
}
