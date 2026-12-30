// 仅接受独立的本机验收实例。凭据从受限登记读取，不进入配置、日志、截图或请求追踪。
import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import { readFile, readdir, lstat, mkdir, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import { testTenant } from './tenancy.mjs'
import { testOrg } from './org.mjs'
import { testContent } from './content.mjs'
import { testAccess } from './access.mjs'
import { testImages } from './images.mjs'
import { testObjectStore } from './objectStore.mjs'
import { testFileTools } from './fileTools.mjs'
import { testChannels } from './channels.mjs'
import { testInsights } from './insights.mjs'
import { testDev } from './dev.mjs'

delete process.env.DEBUG
delete process.env.PWDEBUG
const { chromium, expect } = await import('@playwright/test')
const [id, port, mode='full'] = process.argv.slice(2)
assert.match(id || '', /^[1-9]\d{0,6}$/)
assert.match(port || '', /^\d{4,5}$/)
assert.ok(['full','visual','content','dev','org','reopen','tenant','channels','insights','access','images','objectStore','fileTools','auth','dashboard','storage','files'].includes(mode))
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
const pages = ['home','analytics','inbox','files','profile','users','roles','departments','menus','dictionaries','settings','tenants','plans','notices','storage','sms','mail','online','logs','security','accountPolicy','clients','smsLogs','applications','tasks','taskLogs','generator']
// 字典页选择字典后才有右侧表格，单独在组织用例中验证。
const queryPages = ['users','roles','departments','menus','plans','tenants','sms','mail','smsLogs','notices','online','logs','applications','tasks','taskLogs','generator']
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
  if (queryPages.includes(key) || key === 'profile' || key === 'accountPolicy') await expect(page.locator('main .gi-form').first()).toBeVisible()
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
  await page.screenshot({path:join(output,'login.png'),animations:'disabled'})
  await login(page,users[0])
  if (mode==='reopen') {
    stage('重启后核对组织、字典、租户、套餐与独立登录策略')
    for (const [key,label] of [['users','验证成员'],['departments','验证部门'],['roles','字典观察员'],
      ['dictionaries','试制中'],['tenants','受限测试租户'],['plans','仅字典测试套餐']]) {
      await go(key)
      await expect(page.locator('main')).toContainText(label)
    }
    const tenant = await open()
    await login(tenant,systemUsers[0])
    await visit(tenant,'security')
    await expect(tenant.locator('main .arco-input-number input').first()).toHaveValue('21')
    await visit(tenant,'accountPolicy')
    await expect(tenant.locator('main .arco-switch')).toHaveCount(0)
    await visit(tenant,'plans','home')
    await logout(tenant)
    await tenant.close()
  }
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
    for (const key of ['analytics','tenants','plans','sms','mail','smsLogs','clients','accountPolicy']) {
      await visit(member,'profile')
      await visit(member,key,'home')
      await expect(member).toHaveURL(/#\/home$/)
    }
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
  if (['full','access'].includes(mode)) {
    stage('密码策略、验证码、管理密码与会话轮换')
    if (mode==='access') await testOrg(context)
    await testAccess({...context,open,logout,memberUser: users[1]})
  }
  if (['full','images'].includes(mode)) {
    stage('头像、站点标志与浏览器图标')
    await testImages(context)
  }
  if (['full','fileTools','files'].includes(mode)) {
    stage('分片上传、暂停、取消、文件分类与预览')
    await testFileTools(context)
  }
  if (['full','objectStore','storage'].includes(mode)) {
    stage('对象存储档案')
    await testObjectStore(context)
  }
  if (['full','channels'].includes(mode)) {
    stage('短信、邮件与短信日志')
    await testChannels(context)
  }
  if (['full','insights','dashboard'].includes(mode)) {
    stage('客户端策略与数据分析')
    await testInsights(context)
  }
  if (['full','tenant','auth'].includes(mode)) {
    stage('受限套餐的工作台、菜单、路由和会话策略')
    await testTenant({...context,login,open,logout,visit,activateAccount:mode==='auth'?activateAccount:undefined,tenantUser:systemUsers[0]})
  }
  if (['full','auth'].includes(mode)) {
    stage('平台图形验证码与失败后刷新')
    await go('accountPolicy')
    const toggle = async () => {
      await page.locator('main .arco-switch').click()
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
    // 管理员密码不落盘。单独使用一次性实例验证账号开通，保留完整流程的重启复验能力。
    if (mode==='auth') await activateAccount(page)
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
