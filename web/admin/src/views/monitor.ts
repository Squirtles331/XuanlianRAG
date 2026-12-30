import type { EventLog } from '@/api/system'

export const resources: Record<string,string> = {
  applications:'应用管理', open:'应用调用', tasks:'任务管理', generator:'代码生成',
  preview:'代码预览', archive:'代码下载', login:'登录', logout:'退出', snapshot:'读取概览',
  online:'在线用户', logs:'系统日志', security:'登录安全', profile:'个人中心', inbox:'消息中心',
  notices:'通知公告', files:'文件管理', storage:'存储配置', imports:'批量导入', grants:'授权管理',
  branding:'站点外观', users:'用户管理', roles:'角色管理', departments:'部门管理', menus:'菜单管理',
  tenants:'租户管理', plans:'租户套餐', clients:'客户端配置', uploads:'分片上传', avatar:'头像', brandImages:'站点图片',
  accountPolicy:'密码与登录配置', password:'账号密码', resets:'重置密码', refresh:'刷新会话', smsLogs:'短信日志',
  sms:'短信配置', mail:'邮件配置', objectStore:'对象存储', dictionaries:'字典管理', settings:'系统配置', options:'字典选项',
}
export const localTime = (time: string) => new Date(time).toLocaleString('zh-CN',{hour12:false})
export function localDay(time: string) {
  const date = new Date(time)
  return [date.getFullYear(),String(date.getMonth()+1).padStart(2,'0'),String(date.getDate()).padStart(2,'0')].join('-')
}
export function logDetails(row: EventLog) {
  const http = row.http
  return {
    用户别名:row.actor, 时间:localTime(row.time), 模块:resources[row.resource] || '其他',
    操作:row.resource==='online' && row.method==='DELETE' ? '强制下线' : row.method,
    结果:row.decision==='OK'?'成功':'失败', 结果码:row.decision, 耗时毫秒:row.elapsedMs, 追踪号:row.traceId || '无',
    HTTP状态码:http?.status ?? '未知', JSON请求:http ? (http.json?'是':'否') : '未知',
    携带版本:http ? (http.versioned?'是':'否') : '未知', 禁止缓存:http ? (http.noStore?'是':'否') : '未知',
    禁止类型嗅探:http ? (http.nosniff?'是':'否') : '未知',
  }
}
export function asCsv(rows: EventLog[]) {
  if (!rows.length) return ''
  const records = rows.map(logDetails)
  const quote = (value: string | number) => {
    const text = String(value)
    return '"' + (/^\s*[=+@-]/.test(text) ? "'" : '') + text.replaceAll('"','""') + '"'
  }
  return '\ufeff' + [Object.keys(records[0]),...records.map(item=>Object.values(item))]
    .map(row=>row.map(quote).join(',')).join('\r\n')
}
