export const vendors = { ALIYUN: '阿里云', TENCENT: '腾讯云' }
export const tlsLabels = { SSL: 'TLS 直连', STARTTLS: '强制 STARTTLS' }
export const statuses = { SENT: '已发送', DELIVERED: '已送达', FAILED: '失败' }
export const reasons = {
  NONE: '无', INVALID_NUMBER: '号码无效', REJECTED: '拒收', RATE_LIMIT: '达到频率上限',
  EXPIRED: '已过期', UNKNOWN: '未知原因',
}
type Common = { name: string; enabled: boolean; primary: boolean }
type Sms = Common & { provider: keyof typeof vendors; signature: string; templateId: string; appId: string;
  accessKeyRef: string; secretRef: string }
type Mail = Common & { host: string; port: number; tls: keyof typeof tlsLabels; from: string; sender: string;
  usernameRef: string; passwordRef: string }
export type SmsConfig = Sms & { id: string }
export type MailConfig = Mail & { id: string }
export type Channel = SmsConfig | MailConfig
export type Draft = Sms | Mail
export type Kind = 'sms' | 'mail'
export type SmsReceipt = { provider: keyof typeof vendors; reference: string; recipient: string;
  status: keyof typeof statuses; reason: keyof typeof reasons; eventAt: string }
export type SmsEntry = SmsReceipt & { id: string; source: 'IMPORT' }

export const samples: { sms: Sms; mail: Mail } = {
  sms: { name: '巡检提醒', provider: 'ALIYUN', signature: '示例工厂', templateId: 'SMS_10001', appId: '',
    accessKeyRef: 'KB_SMS_DEVICE_ID', secretRef: 'KB_SMS_DEVICE_SECRET', enabled: false, primary: false },
  mail: { name: '通知邮箱', host: 'smtp.example.invalid', port: 465, tls: 'SSL', from: 'notify@example.invalid',
    sender: '示例工厂', usernameRef: 'KB_MAIL_USER', passwordRef: 'KB_MAIL_PASSWORD', enabled: false, primary: false },
}
export const receiptSample: SmsReceipt = {
  provider: 'ALIYUN', reference: 'SMS-0123ABCD', recipient: '*******1234',
  status: 'DELIVERED', reason: 'NONE', eventAt: '2026-01-01T00:00:00Z',
}
export function emptyDraft(kind: Kind): Draft {
  const common = { name: '', enabled: true, primary: false }
  return kind === 'sms'
    ? { ...common, provider: 'ALIYUN', signature: '', templateId: '', appId: '', accessKeyRef: '', secretRef: '' }
    : { ...common, host: '', port: 465, tls: 'SSL', from: '', sender: '', usernameRef: '', passwordRef: '' }
}

export function options(items: Record<string, string>) {
  return Object.entries(items).map(([value, label]) => ({ value, label }))
}
export function download(name: string, text: string, type = 'application/json') {
  const link = document.createElement('a')
  const url = URL.createObjectURL(new Blob([text], { type }))
  link.href = url
  link.download = name
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function invalidConfig(config: Draft): string {
  if (!config.name.trim() || config.name.length > 48) return '配置名称应为 1 至 48 个字符。'
  if (config.primary && !config.enabled) return '请先启用配置，再设为默认。'
  const sms = 'provider' in config
  const [first, second] = sms ? [config.accessKeyRef, config.secretRef] : [config.usernameRef, config.passwordRef]
  const pattern = sms ? /^KB_SMS_[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$/ : /^KB_MAIL_[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$/
  if (first === second || [first, second].some(v => v.length > 64 || !pattern.test(v))) {
    return '请填写两个不同的 ' + (sms ? 'KB_SMS_' : 'KB_MAIL_') + ' 环境变量名，后缀以大写字母开头。'
  }
  if (sms) {
    if (!Object.hasOwn(vendors, config.provider) || !config.signature.trim() || /[【】]/.test(config.signature)) return '请核对短信厂商和签名。'
    if (config.provider === 'ALIYUN') {
      if (!/^SMS_\d{1,32}$/.test(config.templateId) || config.appId !== '') return '阿里云模板编号应为 SMS_ 加数字，应用编号留空。'
    } else if (![config.appId, config.templateId].every(v => /^[1-9]\d{0,31}$/.test(v))) {
      return '腾讯云模板编号和应用编号应为正整数。'
    }
  } else {
    if (!config.host.trim() || !config.sender.trim() || !/^[^@\s]+@[^@\s]+$/.test(config.from)) return '请核对 SMTP 服务器、发件人和邮箱。'
    if (!Object.hasOwn(tlsLabels, config.tls) || !Number.isInteger(config.port) || config.port < 1 || config.port > 65535) return '请核对加密方式与端口。'
    if ((config.port === 465 && config.tls !== 'SSL') || (config.port === 587 && config.tls !== 'STARTTLS')) return '465 端口使用 TLS 直连，587 端口使用强制 STARTTLS。'
  }
  return ''
}

// 使用同一扁平字段规范，单独计数避免 JSON.parse 将重复的键合并。
function matches<T extends object>(value: unknown, model: T): value is T {
  return !!value && typeof value === 'object' && !Array.isArray(value) && Object.keys(value).length === Object.keys(model).length
    && (Object.keys(model) as (keyof T)[]).every(k => Object.hasOwn(value, k) && typeof (value as T)[k] === typeof model[k])
    && !Object.values(value).some(v => typeof v === 'string' && /[\p{Cc}\p{Cf}\u2028\u2029]/u.test(v))
}
function keyCount(raw: string) {
  return [...raw.matchAll(/"(?:[^"\\]|\\.)*"\s*(:)?/g)].filter(m => m[1]).length
}
export function parseConfig(kind: Kind, raw: string): Draft {
  const data: unknown = JSON.parse(raw)
  if (!matches(data, samples[kind]) || keyCount(raw) !== Object.keys(data).length || invalidConfig(data)) throw new Error('配置格式无效')
  return data
}
export async function readUtf8(file: File, limit: number) {
  if (!file.size || file.size > limit) throw new Error('文件大小无效')
  return new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer())
}

// 短信回执仅允许脱敏字段与固定枚举，不允许原始手机号、正文或任意失败消息进入请求。
export function parseReceipts(raw: string): SmsReceipt[] {
  const obj = JSON.parse(raw)
  const rows: unknown = obj?.rows
  if (raw.includes('\\') || !Array.isArray(rows) || !rows.length || rows.length > 100 || Object.keys(obj).length !== 1
    || keyCount(raw) !== 1 + 6 * rows.length) throw new Error('短信日志结构无效')
  return rows.map(row => {
    if (!matches(row, receiptSample) || !Object.hasOwn(vendors, row.provider) || !Object.hasOwn(statuses, row.status)
      || !Object.hasOwn(reasons, row.reason) || (row.status === 'FAILED') === (row.reason === 'NONE')
      || !/^SMS-[A-Z0-9]{8}$/.test(row.reference) || !/^\*{7}\d{4}$/.test(row.recipient)
      || !/^20\d\d-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(row.eventAt)
      || new Date(row.eventAt).toISOString() !== row.eventAt.replace('Z', '.000Z')) throw new Error('短信日志字段无效')
    return row
  })
}
export function describe(row: SmsReceipt) {
  return { 厂商: vendors[row.provider], 引用编号: row.reference, 脱敏号码: row.recipient,
    状态: statuses[row.status], 失败类型: reasons[row.reason], '事件时间（UTC）': row.eventAt, 来源: '手动导入' }
}
export function receiptCsv(rows: SmsReceipt[]) {
  const lines = [Object.keys(describe(receiptSample)), ...rows.map(row => Object.values(describe(row)))]
  return '\uFEFF' + lines.map(line => line.map(cell => '"' + cell.replaceAll('"', '""') + '"').join(',')).join('\r\n') + '\r\n'
}

// 仅做一次字符串替换。参数不会再次被当作表达式、HTML 或脚本解析。
export function smsPreview(config: Sms, text: string, params: Record<string, string>) {
  const named = config.provider === 'ALIYUN'
  const pattern = named ? /\$\{([A-Za-z][A-Za-z0-9_]{0,31})\}/g : /\{([1-8])\}/g
  const keys = Array.from(new Set(Array.from(text.matchAll(pattern), m => m[1])))
  if (!named) keys.sort()
  const invalid = /[{}]/.test(text.replace(pattern, '')) || keys.length > 8
    || (!named && (text.includes('${') || keys.some((key, index) => Number(key) !== index + 1)))
  if (invalid) return { keys: [], output: '模板参数格式有误，请核对名称、编号和数量。' }
  const output = '【' + config.signature + '】' + text.replace(pattern, (_, key) => Object.hasOwn(params, key) ? params[key] : 'A01')
  return { keys, output }
}
