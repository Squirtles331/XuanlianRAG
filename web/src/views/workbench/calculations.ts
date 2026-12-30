import type { Values } from '@/stores/modules/drafts'

export interface Calculation {
  value?: string
  message: string
  formula: string
}

// 不把空字符串、负数、科学计数法或不安全的大整数转换成业务数量。
function count(raw?: string) {
  const value = raw?.trim()
  if (!value || !/^(0|[1-9]\d{0,11})$/.test(value)) return undefined
  return Number(value)
}

export function coverage(values: Values): Calculation {
  const total = count(values['在役设备总数'])
  const connected = count(values['已接入设备数'])
  const formula = '已接入设备数 ÷ 在役设备总数 × 100%'
  if (!total) return { formula, message: '在役设备总数必须是正整数。' }
  if (connected === undefined || connected > total) return { formula, message: '已接入设备数应为不超过总数的非负整数。' }
  return { formula, value: (connected / total * 100).toFixed(1) + '%', message: '按本次输入计算，仅供核对，未评定等级。' }
}

export function estimate(values: Values): Calculation {
  const quantity = count(values['数量'])
  const price = values['假设单价']?.trim()
  const formula = '数量 × 假设单价（元）'
  if (!quantity) return { formula, message: '请填写正整数数量。' }
  if (!price || !/^(0|[1-9]\d{0,11})(\.\d{1,2})?$/.test(price)) {
    return { formula, message: '单价应为非负金额，最多保留两位小数。' }
  }
  // 先按分计算，避免浮点舍入影响预算小计。
  const [whole, fraction = ''] = price.split('.')
  const cents = BigInt(quantity) * (BigInt(whole) * 100n + BigInt(fraction.padEnd(2, '0')))
  const value = (cents / 100n).toLocaleString('zh-CN') + '.' + String(cents % 100n).padStart(2, '0') + ' 元'
  return { formula, value, message: '仅含本次输入的费用，未计入其他成本。' }
}
