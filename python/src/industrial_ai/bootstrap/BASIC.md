# 基础工作台与流程设计器

在完成项目数据库迁移并接好现有认证解析器后，在组合根显式选用基础装配。这里的 `settings` 和 `authenticate` 来自服务端受信配置。解析器接收数据库引擎、凭据和本次追踪号，返回与该请求绑定的 `PgAccess`。客户端不能指定租户或更换项目身份。

```python
from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.industrial import IndustrialPorts

app = create_app(settings, agent_access=authenticate, industrial=IndustrialPorts.basic())
```

1. 请求携带认证头。调用 `GET /api/v1/workbench?limit=20` 获取当前项目中本人的近期任务，窗口为 1 到 50。每个任务只展示最近一次根运行的定位信息。来源失效会导致结果少于窗口大小。操作前应根据 `run_id` 回查 M09，不能直接复用旧的 `revision`。
2. `GET /api/v1/node-types` 可查看 20 种节点。基础装配启用 6 个内置控制节点。保存、重开和编译步骤见[编辑器说明](../runtime/workflow_engine/EDITOR.md)。写请求需要 `Idempotency-Key`，保存和读取分别核权。此装配不开放调试、正式发布或回滚。
3. 接好受信的 `agent_runs` 工厂后，可用 `IndustrialPorts.basic(entries=entries)` 配置固定发布。入口使用 `Entry`，同一个智能体、发布、用途只能指向一个场景。服务端按配置挂载资料分析、诊断、规划、材料受理或会话提要。问答和提要还需要支持会话的运行服务及可核验的知识与引用配置。受理回执只表示任务已登记。
4. 仅在接好反馈来源核验后传入 `feedback_target`。端口必须在传入连接中核对当前主体对运行、答复版本、引用及纠错对象的权限与归属。反馈支持按运行或回答筛选及游标分页，撤权后历史对象也不可读。

默认调用 `create_app` 保持已有行为。需要业务节点、正式材料、签核、成果或经验审批时，按各模块合同显式组合服务并提供真实授权。不得用测试凭据、恒真回调或示例数据替代。

## 从问答到纠错候选

1. 选择工作台的固定问答入口，取出 `agent_id`、`release_id` 和 `purpose`。通过 `GET /api/v1/sessions` 以这三个字段查询本人仍有效的会话，按创建时间倒序，继续翻页时将 `next_cursor` 原样作为 `cursor`。也可在同一路径 POST 新会话，额外提供带时区的 `expires_at`。
2. 用 `POST /api/v1/sessions/{session_id}/messages` 提交问题引用。任务完成后用这三个固定字段 GET 消息页。只交付已核验的成功结果，反馈使用其中的 `run_id`、`result_id` 和 `expected_revision`。版本取 M09 的已提交运行行版本。
3. 给 `IndustrialPorts.basic` 传入 `answer_policy` 即可按已提交答复核验反馈。它与旧的完整 `feedback_target` 二选一。前者接收本次事务、当前身份、已核验的会话轮次和可选纠错引用。授权端必须复核本次回答依赖的材料、记忆等来源及纠错对象，撤权后返回拒绝。提交到 `POST /api/v1/feedback` 时，在三个定位字段之外提供评分、类型及可选纠错引用。
4. 有明确脱敏许可时再提供 `experience` 和 `review_correction`。本人提交纠错后，以反馈号、I10 资产号和修订号申请经验候选。专业端的来源对象必须匹配原反馈。独立审核的回调参数依次为当前连接、审核人身份、反馈号、作者号及反馈引用。受信端应检查共享授权、当前脱敏版本、来源有效性与接收范围，只能返回布尔判断。该端口不会放开审核人对原私人会话或反馈详情的读取。评价、决策和资产采纳仍分别核对 M26 证据、独立签署和 I10 的修订条件。

## 从资料到草稿

使用 `knowledge.parser.facts.bind_analysis` 将核验后的引文转换成候选证据。通过 `industry.assets.facts.dictionary_reader` 读取 I02 字典，不从模型输出推测口径。已确认事实使用 `prepare_snapshot` 生成待签摘要，签核后冻结。以 `snapshot_diagnosis` 绑定已审问卷，再通过 `Planning.with_diagnosis` 固定诊断决定和提纲。问卷适配当前支持每题直接绑定一条事实。

在 `IndustrialPorts.basic` 中配置同一受信项目的 `facts`、`snapshots`、`delivery` 和 `planned_delivery` 工厂。后一工厂必须使用传入的本次交付实例。详见[出稿与下载](../engines/artifact/PLANNED-DELIVERY.md)及[成果回传](../runtime/workflow_engine/PUBLICATION.md)。联办 API 只生成带审核结果的草稿。正式出件另需真实签核和持权的 M09 提交事务。

完整运行样例见 `tests/integration/test_link_questions.py`、`test_link_analysis_planning.py`、`test_link_material_delivery.py` 和 `test_wp065_publication.py`。其中均为合成身份、资料及业务审批凭据。
