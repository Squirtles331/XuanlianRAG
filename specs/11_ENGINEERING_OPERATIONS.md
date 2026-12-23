# 研发规范、CI质量门禁及生产运维
## Python规范（强制中文多行注释）
PEP8、Ruff格式/lint、mypy核心domain/contracts/application强制类型，所有service输入输出数据类/Pydantic DTO；不在业务层用裸dict贯穿，错误可分类；无except吞异常、无全局连接/任意代码、无硬编码key或业务数据；函数小且职责单一，不盲设行数上限；入口/I/O边界必须校验。公开模块、类、函数、方法及关键私有流程**中文多行Docstring**（第一行概要，后说明用途、参数/返回、异常、权限/幂等/版本/事务/恢复或必要约束），复杂算法/业务分支前连续#注释说明为什么和后果；不是给每行翻译。禁止无意义三引号当注释、占位TODO、过时注释、泄漏客户资料/key。生成文件/迁移模板可经审查豁免形式，核心业务不豁免。
示例（注释示意，非产品代码）：
```python
def reserve_budget(request: ReservationCommand) -> ReservationReceipt:
    """为根任务分配模型调用预算。

    依据授权范围和价格版本计算最坏费用，在事务中校验并预占。
    重复请求返回原收据；配额不足、权限撤销或输入版本冲突时明确失败。
    """
    ...  # 文档示意，真实实现不得保留占位
```
注释质量检查 AST+tokenize（识别公开类/函数/模块docstring，多行中文及关键逻辑复核），在S01真实实现，失败fixture含无docstring/单行/伪注释/空占位，人工审查语义正确性。所有代码变更含注释回归，安全约束不依赖注释。
## CI门禁
G-ENG: 锁定安装、格式/lint、type check、架构import/safety scanner、注释、无占位/非测试mock、本地模型/依赖审计、secret扫描、SBOM/许可证。S01验证实际命令后锁定CI；建议 uv sync --locked, uv run ruff check ., uv run ruff format --check ., uv run mypy src, uv run pytest -m unit, uv run pytest -m contract, uv run pytest -m integration, uv run pytest -m security, uv run pytest -m recovery；工具版本以S00为准。禁止只创建空脚本或允许 || true；每检查失败fixture退出非0。
覆盖率建议整体行≥85%、分支≥75%、授权/状态机/预算/正式发布/对账核心分支≥90%并覆盖全部规定负例；企业批准后锁定，不通过删代码/skip test取得。每项测试明确轨，单元和contract offline禁公网；真实容器独立测试资源每次清理；外部模型仅授权配额环境，真实测试脚本默认off。构建、迁移检查、API契约差异、测试报告、模型评测、版本manifest、证据摘要进入CI artifact。CI拒绝缺证据、错误状态、未复测缺陷、非法N/A，工具只能查证据不能代签。冻结规格和执行图变更需业务/技术负责人确认，更新digest及追踪，禁止静默修改验收规则。
## Git与开发协作
feature branch按工作包；共享contracts/migrations/registry更改先过评审；不覆盖用户已有更改、不强制reset/删除、提交前查看diff；CodeBuddy/Codex若支持并行可按模块分配但统一协调契约和迁移，集成后全量回归。每工作包记录实际commit、代码文件、命令与输出、失败根因、整改和复测；状态源execution/LEDGER.json。P0安全修复必须立即停止受影响运行、记录incident；不能将高危失败豁免为“稍后优化”。
## 部署
dev/test/eval/staging/prod独立数据库/namespace/bucket/secret/批准外发策略，不使用生产数据作为可随意复制fixture。non-root OCI镜像、只读root可行时、依赖锁/SBOM/健康检查、资源限制/网络隔离；Compose用于开发测试，可根据批准规模选择单机集群/编排。API worker和队列worker分进程；queue concurrency/超时/visibility/重试数按真实负载和官方配置验证，独立interactive/ingestion/eval避免长任务饥饿；scheduler singleton lease或并发幂等。滚动发布先向后兼容迁移，暂停不兼容版本的执行器；明确在途run策略和恢复；生产变更仅实际批准窗口，真实数据/收费API/故障注入均需授权。
## 监控与事故手册
|症状|定位与处置|恢复条件|
|---|---|---|
|任务不动/队列堆积|查run/step/outbox/lease/fence、broker/worker；暂停新入队、重投READY/核对未知receipt|状态一致/无重复effect、背压恢复|
|模型429/失联/费用异常|查provider profile、额度、receipt、错误；限流暂停、允许的回退、费用待对账|授权模型健康、预算核对、重复测试|
|低RAG准确/引用错误|查原文IR/chunk/index/ACL/query/RRF/rerank/context、profile版本；禁错误索引|证据可定位及独立回归通过|
|记忆/索引不同步|查outbox target、version/hash、全分页reconcile；撤销即阻断、幂等repair|双向对账+无删除复活|
|材料越权/事实错误|停止相关发布/下载、保留合法审计、标正式件过期并通知责任者|修复、重新确认事实/审核/签核|
|疑似数据泄漏|立即禁外发/工具/Agent、保留脱敏证据、缩小范围和轮换凭据；安全负责人调查|阻断路径修复、事故实际授权恢复|
|数据库/对象丢失|切断流量、从有效备份恢复隔离环境，核对hash、重放更新/撤销/删除与索引|RPO/RTO验证、权威与权限一致、审批恢复|
告警需owner、severity、阈值、观察窗口、runbook及升级时限，按企业批准SLO配置，不默认承诺分钟级。P0事故（越权泄漏、关键事实错误发布、数据丢失或不可逆重复副作用）停止相关功能和新发布，人工复核；P1严重不可用/大面积失败高优先；P2局部可恢复；P3一般体验。实际试点需值班联系人、工单、版本回退、备份恢复、容量成本、客户培训/操作手册、资料处理/签核责任明确。日志不记录敏感正文、模型内部推理、token secret；账本访问审计，费用不等于观测采样。
