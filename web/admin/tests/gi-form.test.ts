import { createSSRApp, type Component } from 'vue'
import { renderToString } from '@vue/server-renderer'
import ArcoVue from '@arco-design/web-vue'
import ArcoIcons from '@arco-design/web-vue/es/icon'
import { describe, expect, it, vi } from 'vitest'
import Monitor from '@/views/Monitor.vue'
import Profile from '@/views/content/Profile.vue'

const admin = vi.hoisted(() => ({
  view: {
    admin: true, displayName: '试用成员', department: '工程部', grantedRoles: [],
    profile: { nickname: '试制员', avatar: 'blue', email: 'demo@example.org', phone: '1234567' },
    account: { username: 'admin', configured: false, expiresAt: '' }, images: { avatar: '' },
    monitor: { logs: [], sessions: [] },
  },
  busy: false, stale: false,
}))
vi.mock('@/stores/admin', () => ({ useAdmin: () => admin }))

async function render(component: Component, page?: string) {
  const app = createSSRApp(component, page ? { page } : {}).use(ArcoVue).use(ArcoIcons)
  app.component('PanelTable', () => null)
  return renderToString(app)
}

describe('GiForm 业务页面', () => {
  it('在线用户只显示别名查询与重置', async () => {
    const html = await render(Monitor, 'online')
    expect(html).toContain('placeholder="搜索用户别名"')
    expect(html).toContain('重置')
    expect(html).not.toContain('操作结果')
    expect(html).not.toContain('arco-picker')
  })

  it('登录日志使用搜索、结果和日期范围，隐藏操作模块', async () => {
    const html = await render(Monitor, 'logs')
    expect(html).toContain('用户别名、追踪号、结果码')
    expect(html).toContain('操作结果')
    expect(html).toContain('arco-picker-range')
    expect(html).not.toContain('操作模块')
  })

  it('个人中心渲染资料、自定义头像插槽、图标和本地保存提示', async () => {
    const html = await render(Profile)
    expect(html).toContain('value="试制员"')
    expect(html).toContain('value="demo@example.org"')
    expect(html).toContain('aria-label="联系电话"')
    expect(html).toContain('arco-icon-email')
    expect(html).toContain('蓝色')
    expect(html).toContain('联系方式仅保存在本机')
    expect(html).toContain('保存资料')
    expect(html).toContain('上传头像')
    expect(html).toContain('设置账号密码')
    expect(html).toContain('刷新会话')
  })
})
