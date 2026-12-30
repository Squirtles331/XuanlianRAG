import { pageAt, type ProductPage } from './workbench'

interface Application {
  source: ProductPage
  stages: ProductPage[]
  checks: string[]
}

export const applicationByPath = new Map<string, Application>()
function application(group: string, source: string, stages: string[], checks: string[]) {
  const page = (slug: string) => pageAt.get('/workspace/' + group + '/' + slug)!
  const flow = { source: page(source), stages: stages.map(page), checks }
  for (const item of [flow.source, ...flow.stages]) applicationByPath.set(item.path, flow)
}

// “进度、复核、执行前确认、退回”是同一申请的不同视图。它们只共享本次草稿，不能由前端推进审批状态。
application('knowledge', 'share', ['share-progress','share-review','share-confirm','share-return'], ['接收范围','用途与期限','防止越权'])
application('agents', 'publish', ['publication-progress','publication-review','publication-confirm','publication-return'], ['固定依赖','隔离评测','恢复路径'])
application('agents', 'rollback', ['rollback-progress','rollback-review','rollback-confirm','rollback-return'], ['回滚原因','依赖与授权','任务边界'])
application('workflows', 'publish', ['publish-progress','publish-review','publish-confirm','publish-return'], ['编译摘要','固定依赖','隔离评测'])
application('workflows', 'rollback', ['rollback-progress','rollback-review','rollback-return'], ['回滚原因','目标与依赖','实时权限'])
application('capabilities', 'share', ['share-progress','license','confirm','revise'], ['来源许可','脱敏检查','使用限制'])
application('capabilities', 'subscribe', ['upgrade-progress','upgrade-review','upgrade-confirm','upgrade-return'], ['公式口径','失败样例复测','项目回归'])
application('governance', 'rollback', ['rollback-progress','rollback-review','rollback-confirm','rollback-return'], ['偏差证据','恢复条件','流量边界'])
application('feedback', 'share', ['rollout-progress','quality-review','rollout-confirm','rollout-return'], ['策略差异','使用方回归','停止条件'])
application('feedback', 'cases', ['case-progress','case-review','case-confirm','case-return'], ['脱敏内容','来源分组','预期答案'])

const reviewContext: Record<string, [string[],string[]]> = {
  'knowledge/publish-review': [['knowledge/proofread'], ['原文位置','提取内容','资料版本']],
  'diagnostics/review': [['diagnostics/scope','diagnostics/devices','diagnostics/recalculate','diagnostics/issues'], ['设备范围','已联网清单','覆盖率复算','待接入设备']],
  'planning/review': [['planning/gaps','planning/roadmap','planning/budget','planning/risks'], ['现状与范围','建设任务','预算假设']],
  'templates/independent': [['writing/create','templates/submit','templates/rules'], ['送审正文','引用依据','阻断项','整改期限']],
  'templates/resubmit': [['templates/independent','templates/revise'], ['原审核意见','修订版本','附件和整改说明']],
  'preferences/review': [['preferences/preferences','preferences/sources'], ['建议偏好','原始来源','适用范围']],
  'collaboration/decision': [['collaboration/plan','collaboration/evidence'], ['设备总量','待排除设备','采用口径','重算范围']],
  'capabilities/differences': [['capabilities/formula','capabilities/subscribe'], ['异常样例','范围和口径','影响项']],
  'governance/export': [['governance/permissions'], ['接收方','内容范围','准许字段','用途与期限']],
  'governance/export-review': [['governance/reapply'], ['接收对象','内容范围','文件版本','授权期限']],
  'feedback/review': [['questions/feedback'], ['原始问题','引用位置','归因']],
  'feedback/redaction': [['feedback/review'], ['问题','依据','预期结果']],
  'planning/confirm': [['planning/roadmap','planning/review'], ['分期任务','计划版本','复核结果']],
  'results/authorize': [['results/publish','templates/submit'], ['版本','正式签核','下载授权','分发范围']],
  'collaboration/rerun': [['collaboration/decision','collaboration/adjust'], ['复用核查结果','读取裁定','重算任务','汇总建议']],
}

export function operationFor(page: ProductPage) {
  const flow = applicationByPath.get(page.path)
  if (flow && flow.source.path !== page.path) {
    const checks = page.kind === 'records' ? ['提交申请', page.domain === 'B14' && page.slug === 'publish-progress' ? '双人复核' : '独立复核','执行前确认','核实结果']
      : page.kind === 'confirm' ? ['审批记录','范围和版本','实时权限']
      : page.kind === 'form' ? ['退回原因','修改建议','受影响范围','再次提交'] : flow.checks
    return { sources: [flow.source], checks, links: flow.stages }
  }
  const context = reviewContext[page.group + '/' + page.slug]
  if (context) return { sources: context[0].map(path => pageAt.get('/workspace/' + path)!), checks: context[1], links: [] }
}

export const optionsByPath: Record<string, [string, string, string[]]> = {
  'writing/create': ['新建材料', '材料类型', ['建设方案','诊断报告','转型规划','项目申报','售前材料','修改已有材料']],
  'collaboration/orchestration': ['选择编排方式', '编排方式', ['单个助手','固定工作流','自动路由','混合编排']],
  'capabilities/register': ['登记工业资产', '资产类型', ['术语','专业事实字典','指标公式','业务规则','技能','工具']],
  'governance/models': ['模型连接与能力', '能力', ['文本生成','文本嵌入','重排服务','质量评测']],
  'governance/quota': ['额度对象', '对象', ['文本生成','向量计算','重排和评测']],
}
