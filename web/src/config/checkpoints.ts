// 每项业务从用户输入的依据出发。这里定义核对维度、右侧操作和上下游入口，不能代表核查结论。
export interface Checkpoint {
  title: string
  action: string
  labels: string[]
  source: string
  variant: 'rows' | 'cards' | 'steps' | 'timeline'
}
function check(title:string, action:string, labels:string, source:string, variant:Checkpoint['variant']='rows'):Checkpoint {
  return {title,action,labels:labels.split(' '),source:'/workspace/'+source,variant}
}
export const checkpoints:Record<string,Checkpoint> = {
  'home/exceptions':check('异常处理记录','补交修订版','异常来源 影响范围 补充依据 修订文件','documents/versions','timeline'),
  'home/identity':check('选择工作场景','进入项目','项目身份 工作范围 智能体 个人资料','account/profile','cards'),
  'documents/versions':check('资料版本管理','版本操作','最新上传 当前检索 历史记录 初始上传','documents/upload'),
  'documents/revoke':check('核对撤回项目共享的影响','确认撤回共享','共享版本 访问范围 既有引用 原件保留','documents/versions'),
  'knowledge/disable':check('停用前核对资料用途','确认停用','资料版本 问答引用 永久删除','knowledge/delete-check'),
  'knowledge/corrections':check('发布退回与修订','补充说明','退回意见 修订内容 来源依据 重新提交','knowledge/proofread','timeline'),
  'knowledge/delete-check':check('删除前检查','确认删除','保留期限 引用依赖 替代版本 删除授权','knowledge/disable'),
  'knowledge/share-check':check('核对本次知识共享','提交共享审批','资料版本 目标范围 可用操作 公共知识库','knowledge/share'),
  'analysis/profile':check('生产与设备概况','企业画像','设备现状 生产运行 人员班次 生产系统 停机记录 现场问题','analysis/document','cards'),
  'analysis/candidates':check('资料中的候选事实','项目负责人确认','原始资料 设备范围 检修时长 文档版本','analysis/document'),
  'analysis/withdraw':check('撤销前核对引用关系','撤销确认','原始事实 事实快照 运行分析附录 历史材料','analysis/facts'),
  'analysis/missing':check('筛选尚未提供的字段','请求补充资料','计划停机 非计划停机 总停机时长','analysis/document'),
  'diagnostics/issues':check('现场问题清单','问题详情','接口条件 现场网络 旧设备记录 停机窗口','diagnostics/recalculate'),
  'diagnostics/submit':check('核对设备联网问卷','提交复核申请','问卷范围 在役设备总数 已接入设备数 采用依据','diagnostics/devices'),
  'diagnostics/insufficient':check('缺少计算依据','处理缺口','在役设备总数 已接入设备数 采用依据','diagnostics/devices'),
  'planning/gaps':check('当前情况与建设目标','建立路线','当前覆盖率 待改造范围 阶段目标 前置条件','diagnostics/recalculate','cards'),
  'planning/risks':check('调整路线风险','风险措施','核实前置条件 确认资源窗口 核对实施范围 修订排期','planning/roadmap','steps'),
  'writing/section':check('章节撰写要求','本次生成','选择章节 核对引用 确认写作范围 检查锁定内容','writing/create','timeline'),
  'templates/rules':check('检查规则','编辑规则','预算依据 事实与单位 敏感信息 术语一致','templates/templates'),
  'templates/expired':check('签核版本发生变化','重新送审','正文内容 引用材料 原签核记录 新版出件','templates/submit'),
  'templates/separation':check('核对审核人与送审人的独立性','重新指派','送审人 原候选 可选审核人','templates/submit'),
  'results/publish':check('正式发布前核对','确认发布','正文版本 引用与附件 独立签核 可见范围','writing/create','timeline'),
  'results/void':check('核对正式成果作废范围','最后确认','生效版本 原始签核 分发记录 修订影响','results/publish'),
  'results/blockers':check('核查阻断项','解决阻断','待发布版本 已签核版本 事实依赖','results/publish'),
  'preferences/preferences':check('偏好列表','偏好设置','显示单位 班次范围 统计技能 设备查询','preferences/sources','cards'),
  'preferences/sources':check('核查偏好来源','来源复核','候选偏好 原始依据 适用助手 使用目的','preferences/preferences'),
  'preferences/conflict':check('核对冲突的记忆','冲突处理','现有偏好 候选偏好 适用范围 采用依据','preferences/review'),
  'preferences/versions':check('技能版本核对','技能版本','输入范围 工具依赖 知识绑定 输出要求','preferences/tools','steps'),
  'preferences/tools':check('工具授权范围','授权设置','执行主体 允许字段 使用目的 访问范围','preferences/versions'),
  'tasks/resume':check('人工确认并恢复','恢复范围','原始版本 采用事实 下游依赖','tasks/run'),
  'tasks/retry':check('只重试这个步骤？','重试确认','失败步骤 已有结果 原始授权 副作用','tasks/run'),
  'tasks/pause':check('暂停运行前检查','暂停设置','提取资料 计算指标 编写建议 已执行动作','tasks/run','timeline'),
  'tasks/cancel':check('取消本次运行？','取消任务','已处理资料 执行中的子任务 未执行步骤','tasks/run'),
  'tasks/verify':check('核查原始外发流水','人工核查','授权记录 原始请求 接收端回执 人工对账','tasks/pending','timeline'),
  'tasks/reschedule':check('重新调度前置条件','调度范围','检查访问权限 核查依赖 恢复计算结果 继续处理','tasks/resume','timeline'),
  'agents/evaluate':check('版本评测','评测范围','引用核验 回答依据 预期拒答 失败样例','agents/configure'),
  'agents/publish':check('助手发布前检查','发布申请','配置与输入 知识与工具 隔离评测 独立审批','agents/evaluate','timeline'),
  'agents/disable':check('停止助手接收新任务','暂停设置','新建任务 在途任务 历史记录','agents/publish'),
  'workflows/publish':check('发布前检查','提交发布审批','编译摘要 固定依赖 隔离评测 版本差异','workflows/diff','timeline'),
  'collaboration/delegation':check('联合分析分工','委派约束','总助手 分析任务 规划任务 汇总核查','collaboration/orchestration','steps'),
  'collaboration/evidence':check('共享黑板 · 核对证据','冲突说明','诊断依据 规划依据 范围差异 费用汇总','collaboration/plan'),
  'collaboration/adjust':check('修订协同计划','修订前检查','设备核查 统计口径 计算费用 汇总建议','collaboration/decision','steps'),
  'capabilities/share':check('共享前审核','共享申请','来源与授权 字段检查 订阅影响 发布范围','capabilities/register'),
  'governance/reapply':check('确认本次外发范围','提交前确认','接收对象 内容范围 文件版本 授权期限','governance/export'),
  'governance/audit':check('审计记录与告警','事件详情','事件来源 触发时间 影响范围 处置记录','governance/overview','timeline'),
  'feedback/failure':check('定位引用错误','修订建议','原始表格 片段检索 证据组织 输出核查','feedback/experiment','timeline'),
  'feedback/regression':check('公共策略回归','发布候选','设备问答助手 诊断助手 规划助手 发布复核','feedback/share'),
}
