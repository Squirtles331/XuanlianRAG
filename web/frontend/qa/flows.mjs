/**
 * 在 web/frontend/ 启动 npm run design 后另开终端执行 node qa/flows.mjs。
 * 从验收目录选路径，随后点击画面中的真实按钮。断言独立维护，不读取应用的跳转表。
 * 所有样例仅用于本机设计验收，不连接业务 API，也不产生真实审批或发布。
 */
import { chromium, expect as playwrightExpect } from '@playwright/test'
import { strict as assert } from 'node:assert'
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { appendFile, mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const web = fileURLToPath(new URL('../', import.meta.url))
const origin = 'http://127.0.0.1:5174'
const timeout = 3000
const expect = playwrightExpect.configure({ timeout })
const viewport = { width: 2560, height: 1392 }

// 目录仅列出业务里程碑。实际点击还必须经过问卷填写、用例入库复核等中间画面。
const journeys = {
  知识问答: ['B02.01', ['发送问题', 'B02.02'], ['确认并提问', 'B02.04'], ['核对原文', 'B02.06'], ['提交候选', 'B05.02']],
  资料分析: ['B03.02', ['继续处理 1 项', 'B03.03'], ['重新扫描', 'B04.02'], ['确认并重新校验', 'B04.04'], ['批准并构建索引', 'B04.05'], ['重试构建', 'B04.06']],
  企业诊断: ['B05.05', ['开始诊断', 'B06.01'], ['保存并填写', 'B06.02'], ['保存并继续', 'B06.03'], ['记录复算结果', 'B06.05'], ['提交独立复核', 'B06.06'], ['确认复核', 'B06.07']],
  建设规划: ['B07.01', ['编排建设任务', 'B07.02'], ['调整预算', 'B07.03'], ['保存预算假设', 'B07.04'], ['更新排期', 'B07.05'], ['确认路线', 'B07.06']],
  材料编写: ['B08.01', ['生成提纲', 'B08.02'], ['确认提纲并生成', 'B08.03'], ['比较差异', 'B08.05'], ['合并选中段落', 'B08.06']],
  审核整改: ['B09.03', ['确认送审', 'B09.04'], ['退回整改', 'B09.05'], ['提交复审', 'B09.06'], ['确认签核', 'B09.07']],
  成果交付: ['B10.02', ['返回成果中心', 'B10.01'], ['检查并发布', 'B10.03'], ['确认正式发布', 'B10.04'], ['历史版本', 'B10.05'], ['打开正式版', 'B10.04'], ['申请撤回', 'B10.06'], ['确认作废 v8', 'B10.07']],
  经验沉淀: ['B18.02', ['预览脱敏样例', 'B18.03'], ['提交用例审核', 'B18.14'], ['设计预览 / 查看独立审核员的界面', 'B18.15'], ['确认通过申请', 'B18.16'], ['确认加入回归集', 'B18.04'], ['创建对照实验', 'B18.05'], ['分析失败样例', 'B18.06'], ['创建修订实验', 'B18.07'], ['申请公共回归', 'B18.08']],
}

// 顺序为申请、进度、复核、确认、结果、退回。退回分支和通过分支分别从申请页开始。
const approvals = {
  知识共享: ['B04.15 B04.16 B04.17 B04.18 B04.20 B04.19', '提交审批', '确认授予只读权限', '核对共享范围', 'B04.15'],
  助手发布: ['B13.07 B13.10 B13.11 B13.12 B13.08 B13.13', '提交发布申请', '确认发布 v2.2', '编辑助手配置', 'B13.03'],
  助手回滚: ['B13.14 B13.15 B13.16 B13.17 B13.19 B13.18', '提交回滚申请', '确认恢复 v2.1', '修改回滚申请', 'B13.14'],
  流程发布: ['B14.08 B14.13 B14.14 B14.15 B14.09 B14.16', '提交发布审批', '确认发布版本 12', '回到节点画布', 'B14.03'],
  流程回滚: ['B14.10 B14.17 B14.18 B14.11 B14.12 B14.19', '提交回滚申请', '确认回滚至 v11', '重新核对差异', 'B14.10'],
  指标共享: ['B16.04 B16.10 B16.11 B16.12 B16.14 B16.13', '提交共享申请', '确认加入候选库', '补充资产登记', 'B16.02'],
  订阅升级: ['B16.08 B16.15 B16.16 B16.17 B16.09 B16.18', '申请切换', '确认订阅 v4', '复核版本差异', 'B16.07'],
  治理回滚: ['B17.11 B17.13 B17.14 B17.15 B17.12 B17.16', '申请回滚', '确认恢复策略 v1', '补充回滚依据', 'B17.11'],
  策略灰度: ['B18.08 B18.10 B18.11 B18.12 B17.10 B18.13', '提交发布申请', '确认开启 10% 灰度', '修改共享范围', 'B18.07'],
  用例入库: ['B18.03 B18.14 B18.15 B18.16 B18.04 B18.17', '提交用例审核', '确认加入回归集', '返回反馈复核', 'B18.02'],
}
const roles = {
  项目顾问: ['A01.10', 'B01.01', 'B02.04', 'B08.03'],
  项目负责人: ['B05.02', 'B05.06', 'B12.04', 'B15.05'],
  行业专家与审核员: ['B06.06', 'B09.04', 'B09.09', 'B09.06'],
  知识运营: ['B04.02', 'B04.04', 'B04.06', 'B04.10'],
  智能体编排人员: ['B13.02', 'B13.03', 'B14.03', 'B14.06'],
  平台运维与安全: ['B17.01', 'B17.03', 'B17.04', 'B17.09'],
  只读成员: ['A01.19', 'B08.07', 'B10.09'],
}

function button(root, name) {
  return root.getByRole('button', { name, exact: true })
}

class Review {
  constructor(page, result) {
    this.page = page
    this.result = result
    this.catalog = page.locator('dialog.catalog')
    this.content = page.locator('main.scene')
  }

  async screen(id) {
    this.result.check = 'screen-' + id
    const screen = this.page.locator('[data-screen-id="' + id + '"]')
    await expect(screen).toBeVisible()
    assert.equal(this.page.url(), origin + '/#/' + id)
    await expect(screen.locator('main, .workflow-host').first()).toBeVisible()
    await expect(screen.locator('.missing, dialog[open]')).toHaveCount(0)
    this.result.screens.push(id)
  }

  async menu(tab) {
    this.result.check = 'open-' + tab
    await this.page.locator('.file-menu, .login-menu').click()
    await expect(this.catalog).toBeVisible()
    const selector = button(this.catalog, tab)
    await selector.click()
    await expect(selector).toHaveAttribute('aria-pressed', 'true')
  }

  async start(tab, name, path) {
    await this.menu(tab)
    const section = this.catalog.locator('section').filter({ has: this.page.locator('h3', { hasText: name }) })
    const listed = await section.locator('.catalog-grid button').allTextContents()
    assert.deepEqual(listed.map(label => label.trim().split(/\s+/)[0]), path)
    await button(section, '开始查看').click()
    await this.screen(path[0])
  }

  async open(id) {
    await this.menu('画框')
    await this.catalog.getByRole('searchbox').fill(id)
    const item = this.catalog.locator('.catalog-grid button').filter({ hasText: id })
    await expect(item).toHaveCount(1)
    await item.click()
    await this.screen(id)
  }

  async act(name, id) {
    this.result.check = 'click-' + name
    await button(this.content, name).click()
    const confirm = this.page.locator('dialog.review-dialog:not(.catalog)[open]')
    if (name==='确认作废 v8') {
      await expect(confirm).toBeVisible()
      await expect(confirm.locator('h2')).toHaveText(name)
      await button(confirm, '查看示例').click()
      this.result.confirmations++
    }
    await this.screen(id)
  }

  async journey(name, [first, ...steps]) {
    const milestones = [...new Set([first, ...steps.map(step => step[1])])].filter(id => !['B06.02','B10.01','B18.06','B18.14','B18.15','B18.16'].includes(id))
    await this.start('业务流程', name, milestones)
    for (const [label, target] of steps) {
      if (target === 'B02.06') {
        await button(this.content, '下一条').click()
        await expect(this.page.locator('main')).toContainText('核对原文 2 / 2')
        await button(this.content, '上一条').click()
        await expect(this.page.locator('main')).toContainText('核对原文 1 / 2')
      }
      await this.act(label, target)
    }
  }

  async approval(name, [sequence, apply, execute, revise, correction], reject) {
    const ids = sequence.split(' ')
    const [request, progress, decision, verify, result, returned] = ids
    await this.start('审批分支', name, ids)
    await this.act(apply, progress)
    await this.act('设计预览 / 查看独立审核员的界面', decision)
    if (reject) {
      this.result.check = 'reject-without-reason'
      const reason = this.page.locator('main textarea')
      const rejectLabel = '退回并说明原因'
      await button(this.content, '退回补充').click()
      await reason.fill('  ')
      await button(this.content, rejectLabel).click()
      await expect(this.page.getByRole('alert')).toContainText(/退回|说明|补充/)
      assert.equal(new URL(this.page.url()).hash, '#/' + decision)
      await reason.fill('验收样例，需补充二期项目的影响范围。')
      await this.act(rejectLabel, returned)
      await this.act(revise, correction)
      if (name === '订阅升级') await this.act('提交差异复核', request)
      assert(!this.result.screens.includes(result))
    } else {
      await this.act('确认通过申请', verify)
      await this.act(execute, result)
      assert(!this.result.screens.includes(returned))
    }
  }

  async role(name, path) {
    await this.start('角色', name, path)
    for (const id of path.slice(1)) {
      await this.page.keyboard.press('Alt+ArrowDown')
      await this.screen(id)
    }
    await this.page.keyboard.press('Alt+ArrowUp')
    await this.screen(path.at(-2))
  }

  async login() {
    await this.open('A01.01')
    this.result.check = 'login-fields'
    const form = this.page.locator('main')
    await form.getByLabel('企业代码', { exact: true }).fill('SAMPLE')
    await form.getByLabel('工作邮箱', { exact: true }).fill('review@example.invalid')
    const password = form.getByLabel('密码', { exact: true })
    await expect(password).toHaveAttribute('type', 'password')
    await password.fill('sample-only')
    await button(form, '显示密码').click()
    await expect(password).toHaveAttribute('type', 'text')
    await button(form, '隐藏密码').click()
    await expect(password).toHaveAttribute('type', 'password')
    await form.getByRole('checkbox').check()
    await this.act('登录', 'A01.07')
    await form.getByLabel('动态验证码', { exact: true }).fill('000000')
    await this.act('验证并登录', 'B01.07')
    await this.act('进入工作台', 'B01.01')
  }

  async ardot() {
    await this.open('B01.10')
    const nav=this.page.getByRole('navigation',{name:'审核工作区'})
    await expect(nav).toHaveAttribute('data-ardot-node','7:190')
    await button(nav,'验收附件清单').click()
    await this.screen('B01.11')
    await this.menu('画框')
    await expect(this.catalog.getByRole('link')).toHaveAttribute('href','https://ardot.tencent.com/file/762439363313813?node_id=7%3A3')
    const field=this.catalog.getByRole('searchbox')
    await field.fill('4:4208')
    await expect(this.catalog.locator('.catalog-grid button')).toHaveCount(1)
    await this.catalog.locator('.catalog-grid button').click()
    await this.screen('A01.01')
    await expect(this.page.locator('[data-screen-id]')).toHaveAttribute('data-ardot-node','4:4208')
  }

  async selectContent() {
    await this.open('B04.01')
    const main=this.page.locator('main')
    await button(main,'查看详情').nth(2).click()
    await expect(main.locator('.right-panel')).toContainText('调研案例库')
    await this.act('查看申请进度','B04.16')
    await this.open('B02.04')
    const search=main.getByRole('textbox',{name:'最近会话'})
    await search.fill('停机')
    await expect(main.locator('.side-history')).toContainText('本月停机原因分类')
    await expect(main.locator('.side-history')).not.toContainText('装配一线开机时长')
    await search.fill('NOMATCH')
    await expect(main.locator('.side-history')).toContainText('没有匹配的会话')
  }

  async material() {
    await this.open('B08.03')
    const main=this.page.locator('main')
    await main.getByLabel('3.2 建设任务').fill('样例段落')
    await this.act('比较差异','B08.05')
    await expect(main.locator('[data-design-id="4:1923"]')).toHaveText('样例段落')
    await button(main,'选用此段').click()
    await expect(main.locator('[data-design-id="4:1912"]')).toHaveAttribute('aria-pressed','true')
    await this.act('返回编辑','B08.03')
    await expect(main.getByLabel('3.2 建设任务')).toHaveValue('样例段落')
  }

  async canvas() {
    await this.open('B14.03')
    const canvas=this.page.locator('.wf')
    const variable=canvas.locator('[data-design-id="4:3009"]')
    await button(canvas,'校验').click()
    await expect(canvas).toContainText('节点 04 缺少输入变量')
    await expect(button(canvas,'提交审核')).toBeDisabled()
    await button(canvas,'定位节点').click()
    await expect(variable).toBeFocused()
    await variable.selectOption({index:1})
    await button(canvas,'撤销').click()
    await expect(variable).toHaveValue('')
    await button(canvas,'重做').click()
    await expect(variable).toHaveValue('提取事实 · facts')
    await expect(button(canvas,'提交审核')).toBeEnabled()
    await button(canvas,'校验').click()
    await this.screen('B14.07')
  }

  async settings() {
    await this.open('B02.13')
    const form = this.page.locator('main')
    const limit = form.getByRole('textbox', { name: '返回片段上限', exact: true })
    await limit.fill('21')
    await this.act('保存设置', 'B02.18')
    await expect(form).toContainText('未提交更改')
    await this.act('改为 8 条', 'B02.17')
    await expect(limit).toHaveValue('8')
    await this.act('返回冲突详情', 'B02.14')
    await this.act('使用最新值', 'B02.16')
    await expect(form).toContainText('10 条')
    await expect(form).toContainText('未提交写入')
    await this.open('B02.13')
    await limit.fill('12')
    await this.act('保存设置', 'B02.14')
    this.result.check = 'conflict-draft'
    await expect(form.getByLabel('调整草稿')).toHaveValue(/^12(?: 条)?$/)
    await expect(form).toContainText('版本 8')
    await this.act('重新编辑', 'B02.17')
    await expect(limit).toHaveValue('12')
    await this.act('保存 12 条', 'B02.15')
    this.result.check = 'readback-version'
    await expect(form).toContainText('12 条')
    await expect(form).toContainText('版本 9')
  }
}

async function runCase(browser, job) {
  const result = { name: job.name, status: 'FAIL', screens: [], confirmations: 0, check: 'open-app', errors: [] }
  const context = await browser.newContext({ viewport, locale: 'zh-CN', serviceWorkers: 'block', reducedMotion: 'reduce', acceptDownloads: false })
  try {
    await context.route('**/*', route => {
      const request = route.request()
      const url = new URL(request.url())
      if (url.origin === origin && !/^\/api(?:\/|$)/.test(url.pathname) && ['GET', 'HEAD'].includes(request.method())) return route.continue()
      result.errors.push('blocked-network-request')
      return route.abort()
    })
    await context.routeWebSocket('**/*', socket => {
      if (new URL(socket.url()).origin === 'ws://127.0.0.1:5174') return socket.connectToServer()
      result.errors.push('blocked-websocket')
      return socket.close()
    })
    const page = await context.newPage()
    page.setDefaultTimeout(timeout)
    page.on('pageerror', () => result.errors.push('page-error'))
    page.on('response', response => { if (response.status() >= 400) result.errors.push('HTTP-' + response.status()) })
    await page.goto(origin + '/#/B01.01', { waitUntil: 'domcontentloaded', timeout: 10000 })
    const ui = new Review(page, result)
    await job.run(ui)
    result.check = 'complete'
    if (!result.errors.length) result.status = 'PASS'
  } catch (error) {
    // 仅输出固定步骤名与失败分类，不记录页面正文、输入、请求地址或浏览器异常内容。
    result.errors.push(error.name === 'TimeoutError' ? 'timeout' : 'assertion')
  } finally {
    await context.close()
  }
  return result
}

const jobs = [
  { name: 'Ardot 节点与审核员导航', run: ui => ui.ardot() },
  { name: '登录', run: ui => ui.login() },
  { name: '目录和会话筛选', run: ui => ui.selectContent() },
  { name: '段落草稿与合并', run: ui => ui.material() },
  { name: '画布映射与撤销', run: ui => ui.canvas() },
  { name: '设置冲突', run: ui => ui.settings() },
  ...Object.entries(journeys).map(([name, path]) => ({ name: '流程/' + name, run: ui => ui.journey(name, path) })),
  ...Object.entries(approvals).flatMap(([name, path]) => [false, true].map(reject => ({
    name: '审批/' + name + (reject ? '/退回' : '/通过'), run: ui => ui.approval(name, path, reject),
  }))),
  ...Object.entries(roles).map(([name, path]) => ({ name: '角色/' + name, run: ui => ui.role(name, path) })),
]
const started = new Date().toISOString()
const target = join(web, 'target')
await mkdir(target, { recursive: true })
const output = await mkdtemp(join(target, 'flows-' + started.replace(/[:.]/g, '-') + '-'))
console.log(output)
const browser = await chromium.launch({ executablePath: chromium.executablePath() })
const results = []
let log = Promise.resolve()
try {
  const environment = {
    started, origin, viewport, node: process.version, browser: browser.version(),
    commit: execFileSync('git', ['rev-parse', 'HEAD'], { cwd: web, encoding: 'utf8' }).trim(),
    testSha256: createHash('sha256').update(await readFile(fileURLToPath(import.meta.url))).digest('hex'),
  }
  await writeFile(join(output, 'environment.json'), JSON.stringify(environment, null, 2))
  await Promise.all(Array.from({ length: 4 }, async () => {
    while (jobs.length) {
      const result = await runCase(browser, jobs.shift())
      results.push(result)
      log = log.then(() => appendFile(join(output, 'progress.jsonl'), JSON.stringify(result) + '\n'))
      if (result.status !== 'PASS') console.warn(result.name, result.check, result.errors.join(','))
    }
  }))
} finally {
  await browser.close()
  await log
}
const failed = results.filter(result => result.status !== 'PASS').map(result => result.name)
const summary = { finished: new Date().toISOString(), total: results.length, passed: results.length - failed.length, failed }
await writeFile(join(output, 'summary.json'), JSON.stringify(summary, null, 2))
console.log(JSON.stringify(summary))
if (failed.length || results.length !== 41) process.exitCode = 1
