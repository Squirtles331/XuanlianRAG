import type { Snapshot } from '@/api/system'
import type { ClientPolicy } from './tenant'

export const clientDefaults = {
  web: { name: 'Web 浏览器', icon: 'desktop', idleMinutes: 480, sessionMinutes: 480 },
  mobile: { name: '移动端', icon: 'phone', idleMinutes: 30, sessionMinutes: 480 },
  terminal: { name: '终端', icon: 'code', idleMinutes: 10, sessionMinutes: 120 },
}

export function clientLimits(policy: ClientPolicy, security: Snapshot['security']) {
  const { idleMinutes, sessionMinutes } = policy
  if (![idleMinutes, sessionMinutes].every(value => Number.isInteger(value) && value >= 1 && value <= 480)) {
    return { error: '两项均须填写 1 至 480 的整数。' }
  }
  if (idleMinutes > sessionMinutes) return { error: '空闲时限不能超过单次登录总时长。' }
  return {
    idle: Math.min(idleMinutes, security.idleMinutes),
    total: Math.min(sessionMinutes, security.sessionMinutes),
  }
}
