import { describe, expect, it } from 'vitest'
import { profilePayload, publicProfile, sampleAddress } from '../src/views/content/objectStore'

const config = {
  endpoint: 'https://s3.example.invalid', bucket: 'demo-assets', region: 'cn-north-1', prefix: 'plant/docs',
  accessKeyRef: 'KB_S3_DEMO_ID', secretRef: 'KB_S3_DEMO_SECRET', pathStyle: true,
}

describe('对象存储配置', () => {
  it('按两种访问方式预览纯文本，目录为空时不多加路径分隔符', () => {
    expect(sampleAddress(config)).toBe('https://s3.example.invalid/demo-assets/plant/docs/sample.pdf')
    expect(sampleAddress({ ...config, pathStyle: false, prefix: '' })).toBe('https://demo-assets.s3.example.invalid/sample.pdf')
    expect(profilePayload({ ...config, bucket: 'demo.assets' }).bucket).toBe('demo.assets')
  })
  it('只导出非凭据字段，提交时清理输入两侧的空白', () => {
    const draft = { ...config, extra: true, endpoint: ' ' + config.endpoint, secretRef: config.secretRef + ' ' }
    expect(profilePayload(draft)).toEqual(config)
    expect(publicProfile(draft)).toEqual({
      endpoint: config.endpoint, bucket: config.bucket, region: config.region, prefix: config.prefix, pathStyle: true,
    })
  })
  it.each([
    { endpoint: 'http://s3.example.invalid' }, { endpoint: 'https://S3.example.invalid' },
    { endpoint: 'https://s3.example.invalid/' }, { endpoint: 'https://example.invalid:9000' },
    { endpoint: 'https://s3..invalid' }, { endpoint: 'https://name@example.invalid' },
    { bucket: '192.168.1.1' }, { bucket: 'demo.abc', pathStyle: false }, { bucket: 'demo-.abc' },
    { prefix: '../docs' }, { prefix: 'plant//docs' }, { prefix: 'a'.repeat(64) }, { prefix: 'abc/'.repeat(41) + 'a' },
  ])('不预览或提交无效地址 %#', patch => {
    const invalid = { ...config, ...patch }
    expect(sampleAddress(invalid)).toBe('')
    expect(() => profilePayload(invalid)).toThrow()
  })
  it.each([
    { region: 'aa-' }, { region: 'a'.repeat(49) }, { region: '' },
    { secretRef: config.accessKeyRef }, { secretRef: 'KB_S3_bad' }, { accessKeyRef: 'VALUE' },
    { accessKeyRef: 'KB_S3_' + 'A'.repeat(59) },
  ])('拒绝非法区域和凭据引用 %#', patch => {
    expect(() => profilePayload({ ...config, ...patch })).toThrow()
  })
})
