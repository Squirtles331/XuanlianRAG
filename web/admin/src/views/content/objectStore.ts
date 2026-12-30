export interface ObjectStoreProfile {
  endpoint: string
  region: string
  bucket: string
  prefix: string
  accessKeyRef: string
  secretRef: string
  pathStyle: boolean
}

// 存储地址仅作纯文本预览。显式选择导出字段，避免带出凭据引用及服务端可能新增的字段。
export function publicProfile(profile: ObjectStoreProfile) {
  const { endpoint, region, bucket, prefix, pathStyle } = profile
  return { endpoint: endpoint.trim(), region: region.trim(), bucket: bucket.trim(), prefix: prefix.trim(), pathStyle }
}

const validLabel = (label: string) => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label)
const validReference = (value: string) => /^KB_S3_[A-Z][A-Z0-9_]{0,57}$/.test(value)

function addressError(profile: ObjectStoreProfile) {
  const { endpoint, bucket, prefix, pathStyle } = publicProfile(profile)
  if (endpoint.length > 261 || !/^https:\/\/.+\.[a-z]{2,63}$/.test(endpoint) || !endpoint.slice(8).split('.').every(validLabel)) {
    return '服务端点请输入小写 HTTPS 域名，不含端口或路径。'
  }
  if (bucket.length < 3 || bucket.length > 63 || !bucket.split('.').every(validLabel) || /^\d+(?:\.\d+){3}$/.test(bucket)) {
    return '存储桶名称需为 3 至 63 位小写字母、数字、短横线或点号，不能是 IP 地址。'
  }
  if (!pathStyle && bucket.includes('.')) return '存储桶名称含点号时，请使用路径式访问。'
  if (prefix.length > 160 || prefix && prefix.split('/').some(part => !/^[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,62}$/.test(part))) {
    return '目录前缀须为相对路径，每段 1 至 63 位，限字母、数字、下划线、短横线和点号，不能以点号开头。'
  }
  return ''
}

export function sampleAddress(profile: ObjectStoreProfile) {
  if (addressError(profile)) return ''
  const { endpoint, bucket, prefix, pathStyle } = publicProfile(profile)
  const base = pathStyle ? endpoint + '/' + bucket : 'https://' + bucket + '.' + endpoint.slice(8)
  return [base, prefix, 'sample.pdf'].filter(Boolean).join('/')
}

export function profilePayload(profile: ObjectStoreProfile) {
  const error = addressError(profile)
  if (error) throw new Error(error)
  const content = publicProfile(profile)
  if (content.region.length > 48 || !validLabel(content.region)) {
    throw new Error('区域限 1 至 48 位小写字母、数字和短横线，不能以短横线开头或结尾。')
  }
  const accessKeyRef = profile.accessKeyRef.trim()
  const secretRef = profile.secretRef.trim()
  if (!validReference(accessKeyRef) || !validReference(secretRef) || accessKeyRef === secretRef) {
    throw new Error('请使用两个不同的 KB_S3_ 环境变量名，前缀后以大写字母开头，仅限大写字母、数字和下划线。')
  }
  return { ...content, accessKeyRef, secretRef }
}
