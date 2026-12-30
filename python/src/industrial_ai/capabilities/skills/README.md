# STEP-097 技能注册及版本

本模块对业务方法、步骤说明和固定引用进行登记。只允许组合根预先注册的 Python 执行器。登记文本只作数据，HTTP 无脚本上传或直接执行入口。私有技能限定到所属用户，项目技能只扩大可见范围，资产共享不会增加任何 ACL。

## 装配顺序

1. 由项目真实授权上下文构建 `SkillRegistry(engine, access, ports)`。每次 HTTP 请求和任务单独构建，不跨主体共享。授权与发布读端必须使用同一连接和主体。
2. `SkillPorts.releases` 绑定 M04 受治理发布服务，`resolve_agent` 绑定 M05 的 `resolve_for_task`。将授权端口 `authorize(conn, run, ticket, inp)` 绑定 M09 租约、已登记动作、委派、引用和预算检查。执行前与输出交付前都会复查，检查不应产生新的计费或意图。
3. `methods` 提供受审的方法键到可调用对象映射。方法键对应固定实现，行为变化须改用新键并发布新修订。执行器接收运行上下文、固定的技能快照和业务输入，返回 M06 的 `AgentResult`。受控资源仍由其所属端口授权和调度。没有注册实现时拒绝准入。
4. 使用 `interfaces.skills.skill_router(factory)`，工厂接收凭据和请求跟踪号，返回请求级服务。运行侧通过 `RuntimePorts.skill` 绑定服务的 `invoke`。M06 负责在 M09 登记意图，再传入固定资源引用。调用方必须经过 M09 终态检查后才可对外交付。
5. 本分支依赖 `skill_definition`、`skill_revision`、`skill_command`。M04 负责发布审批、当前指针与回退，M19 仅登记具体修订与已发布清单的关系，可在本地停用以收紧权限。

## HTTP

基路径为 `/api/v1/skills`。所有写命令发送 JSON 和 `Idempotency-Key`。回执的 `row_version` 用于下一次写入的 `expected_revision`。技能修订业务版本由服务端自 1 单独递增。

| 请求 | 语义 |
| --- | --- |
| `POST /` 和 `GET /`（使用基路径，无尾斜杠） | 提交 `skill_key`、`name`、`visibility`。默认 `private`，项目共享选 `project`。分页使用 `cursor` 和 `limit`，最大 100。 |
| `POST /{id}/revisions` | 添加 `spec`。必填方法键、步骤、行业、场景、用途、输入和输出结构。可选调用智能体名单、样例及精确提示词、工具和技能引用。 |
| `GET /{id}/revisions/{revision_id}` | 读取有权查看的具体修订。 |
| `POST /{id}/validate?revision_id=...` | 无请求体。校验本地依赖图和受审方法，返回 M04 清单模板。M04 还需核实提示词、工具和传递依赖及独立审批。 |
| `POST /{id}/releases` | 登记 M04 当前已激活清单的 `manifest_id`、`revision_id` 和 `expected_revision`。 |
| `POST /{id}/disable`、`POST /{id}/rollback` | 请求字段同发布。停用直接阻断固定调用。回退要求 M04 已先恢复原清单，重新核对 ACL 和版本。 |

技能依赖图允许共享子图，最多 16 层和 128 个技能。依赖不得递归或夹带同一资源的不同版本。子技能的用途和智能体允许范围须覆盖调用方。调用时不随活动版本漂移，仍复核所有固定资源的有效性。

## 调研与交接

2026-12-30 查阅 [Agent Skills 参考实现](https://github.com/agentskills/agentskills/blob/83021e2be457a9b6679148719c1f6074f0ad975e/skills-ref/src/skills_ref/validator.py#L109)、[项目元数据](https://github.com/agentskills/agentskills/blob/83021e2be457a9b6679148719c1f6074f0ad975e/skills-ref/pyproject.toml)、[校验用例](https://github.com/agentskills/agentskills/blob/main/skills-ref/tests/test_validator.py)和[发布记录](https://github.com/agentskills/agentskills/releases)。`skills-ref` 声明 0.1.0、Apache-2.0 和 Python >=3.11，查阅时未见仓库正式 Release。元数据字段白名单及非法名称反例值得参考。其目录式元数据校验不提供本项目的固定清单、审批、项目 ACL、运行授权与依赖图能力。保留已锁定的 Pydantic 和 SQLAlchemy，复用 M05 固定引用和 M06 数据结构校验，未新增包、未运行上游测试。

分支独立开发。待 STEP-036、038、044 工程前置通过再集成。WP-049 离线用例在 `tests/unit/test_wp049_skills.py`，专用 PostgreSQL 用例在 `tests/integration/test_wp049_skills.py`。用例执行记录和状态由主智能体集中登记。虚构测试租户的审批流程不构成真实企业授权。
