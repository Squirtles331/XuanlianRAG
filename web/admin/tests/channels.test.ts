import { describe, expect, it } from 'vitest'
import { invalidConfig, parseConfig, parseReceipts, receiptCsv, receiptSample, samples, smsPreview } from '@/views/channels'

describe('短信与邮件配置', () => {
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
  it('在客户端阻止错误的凭据引用、模板和邮件端口组合', () => {
    for (const config of [
      { ...samples.sms, secretRef: 'private' },
      { ...samples.sms, secretRef: samples.sms.accessKeyRef },
      { ...samples.sms, provider: 'TENCENT' as const },
      { ...samples.mail, usernameRef: samples.sms.accessKeyRef },
      { ...samples.mail, passwordRef: samples.mail.usernameRef },
      { ...samples.mail, port: 587 },
    ]) expect(invalidConfig(config)).not.toBe('')
  })
  it('替换命名参数时保留参数中的占位符与任意文本，腾讯云编号须连续', () => {
    const ali = smsPreview(samples.sms, '设备 ${device} / ${device}', { device: '${x}<b>' })
    expect(ali.keys).toEqual(['device'])
    expect(ali.output).toBe('【示例工厂】设备 ${x}<b> / ${x}<b>')
    const tencent = { ...samples.sms, provider: 'TENCENT' as const }
    expect(smsPreview(tencent, '{2}', {}).output).toContain('格式有误')
    expect(smsPreview(tencent, '{2}{1}', {}).keys).toEqual(['1', '2'])
    expect(smsPreview(samples.sms, '${constructor}', {}).output).toContain('A01')
  })
})

describe('导入短信日志', () => {
  it('只接受脱敏号码与固定字段，拒绝重复键和时间回绕', () => {
    for (const item of [
      { ...receiptSample, recipient: '00000000000' },
      { ...receiptSample, recipient: '****1234' },
      { ...receiptSample, reason: 'EXPIRED' },
      { ...receiptSample, status: 'FAILED' },
      { ...receiptSample, eventAt: '2026-02-29T00:00:00Z' },
      { ...receiptSample, provider: 'UNKNOWN' },
      { ...receiptSample, message: '正文' },
      { ...receiptSample, reference: '=SAMPLE' },
    ]) expect(() => parseReceipts(JSON.stringify({ rows: [item] }))).toThrow()
    const raw = JSON.stringify({ rows: [receiptSample] })
    expect(() => parseReceipts(raw.replace('{', '{"rows":[],'))).toThrow()
    expect(() => parseReceipts(JSON.stringify({ rows: Array(101).fill(receiptSample) }))).toThrow()
    expect(parseReceipts(raw)).toEqual([receiptSample])
  })
  it('导出的 CSV 只含脱敏展示字段和手动导入来源', () => {
    const data = receiptCsv([receiptSample])
    expect(data).toContain('"*******1234"')
    expect(data).toContain('"手动导入"')
    expect(data).toContain('"已送达"')
    expect(data.split('\r\n')).toHaveLength(3)
  })
})
