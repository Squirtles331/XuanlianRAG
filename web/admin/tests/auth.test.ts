import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { loginChallenge } from '@/api/system'
import { useAdmin } from '@/stores/admin'

vi.mock('@arco-design/web-vue', () => ({ Message: { error: vi.fn(), success: vi.fn() } }))
const server = vi.fn()
const snapshot = { revision: 4, settings: { pageSize: 10 }, writable: [] }
function ok(data: unknown, key = '') {
  const headers = new Headers()
  if (key) {
    headers.set('X-System-Session', key + '-access')
    headers.set('X-System-Refresh', key + '-refresh')
  }
  return new Response(JSON.stringify({ code: 'OK', data }), { status: 200, headers })
}
beforeEach(() => {
  setActivePinia(createPinia())
  server.mockReset()
  vi.stubGlobal('fetch', server)
})
afterEach(() => { vi.unstubAllGlobals() })

describe('管理台登录与会话', () => {
  it.each(['', 'assembly'])('账号登录、后续读写与轮换使用独立会话，空间 %s', async tenantId => {
    const admin = useAdmin()
    server.mockResolvedValueOnce(ok(snapshot, 'first')).mockResolvedValueOnce(ok(snapshot))
      .mockResolvedValueOnce(ok(snapshot, 'second')).mockResolvedValueOnce(ok({ ...snapshot, revision: 5 }))
      .mockResolvedValueOnce(ok({ signedOut: true }))
    const input = { username: 'admin', tenantId, password: 'test-password' }
    expect(await admin.login(input)).toBe(true)
    expect(JSON.parse(server.mock.calls[0][1].body)).toEqual(input)
    expect(await admin.refresh()).toBe(true)
    expect(await admin.rotateSession()).toBe(true)
    expect(await admin.write('/profile', 'PUT', {})).toBe(true)
    expect(JSON.stringify(admin.$state)).not.toMatch(/test-password|first-|second-/)
    await admin.logout()
    expect(server.mock.calls.map(c => c[1].headers)).toEqual([
      { 'Content-Type': 'application/json' },
      { 'X-System-Session': 'first-access' },
      { 'Content-Type': 'application/json', 'X-System-Refresh': 'first-refresh' },
      { 'Content-Type': 'application/json', 'X-System-Session': 'second-access', 'If-Match': '"4"' },
      { 'X-System-Session': 'second-access' },
    ])
    expect(await admin.rotateSession()).toBe(false)
    expect(await admin.refresh()).toBe(false)
    expect(server).toHaveBeenCalledTimes(5)
  })
  it('临时密码要求替换后可重试，退出再使用账号不会复用凭据', async () => {
    const admin = useAdmin()
    server.mockResolvedValueOnce(new Response(JSON.stringify({ code: 'PASSWORD_EXPIRED', message: '更新密码' }), { status: 422 }))
      .mockResolvedValueOnce(ok(snapshot, 'local')).mockResolvedValueOnce(ok(snapshot, 'updated'))
      .mockResolvedValueOnce(ok({ signedOut: true })).mockResolvedValueOnce(ok(snapshot, 'account'))
    const attempt = { token: 'private', password: 'old', captcha: '15235', captchaId: 'test' }
    expect(await admin.login(attempt)).toBe(false)
    expect(admin.passwordExpired).toBe(true)
    expect(admin.loggedIn).toBe(false)
    expect(await admin.login({ ...attempt, replacement: 'new' })).toBe(true)
    expect(admin.passwordExpired).toBe(false)
    expect(JSON.parse(server.mock.calls[1][1].body)).toEqual({ password: 'old', replacement: 'new', captcha: '15235', captchaId: 'test' })
    expect(await admin.rotateSession()).toBe(true)
    expect(server.mock.calls[2][1].headers).toEqual({
      Authorization: 'Bearer private', 'X-System-Refresh': 'local-refresh', 'Content-Type': 'application/json',
    })
    await admin.logout()
    expect(await admin.login({ username: 'member', tenantId: 'factory', password: 'new' })).toBe(true)
    expect(server.mock.calls[4][1].headers).not.toHaveProperty('Authorization')
  })
  it('图形验证码请求无认证，拒绝异常响应', async () => {
    const signal = new AbortController().signal
    const image = { enabled: true, id: 'challenge', png: 'aGVsbG8=' }
    server.mockResolvedValueOnce(ok(image)).mockResolvedValueOnce(ok({ enabled: false }))
      .mockResolvedValueOnce(ok({ enabled: true, id: '', png: '' }))
    expect(await loginChallenge(signal)).toEqual(image)
    expect(server.mock.calls[0][0]).toBe('/api/v1/system/captcha')
    expect(server.mock.calls[0][1]).toMatchObject({ headers: {}, method: 'GET', mode: 'same-origin', credentials: 'omit' })
    expect((await loginChallenge(signal)).enabled).toBe(false)
    await expect(loginChallenge(signal)).rejects.toThrow()
  })
  it('轮换失败时丢弃旧会话', async () => {
    const admin = useAdmin()
    server.mockResolvedValueOnce(ok(snapshot, 'one')).mockResolvedValueOnce(ok(snapshot))
    expect(await admin.login('token')).toBe(true)
    expect(await admin.rotateSession()).toBe(false)
    expect(admin.loggedIn).toBe(false)
    expect(await admin.refresh()).toBe(false)
  })
  it('上传暂存读回进度，不提前改变版本或允许任意路径', async () => {
    const admin = useAdmin()
    server.mockResolvedValueOnce(ok(snapshot, 'first')).mockResolvedValueOnce(ok({ received: [0] }))
    expect(await admin.login('test')).toBe(true)
    expect(await admin.transfer('/uploads/123', 'PUT', { action: 'part' })).toEqual({ received: [0] })
    expect(server.mock.calls[1][1].headers['If-Match']).toBe('"4"')
    expect(admin.view.revision).toBe(4)
    await expect(admin.transfer('/login', 'POST')).rejects.toThrow()
  })
})
