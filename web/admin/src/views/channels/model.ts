export const vendors = { ALIYUN: '阿里云', TENCENT: '腾讯云' }
export const modes = { SSL: 'TLS 直连', STARTTLS: '强制 STARTTLS' }
export const titles = { sms: '短信配置', mail: '邮件配置' }
export const actions = { enable: '启用', disable: '停用', default: '设为默认', delete: '删除' }
export const statuses = { SENT: '已发送', DELIVERED: '已送达', FAILED: '失败' }
export const reasons = {
  NONE: '无', INVALID_NUMBER: '号码无效', REJECTED: '拒收', RATE_LIMIT: '达到频率上限',
  EXPIRED: '已过期', UNKNOWN: '未知原因',
}
export type Kind = keyof typeof titles
interface Base { name: string; enabled: boolean; primary: boolean }
interface Sms extends Base {
  provider: keyof typeof vendors
  signature: string
  templateId: string
  appId: string
  accessKeyRef: string
  secretRef: string
}
interface Mail extends Base {
  host: string
  port: number
  tls: keyof typeof modes
  from: string
  sender: string
  usernameRef: string
  passwordRef: string
}
export type Config = Sms | Mail
export type Channel = Config & { id: string }
export interface ChannelsView {
  sms?: (Sms & { id: string })[]
  mail?: (Mail & { id: string })[]
}
export interface LogInput {
  provider: keyof typeof vendors
  reference: string
  recipient: string
  status: keyof typeof statuses
  reason: keyof typeof reasons
  eventAt: string
}
export type LogEntry = LogInput & { id: string; source: 'IMPORT' }
export interface SmsLogState { rows: LogEntry[] }
export interface LogFilters { keyword: string; vendor?: string; state?: string; start?: string; end?: string }

export function filterLogs(entries: LogEntry[], filters: LogFilters) {
  const { keyword, vendor, state, start, end } = filters
  const query = keyword.trim().toUpperCase()
  return entries.filter(row => {
    const day = row.eventAt.slice(0, 10)
    return (!vendor || vendor === row.provider) && (!state || state === row.status)
      && (!start || day >= start) && (!end || day <= end)
      && (row.reference.includes(query) || row.recipient.slice(-4).includes(query))
  }).sort((a, b) => b.eventAt.localeCompare(a.eventAt))
}

export const samples: { sms: Sms; mail: Mail } = {
  sms: {
    name: '巡检提醒', provider: 'ALIYUN', signature: '示例工厂', templateId: 'SMS_10001', appId: '',
    accessKeyRef: 'KB_SMS_DEVICE_ID', secretRef: 'KB_SMS_DEVICE_SECRET', enabled: false, primary: false,
  },
  mail: {
    name: '通知邮箱', host: 'smtp.example.invalid', port: 465, tls: 'SSL', from: 'notify@example.invalid',
    sender: '示例工厂', usernameRef: 'KB_MAIL_USER', passwordRef: 'KB_MAIL_PASSWORD', enabled: false, primary: false,
  },
}
export const logSample: LogInput = {
  provider: 'ALIYUN', reference: 'SMS-0123ABCD', recipient: '*******1234',
  status: 'DELIVERED', reason: 'NONE', eventAt: '2026-01-01T00:00:00Z',
}

export function newConfig(kind: Kind): Config {
  const base = { name: '', enabled: true, primary: false }
  return kind === 'sms'
    ? { ...base, provider: 'ALIYUN', signature: '', templateId: '', appId: '', accessKeyRef: '', secretRef: '' }
    : { ...base, host: '', port: 465, tls: 'SSL', sender: '', from: '', usernameRef: '', passwordRef: '' }
}

export function channelInfo(row: Config) {
  return 'provider' in row
    ? { sender: row.signature, target: row.templateId, mode: vendors[row.provider], detail: row.appId && '应用 ' + row.appId }
    : { sender: row.sender, target: row.host + ':' + row.port, mode: modes[row.tls], detail: row.from }
}

export function matchChannel(row: Config, keyword: string, state?: string) {
  if (state === 'default' ? !row.primary : state && row.enabled !== (state === 'enabled')) return false
  const query = keyword.trim().toLowerCase()
  return [row.name, ...Object.values(channelInfo(row))].some(value => value.toLowerCase().includes(query))
}

const controls = /[\p{Cc}\p{Cf}\p{Cs}\u2028\u2029]/u
const text = (value: string, max: number) =>
  value.length > 0 && value.trim() === value && [...value].length <= max && !controls.test(value)
function domain(value: string) {
  const parts = value.split('.')
  return value.length <= 253 && parts.length > 1 && /^[a-z]{2,63}$/i.test(parts.at(-1)!)
    && parts.every(label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i.test(label))
}

export function configError(data: Config) {
  if (!text(data.name,48)) return '请输入 1 至 48 个可见字符的配置名称'
  if (data.primary && !data.enabled) return '默认配置必须启用'
  const sms = 'provider' in data
  const refs = sms ? [data.accessKeyRef,data.secretRef] : [data.usernameRef,data.passwordRef]
  const prefix = sms ? 'KB_SMS_' : 'KB_MAIL_'
  if (refs.some(ref => ref.length > 64 || !ref.startsWith(prefix) || !/^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$/.test(ref.slice(prefix.length)))) {
    return '凭据只能填写以 ' + prefix + ' 开头的环境变量名，最长 64 位'
  }
  if (refs[0] === refs[1]) return '两个凭据引用不能相同'
  if (sms) {
    if (!text(data.signature,30) || /[【】]/.test(data.signature)) return '请填写 1 至 30 个字符的签名，去掉方头括号'
    if (data.provider === 'ALIYUN') {
      if (!/^SMS_\d{1,32}$/.test(data.templateId) || data.appId !== '') return '阿里云模板编号应为 SMS_ 加数字，应用编号留空'
    } else if (data.provider !== 'TENCENT' || ![data.templateId,data.appId].every(v => /^[1-9]\d{0,31}$/.test(v))) {
      return '腾讯云模板编号和应用编号均须为正整数'
    }
  } else {
    if (!domain(data.host) || !Number.isInteger(data.port) || data.port < 1 || data.port > 65535) return '请填写有效的 SMTP 域名和 1 至 65535 的整数端口'
    if (!Object.hasOwn(modes,data.tls) || (data.port === 465 && data.tls !== 'SSL') || (data.port === 587 && data.tls !== 'STARTTLS')) {
      return '465 端口使用 TLS 直连，587 端口使用强制 STARTTLS'
    }
    if (!text(data.sender,48) || /[<>@,;:\\"]/.test(data.sender)) return '请填写有效的发件人名称，不要包含地址或分隔符'
    const [user,host] = data.from.split('@')
    if (!host || data.from.length > 254 || !/^[a-z0-9_+.-]{1,64}$/i.test(user) || data.from.includes('..')
      || user.startsWith('.') || user.endsWith('.') || data.from.includes('@',user.length + 1) || !domain(host)) return '请填写完整的发件邮箱地址'
  }
  return ''
}

// 使用模板的固定字段白名单构建写入对象，排除服务器生成的 id 和只读属性。
export function configPayload(kind: Kind, draft: Config): Config {
  const payload = Object.fromEntries(Object.keys(samples[kind]).map(key => {
    const value = Reflect.get(draft, key)
    return [key, typeof value === 'string' && !key.endsWith('Ref') ? value.trim() : value]
  })) as Config
  if ('provider' in payload && payload.provider === 'ALIYUN') payload.appId = ''
  return payload
}

function sameShape(sample: object, value: unknown) {
  return !!value && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(sample).length === Object.keys(value).length
    && Object.entries(sample).every(([key, field]) => Object.hasOwn(value,key)
      && typeof field === typeof Reflect.get(value,key))
}

// JSON.parse 会合并同名键。额外逐个统计 JSON 字符串键，避免重复字段被悄悄忽略。
function keyCount(raw: string) {
  return [...raw.matchAll(/"(?:[^"\\]|\\.)*"\s*(:)?/g)].filter(match => match[1]).length
}

export function parseConfig(kind: Kind, raw: string): Config {
  const sample = samples[kind]
  const data = JSON.parse(raw)
  if (!sameShape(sample,data) || keyCount(raw) !== Object.keys(sample).length || configError(data)) throw new Error('配置格式不符')
  return data
}

// 只允许脱敏固定字段，拒绝多余文本、转义片段、重复键、非规范时间及状态原因冲突。
export function parseLogs(raw: string): LogInput[] {
  const data = JSON.parse(raw)
  const rows = data?.rows
  if (!Array.isArray(rows) || !rows.length || rows.length > 100 || Object.keys(data).length !== 1
    || raw.includes('\\') || keyCount(raw) !== 1 + 6 * rows.length) throw new Error('短信日志格式不符')
  for (const row of rows) {
    if (!sameShape(logSample,row) || !Object.hasOwn(vendors,row.provider) || !Object.hasOwn(statuses,row.status)
      || !Object.hasOwn(reasons,row.reason) || (row.status === 'FAILED') === (row.reason === 'NONE')
      || !/^SMS-[A-Z0-9]{8}$/.test(row.reference) || !/^\*{7}\d{4}$/.test(row.recipient)
      || !/^20\d\d-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(row.eventAt)
      || new Date(row.eventAt).toISOString() !== row.eventAt.replace('Z','.000Z')) throw new Error('短信日志字段不符')
  }
  return rows
}

export function describeLog(row: LogInput) {
  return { 厂商: vendors[row.provider], 引用编号: row.reference, 脱敏号码: row.recipient,
    状态: statuses[row.status], 失败类型: reasons[row.reason], '事件时间（UTC）': row.eventAt, 来源: '手动导入' }
}

export function csvLogs(rows: LogInput[]) {
  const cells = [Object.keys(describeLog(logSample)), ...rows.map(row => Object.values(describeLog(row)))]
  return '\uFEFF' + cells.map(line => line.map(value => '"' + value.replaceAll('"','""') + '"').join(',')).join('\r\n') + '\r\n'
}

export function download(name: string, content: string) {
  const link = document.createElement('a')
  link.download = name
  link.href = URL.createObjectURL(new Blob([content], { type: name.endsWith('.json') ? 'application/json' : 'text/csv;charset=utf-8' }))
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}

export function smsTemplate(text: string, named: boolean) {
  const pattern = named ? /\$\{([A-Za-z][A-Za-z0-9_]{0,31})\}/g : /\{([1-8])\}/g
  const keys = [...new Set(Array.from(text.matchAll(pattern), match => match[1]))]
  if (!named) keys.sort()
  const invalid = /[{}]/.test(text.replace(pattern,'')) || keys.length > 8
    || (!named && (text.includes('$' + '{') || keys.some((key,i) => Number(key) !== i + 1)))
  return { keys: invalid ? [] : keys, invalid,
    render: (values: Map<string,string>) => text.replace(pattern, (_, key) => values.get(key) ?? 'A01') }
}
