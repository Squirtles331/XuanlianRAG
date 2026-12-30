import { describe, expect, it } from 'vitest'
import { configError, configPayload, csvLogs, filterLogs, logSample, matchChannel, newConfig, parseConfig,
  parseLogs, samples, smsTemplate } from '@/views/channels/model'

describe('短信及邮件渠道', () => {
  it('下载模板能原样读回，提交时去掉只读字段，阿里云不沿用腾讯云应用编号', () => {
    for (const kind of ['mail', 'sms'] as const) {
      expect(parseConfig(kind, JSON.stringify(samples[kind]))).toEqual(samples[kind])
      expect(configError(newConfig(kind))).toBeTruthy()
    }
    const item = { ...samples.sms, id: 'local', name: '  巡检提醒 ', appId: '12' }
    expect(configPayload('sms', item)).toEqual(samples.sms)
  })

  it.each(['sms', 'mail'] as const)('只接收单条合法的 %s 模板，禁止额外字段、重复键、异常标志和控制字符', kind => {
    const data = samples[kind]
    const raw = JSON.stringify(data)
    expect(parseConfig(kind, raw)).toEqual(data)
    for (const value of [JSON.stringify([data]), raw.replace('{', '{"name":"重复",'),
      JSON.stringify({ ...data, extra: '未声明' }), JSON.stringify({ ...data, primary: true }),
      JSON.stringify({ ...data, name: '异常\n换行' }), JSON.stringify({ ...data, enabled: 'false' })]) {
      expect(() => parseConfig(kind, value)).toThrow()
    }
  })
  it('拒绝模板以外字段、重复键、控制字符和无效的凭据引用', () => {
    const sample = JSON.stringify(samples.sms)
    expect(() => parseConfig('sms', '{"name":"其他",' + sample.slice(1))).toThrow()
    for (const patch of [
      { id: 'new' }, { signature: '示例\n' }, { secretRef: 'invalid' }, { primary: true },
      { secretRef: samples.sms.accessKeyRef }, { enabled: 0 }, { accessKeyRef: 'KB_MAIL_FAKE' },
    ]) expect(() => parseConfig('sms', JSON.stringify({ ...samples.sms, ...patch }))).toThrow()
  })

  it('校验厂商模板格式、邮件地址、加密方式和标准端口', () => {
    const sms = { ...samples.sms, provider: 'TENCENT' as const, appId: '12' }
    expect(configError(sms)).toBeTruthy()
    expect(configError({ ...sms, templateId: '123' })).toBe('')
    expect(configError({ ...samples.mail, port: 587 })).toBeTruthy()
    expect(configError({ ...samples.mail, port: 587, tls: 'STARTTLS' })).toBe('')
    expect(configError({ ...samples.mail, from: 'bad@@mail.invalid' })).toBeTruthy()
    expect(configError({ ...samples.mail, host: '127.0.0.1' })).toBeTruthy()
  })

  it('组合状态和关键词查询，不索引凭据引用', () => {
    expect(matchChannel(samples.mail, 'SMTP', 'disabled')).toBe(true)
    expect(matchChannel(samples.sms, 'sms_100', 'default')).toBe(false)
    expect(matchChannel(samples.sms, 'KB_SMS')).toBe(false)
  })

  it('只替换一次模板变量，限定连续编号或有效命名及数量', () => {
    const name = '$' + '{device}'
    const pattern = smsTemplate(name + name, true)
    expect(pattern.keys).toEqual(['device'])
    expect(smsTemplate('$' + '{constructor}', true).render(new Map())).toBe('A01')
    expect(pattern.render(new Map([['device', '<b>' + name]]))).toBe('<b>' + name + '<b>' + name)
    expect(smsTemplate('{2}{1}', false).keys).toEqual(['1', '2'])
    for (const bad of ['{2}', '{1}{3}', '{9}', name]) expect(smsTemplate(bad, false).invalid).toBe(true)
    expect(smsTemplate(Array.from({ length: 9 }, (_, i) => '$' + '{n' + i + '}').join(''), true).invalid).toBe(true)
  })
})

describe('短信日志脱敏导入和导出', () => {
  const logs = (patch: object = {}) => JSON.stringify({ rows: [{ ...logSample, ...patch }] })
  it('接受脱敏事件，拒绝未脱敏、时间无效、字段不匹配及状态冲突', () => {
    expect(parseLogs(logs())).toEqual([logSample])
    expect(parseLogs(logs({ status: 'FAILED', reason: 'UNKNOWN' }))).toHaveLength(1)
    for (const patch of [
      { recipient: '00000000000' }, { recipient: '*****1234' }, { eventAt: '2026-02-30T00:00:00Z' },
      { eventAt: '2026-01-01 12:00' }, { status: 'FAILED' }, { reason: 'REJECTED' },
      { body: '禁止正文' }, { reference: '=SUM(A1)' }, { provider: 'constructor' },
    ]) expect(() => parseLogs(logs(patch))).toThrow()
    expect(() => parseLogs(logs().replace('{','{"rows":[],'))).toThrow()
    expect(() => parseLogs(logs().replace('"recipient"', '"recipient":"00000000000","recipient"'))).toThrow()
    expect(() => parseLogs(logs().replace('SMS-', '\\u0053MS-'))).toThrow()
    expect(() => parseLogs(JSON.stringify({ rows: Array(101).fill(logSample) }))).toThrow()
  })
  it('CSV 只输出固定展示列及脱敏值，排除内部标识', () => {
    const entry = { ...logSample, id: 'internal' }
    const data = csvLogs([entry])
    expect(data).toContain('\uFEFF"厂商"')
    expect(data).toContain('"*******1234","已送达"')
    expect(data).not.toContain('internal')
  })
  it('按 UTC 日界、号码尾号、厂商和状态筛选，支持单侧时间范围和无效范围', () => {
    const first = { ...logSample, id: '1', source: 'IMPORT' as const }
    const next = { ...first, id: '2', eventAt: '2026-01-02T00:00:00Z' }
    expect(filterLogs([first, next], { keyword: 'sms-0123' })).toEqual([next, first])
    expect(filterLogs([first, next], { keyword: '1234', start: '2026-01-02', vendor: 'ALIYUN', state: 'DELIVERED' })).toEqual([next])
    expect(filterLogs([first, next], { keyword: '', end: '2026-01-01' })).toEqual([first])
    expect(filterLogs([first, next], { keyword: '', start: '2026-01-02', end: '2026-01-01' })).toEqual([])
  })
})
